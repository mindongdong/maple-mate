"""`/일정` 과 일정의 버튼 `mm:plan:*` (#413, #414, ADR-0039).

서버에서는 만들기와 관리가 본인만 보는 메시지에서 바뀌고, `같이 가기`·`빠지기` 는 누가 누르든 채널의 카드를 고친다.
봇 DM 에서는 스케줄러의 메시지가 만드는 화면으로 바뀌고, 올릴 곳을 고른다.
custom_id 에는 유저가 적은 제목이 들어 있다. 로그에는 단계의 이름만 남긴다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime

import discord
from discord import app_commands

from ..bot import cooldowns, status, texts
from ..bot.names import safe_name, with_object
from ..bot.scope import in_bot_dm, in_uninvited_guild
from ..compare import limits, people
from ..dependencies import Deps
from ..metrics import service as metrics
from ..onboarding import start
from ..registration.service import has_personal_key
from ..scheduler import fetch, home
from ..scheduler import service as scheduler
from . import builder, card, places, post, rules, service
from .left import Left, bosses_left
from .rules import BOSSES, Draft, What
from .service import Refused, Saved, State

log = logging.getLogger(__name__)

COMMAND = "일정"
PREFIX = "mm:plan:"

# 한 사람이 한 카드를 1분에 누르는 수. 임시값
_PRESSES = cooldowns.ComponentCooldown(
    60.0, 6, lambda interaction: (interaction.message.id, interaction.user.id)
)
# 메이트를 시작하지 않은 사람에게 하루 한 번만 권한다
_WELCOMES = cooldowns.ComponentCooldown(86400.0, 1, cooldowns.per_person)

_SAYS = {
    State.FULL: texts.PLAN_FULL,
    State.STARTED: texts.PLAN_ALREADY_STARTED,
    State.GONE: texts.PLAN_GONE,
    State.DENIED: texts.PLAN_HOST_ONLY,
    State.ENOUGH: texts.PLAN_NO_MORE_MOVES,
}
_REFUSED = {
    Refused.GUILD: texts.PLAN_GUILD_FULL.format(count=service.PER_GUILD),
    Refused.MINE: texts.PLAN_MINE_FULL.format(count=service.PER_MAKER),
    Refused.MINE_HERE: texts.PLAN_MINE_HERE_FULL.format(count=service.PER_MAKER_HERE),
}

Step = Callable[[Deps, discord.Interaction, str], Awaitable[None]]


# ── 답하기 ──────────────────────────────────────────────────────────────────


def _in_dm(interaction: discord.Interaction) -> bool:
    return interaction.guild_id is None


def _own(interaction: discord.Interaction) -> bool:
    """누른 메시지가 본인만 보는 것인지. 명령이면 누른 메시지가 없다."""
    pressed = interaction.message
    return bool(pressed) and (_in_dm(interaction) or pressed.flags.ephemeral)


def _end(interaction: discord.Interaction) -> discord.ui.Button:
    """화면 맨 끝의 버튼. 봇 DM 에서는 스케줄러 홈으로 돌아간다."""
    if _in_dm(interaction):
        return home.button(texts.SCHEDULER_BACK, home.HOME_ID)
    return builder.close_button()


async def _show(interaction: discord.Interaction, screen: dict) -> None:
    """본인만 보는 메시지에서 눌렀으면 그 메시지를 바꾸고, 아니면 본인에게 새로 보낸다."""
    if interaction.response.is_done():
        await interaction.edit_original_response(**screen)
    elif _own(interaction):
        await interaction.response.edit_message(**screen)
    else:
        given = {k: v for k, v in screen.items() if v and k != "attachments"}
        await interaction.response.send_message(**given, ephemeral=True)


async def _hold(interaction: discord.Interaction) -> None:
    """오래 걸리는 일 앞에서 먼저 답한다. 그 자리는 `_show` 가 채운다. 채널의 글은 바꾸지 않는다."""
    if _own(interaction):
        await interaction.response.defer()
    else:
        await interaction.response.defer(ephemeral=True, thinking=True)


async def _tell(
    interaction: discord.Interaction, embed: discord.Embed, *buttons: discord.ui.Item
) -> None:
    """누른 메시지는 두고 본인에게 새로 알린다."""
    done = interaction.response.is_done()
    send = interaction.followup.send if done else interaction.response.send_message
    view = {"view": card.view(*buttons)} if buttons else {}
    await send(embed=embed, ephemeral=True, **view)


async def _too_often(
    interaction: discord.Interaction, cooldown: cooldowns.ComponentCooldown
) -> bool:
    left = cooldown.retry_after(interaction)
    if left is not None:
        await _tell(interaction, cooldowns.cooldown_embed(left))
    return left is not None


async def _safely(
    interaction: discord.Interaction, name: str, step: Step, rest: str = ""
) -> None:
    """어디서 실패해도 안내로 끝낸다. 채널의 카드는 그대로 둔다."""
    try:
        await step(interaction.client.deps, interaction, rest)  # type: ignore[attr-defined]
    except discord.NotFound:  # 그 사이 본인이 메시지를 닫았다
        log.debug("일정 화면이 닫혔음", exc_info=True)
    except Exception:
        log.exception("일정 화면을 잇지 못함 (%s)", name)
        with suppress(discord.HTTPException):
            await _tell(interaction, status.error(texts.BROKEN), builder.again_button())


def _now() -> datetime:
    return datetime.now(UTC)


def _picked(interaction: discord.Interaction) -> str:
    """메뉴에서 고른 값. 하나가 아니면 빈 글."""
    values = (interaction.data or {}).get("values") or []
    return values[0] if len(values) == 1 else ""


# ── 만들기 ──────────────────────────────────────────────────────────────────


async def _first(
    deps: Deps, interaction: discord.Interaction, *, closed: bool = False, **how
) -> None:
    """closed = 메이트가 글을 못 쓰는 채널. 고치거나 지울 내 일정이 있을 때만 화면을 연다."""
    now, me = _now(), interaction.user.id
    mine = await service.upcoming(deps.session_factory, me, now)
    hosted = [saved for saved in mine if saved.host == me]
    if closed:
        if not hosted:
            await _show(interaction, builder.notice(texts.PLAN_CLOSED))
            return
        how["note"] = texts.PLAN_CLOSED
    how |= {"hosted": hosted, "end": _end(interaction)}
    if _in_dm(interaction):  # 스케줄러가 있는 곳이다
        how["left"] = await _left(deps, me)
        if not places.is_any(interaction.client, me):
            how.setdefault("note", texts.PLAN_NO_PLACE)
    await _show(interaction, builder.first(mine, now, **how))


async def _left(deps: Deps, user_id: int) -> list[Left]:
    """스케줄러 홈이 오늘 받아 둔 값에 남은 보스. 넥슨을 부르지 않는다."""
    homeworks = fetch.kept(user_id)
    if not homeworks:
        return []
    saved = await scheduler.get_subscription(deps.session_factory, user_id)
    return bosses_left(homeworks, saved.excluded if saved else frozenset())


async def _open(deps: Deps, interaction: discord.Interaction, rest: str = "") -> None:
    if await _too_often(interaction, cooldowns.DRAWS):
        return
    me = interaction.user.id
    if _in_dm(interaction):  # 키를 지운 뒤에도 앞의 버튼이 남아 있다
        if not await has_personal_key(deps.session_factory, me):
            await _show(interaction, (await home.no_key(deps, me)).edit())
            return
    elif not limits.can_write(interaction):
        await _show(interaction, builder.notice(texts.PLAN_CANNOT_WRITE))
        return
    elif not _mate_can_write(interaction):
        await _first(deps, interaction, closed=True)
        return
    await _first(deps, interaction)


async def _what(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    """`그 밖의 일정`, 보스, 난이도까지 정해진 보스(`seren.hard`)."""
    value = _picked(interaction)
    if value == builder.OTHER:  # 입력창은 첫 답으로만 열 수 있다
        await interaction.response.send_modal(builder.title_modal())
    elif what := What.read(f"b.{value}"):
        await _second(deps, interaction, Draft(what), opening=True)
    else:
        await _first(deps, interaction, boss=BOSSES.get(value))


async def _level(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    what = What.read(f"b.{rest}.{_picked(interaction)}")
    if what is None:
        await _first(deps, interaction)
        return
    await _second(deps, interaction, Draft(what), opening=True)


async def _title(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    # 입력창에 하나뿐인 글상자를 읽는다
    title = rules.clean_title(start._typed_key(interaction))
    if not title:
        await _first(deps, interaction, note=texts.PLAN_TITLE_AGAIN)
        return
    await _second(deps, interaction, Draft(What(title=title)), opening=True)


async def _second(
    deps: Deps, interaction: discord.Interaction, draft: Draft, *, opening: bool = False
) -> None:
    screen = await _when_and_where(deps, interaction, draft, opening=opening)
    await _show(interaction, screen)


async def _when_and_where(
    deps: Deps,
    interaction: discord.Interaction,
    draft: Draft,
    note: str | None = None,
    *,
    opening: bool = False,
) -> dict:
    """둘째 화면. 봇 DM 에서는 올릴 곳도 고른다.

    처음 열 때(opening)만 내가 지난번에 올린 채널을 골라 둔다. 고른 곳이 메뉴에 없으면 비워 두고 다시 고르게 한다.
    """
    if not _in_dm(interaction):
        return builder.second(draft, _now(), note=note)
    bot, me = interaction.client, interaction.user.id
    channels, last = await places.choose(deps, bot, me)
    if not channels:
        draft = replace(draft, place=rules.ALONE)
        return builder.second(draft, _now(), note=texts.PLAN_NO_PLACE)
    if opening:
        draft = replace(draft, place=last)
    elif draft.place not in {rules.ALONE, *(channel.id for channel in channels)}:
        draft = replace(draft, place=None)
    if draft.place is None and draft.ready(_now()):
        note = note or texts.PLAN_PICK_PLACE
    menu = builder.places(draft, channels, last)
    return builder.second(draft, _now(), note=note, places=menu)


async def _pick_when(
    deps: Deps, interaction: discord.Interaction, rest: str, *, day: bool
) -> None:
    draft = Draft.read(rest)
    when = draft and _replaced(draft.day, draft.minute, _picked(interaction), day=day)
    if when is None:
        await _first(deps, interaction)
        return
    draft = replace(draft, day=when[0], minute=when[1])
    await _second(deps, interaction, draft)


def _replaced(
    was_day, was_minute, value: str, *, day: bool
) -> tuple[object, object] | None:
    """메뉴 하나에서 고른 값으로 바꾼 (날짜, 시각). 읽을 수 없는 값이면 None."""
    found = rules.read_when(f"{value}:-" if day else f"-:{value}")
    if found is None:
        return None
    return (found[0], was_minute) if day else (was_day, found[1])


async def _day(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    await _pick_when(deps, interaction, rest, day=True)


async def _time(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    await _pick_when(deps, interaction, rest, day=False)


async def _weekly(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    draft = Draft.read(rest)
    if draft is None:
        await _first(deps, interaction)
        return
    await _second(deps, interaction, replace(draft, weekly=not draft.weekly))


async def _place(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    draft, picked = Draft.read(rest), rules.read_place(_picked(interaction))
    if draft is None:
        await _first(deps, interaction)
        return
    await _second(deps, interaction, replace(draft, place=picked))


async def _make(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    """서버에서는 지금 채널에 올린다. 그 채널은 버튼이 아니라 누른 곳에서 읽는다."""
    draft = Draft.read(rest)
    if draft is None:
        await _first(deps, interaction)
        return
    if not draft.ready(_now()):  # 고르는 사이에 지났다
        await _second(deps, interaction, draft)
        return
    with limits.alone(interaction, "plan") as first:
        if not first:
            await interaction.response.defer()
            return
        await _show(interaction, await _post(deps, interaction, draft))


async def _post(deps: Deps, interaction: discord.Interaction, draft: Draft) -> dict:
    """올리고, 누른 사람에게 보여 줄 화면."""
    again, channel = builder.again_button(), interaction.channel
    if _in_dm(interaction):
        if draft.place == rules.ALONE:
            return await _keep(deps, interaction, draft)
        # 고른 뒤에 권한이 바뀌었을 수 있다
        me = interaction.user.id
        channel = places.find(interaction.client, me, draft.place or 0)
        if channel is None:
            return await _pick_again(deps, interaction, draft)
    elif not limits.can_write(interaction):
        return builder.notice(texts.PLAN_CANNOT_WRITE)
    elif not _mate_can_write(interaction):
        return builder.notice(texts.PLAN_CLOSED)
    left = limits.post(interaction, channel if _in_dm(interaction) else None)
    if left is not None:
        wait = await _when_and_where(deps, interaction, draft)
        return wait | {"embed": cooldowns.cooldown_embed(left)}
    await _hold(interaction)
    try:
        made = await post.publish(
            interaction.client,
            channel,
            draft.what,
            draft.start,
            interaction.user.id,
            weekly=draft.weekly,
        )
    except discord.Forbidden:
        if _in_dm(interaction):
            return await _pick_again(deps, interaction, draft)
        return builder.notice(texts.PLAN_CLOSED)
    if isinstance(made, Refused):
        return builder.notice(_REFUSED[made], again)
    await _count(deps, made)
    what = with_object(draft.what.label)
    said, end = texts.PLAN_POSTED.format(what=what), again
    if _in_dm(interaction):
        where = f"{safe_name(channel.guild.name)} #{safe_name(channel.name)}"
        said = texts.PLAN_POSTED_IN.format(what=what, where=where)
        end = _end(interaction)
    to_card = [card.link(made.saved)] if made.saved.plan.message_id else []
    return builder.notice(said, *to_card, end)


async def _keep(deps: Deps, interaction: discord.Interaction, draft: Draft) -> dict:
    """채널에 올리지 않고 나만 보는 일정으로 넣는다. 볼 곳이 스케줄러뿐이라 키가 있어야 한다."""
    sf, me = deps.session_factory, interaction.user.id
    if not await has_personal_key(sf, me):
        return (await home.no_key(deps, me)).edit()
    made = await service.create(
        sf, draft.what, draft.start, me, _now(), weekly=draft.weekly
    )
    if isinstance(made, Refused):
        return builder.notice(_REFUSED[made], builder.again_button())
    await _count(deps, made)
    said = texts.PLAN_KEPT.format(what=with_object(draft.what.label))
    return builder.notice(said, _end(interaction))


async def _pick_again(
    deps: Deps, interaction: discord.Interaction, draft: Draft
) -> dict:
    """고른 채널에 올릴 수 없었다. 날짜와 시각은 두고 올릴 곳만 다시 고른다."""
    draft, note = replace(draft, place=None), texts.PLAN_PLACE_CLOSED
    return await _when_and_where(deps, interaction, draft, note)


async def _count(deps: Deps, made: service.Made) -> None:
    if made.new:
        await metrics.count(deps.session_factory, metrics.Item.PLAN_NEW)


def _mate_can_write(interaction: discord.Interaction) -> bool:
    may = interaction.app_permissions
    if isinstance(interaction.channel, discord.Thread):
        return may.view_channel and may.send_messages_in_threads
    return may.view_channel and may.send_messages


async def _close(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    if interaction.message.flags.ephemeral:
        await interaction.response.defer()
        await interaction.delete_original_response()


# ── 채널의 카드 ─────────────────────────────────────────────────────────────


async def _join(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    sf, me = deps.session_factory, interaction.user.id

    async def work(plan_id: int) -> State:
        return await service.join(
            sf,
            plan_id,
            me,
            _now(),
            guild_id=interaction.guild_id,
            message_id=interaction.message.id,
        )

    if await _press(interaction, rest, work) is not State.DONE:
        return
    await metrics.count(sf, metrics.Item.PLAN_JOIN)
    standing = await people.standing(sf, interaction.guild_id, me)
    if (
        standing is not people.Standing.READY
        and _WELCOMES.retry_after(interaction) is None
    ):
        embed = status.empty(texts.PLAN_JOINED)
        await _tell(interaction, embed, start.start_button())


async def _leave(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    async def work(plan_id: int) -> State:
        state, saved = await service.leave(
            deps.session_factory,
            plan_id,
            interaction.user.id,
            _now(),
            guild_id=interaction.guild_id,
            message_id=interaction.message.id,
        )
        if state is State.EMPTY:
            await post.finish(
                interaction.client, saved, interaction.edit_original_response
            )
        return state

    await _press(interaction, rest, work)


async def _press(
    interaction: discord.Interaction,
    rest: str,
    work: Callable[[int], Awaitable[State]],
) -> State | None:
    """누른 카드를 고친다. 답은 바뀐 카드이고, 안 된 까닭만 본인에게 알린다."""
    if await _too_often(interaction, _PRESSES):
        return None
    await interaction.response.defer()
    plan_id, state, slow = builder.read_id(rest), State.GONE, False
    if plan_id is not None:
        async with post.held(plan_id):
            state = await work(plan_id)
            if state not in (State.GONE, State.EMPTY):
                try:
                    edit = interaction.edit_original_response
                    await post.redraw(interaction.client, plan_id, edit)
                except Exception:
                    log.warning("누른 일정 카드를 고치지 못함", exc_info=True)
                    slow = state is State.DONE
    if state in _SAYS:
        await _tell(interaction, status.empty(_SAYS[state]))
    elif slow:
        await _tell(interaction, status.empty(texts.PLAN_SAVED_SLOW))
    return state


# ── 일정 관리 ───────────────────────────────────────────────────────────────


async def _mine(
    deps: Deps,
    interaction: discord.Interaction,
    plan_id: int | None,
    now: datetime | None = None,
) -> Saved | None:
    """바꿀 수 있는 일정. 아니면 까닭을 알리고 None. 바꿀 때 `service` 가 잠근 채로 다시 본다.

    내가 맡은 일정은 어디에서든 바꾼다. 남의 것은 그 서버의 것일 때만 있다는 것을 알린다.
    """
    saved, state = None, State.GONE
    if plan_id is not None:
        saved = await service.load(deps.session_factory, plan_id)
    if saved and (_here(interaction, saved) or saved.host == interaction.user.id):
        if saved.plan.start_at <= (now or _now()):
            state = State.STARTED
        elif _manager(interaction, saved) or saved.host == interaction.user.id:
            return saved
        else:
            state = State.DENIED
    end = [_end(interaction)] if _in_dm(interaction) else []
    await _show(interaction, builder.notice(_SAYS[state], *end))
    return None


def _here(interaction: discord.Interaction, saved: Saved) -> bool:
    """누른 서버에 올라간 일정인지. 나만 보는 일정은 어느 서버의 것도 아니다."""
    return not saved.alone and saved.plan.guild_id == interaction.guild_id


def _manager(interaction: discord.Interaction, saved: Saved) -> bool:
    return _here(interaction, saved) and interaction.permissions.manage_guild


async def _manage(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    if await _too_often(interaction, cooldowns.DRAWS):
        return
    if saved := await _mine(deps, interaction, builder.read_id(rest)):
        await _show(interaction, builder.panel(saved, _now(), end=_end(interaction)))


async def _pick(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    """첫째 화면의 `고치거나 지울 일정 고르기`."""
    await _manage(deps, interaction, _picked(interaction))


async def _pick_move(
    deps: Deps, interaction: discord.Interaction, rest: str, *, day: bool
) -> None:
    plan_id, *was = builder.read_move(rest) or (None, None, None)
    if saved := await _mine(deps, interaction, plan_id):
        picked = _replaced(*was, _picked(interaction), day=day)
        screen = builder.panel(saved, _now(), picked, end=_end(interaction))
        await _show(interaction, screen)


async def _move_day(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    await _pick_move(deps, interaction, rest, day=True)


async def _move_time(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    await _pick_move(deps, interaction, rest, day=False)


async def _move(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    plan_id, *picked = builder.read_move(rest) or (None, None, None)
    saved = await _mine(deps, interaction, plan_id)
    if saved is None:
        return
    draft = Draft(saved.what, *picked)
    if not draft.ready(_now()):
        screen = builder.panel(saved, _now(), tuple(picked), end=_end(interaction))
        await _show(interaction, screen)
        return
    await _hold(interaction)
    bot, me = interaction.client, interaction.user.id
    async with post.held(plan_id):
        state, moved = await service.move(
            deps.session_factory,
            plan_id,
            draft.start,
            me,
            _now(),
            guild_id=saved.plan.guild_id,
            manager=_manager(interaction, saved),
        )
        if state is State.DONE and not moved.alone:
            if not await post.redraw_calmly(bot, plan_id):
                state = State.GONE  # 카드를 누가 지웠다. 취소한 것으로 본다
            else:
                at = card.when(moved.plan.start_at, "F")
                await post.call(bot, moved, texts.PLAN_MOVED, but=me, at=at)
    said = _SAYS.get(state, texts.PLAN_MOVE_DONE)
    await _show(interaction, builder.notice(said, _end(interaction)))


async def _ask_cancel(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    if saved := await _mine(deps, interaction, builder.read_id(rest)):
        await _show(interaction, builder.ask_cancel(saved))


async def _cancel(deps: Deps, interaction: discord.Interaction, rest: str) -> None:
    # 시작 직전에 눌렀으면 처리하는 사이에 시작했어도 취소다. 봇이 다음 주 것을 벌써 만들었으면 함께 지운다
    pressed = interaction.created_at
    saved = await _mine(deps, interaction, builder.read_id(rest), pressed)
    if saved is None:
        return
    await _hold(interaction)
    plan_id, bot, me = saved.plan.id, interaction.client, interaction.user.id
    async with post.held(plan_id):
        state, gone = await service.cancel(
            deps.session_factory,
            plan_id,
            me,
            pressed,
            guild_id=saved.plan.guild_id,
            manager=_manager(interaction, saved),
        )
        if state is State.DONE and not saved.alone:
            for one in gone:
                await post.finish(bot, one)
            text = texts.PLAN_CANCELLED_CALL
            await post.call(bot, gone[0], text, but=me, buttons=False)
    said = _SAYS.get(state, texts.PLAN_CANCEL_DONE)
    await _show(interaction, builder.notice(said, _end(interaction)))


# ── 버튼 받기와 명령 ────────────────────────────────────────────────────────

_STEPS: dict[str, Step] = {
    card.NEW_ID: _open,
    builder.WHAT_ID: _what,
    builder.LEVEL_ID: _level,
    builder.TITLE_ID: _title,
    builder.DAY_ID: _day,
    builder.TIME_ID: _time,
    builder.WEEKLY_ID: _weekly,
    builder.PLACE_ID: _place,
    builder.MAKE_ID: _make,
    builder.CLOSE_ID: _close,
    card.JOIN_ID: _join,
    card.LEAVE_ID: _leave,
    card.MANAGE_ID: _manage,
    builder.PICK_ID: _pick,
    builder.MOVE_DAY_ID: _move_day,
    builder.MOVE_TIME_ID: _move_time,
    builder.MOVE_ID: _move,
    builder.CANCEL_ID: _ask_cancel,
    builder.DROP_ID: _cancel,
}
# 채널의 카드와 본인만 보는 메시지에만 있는 것. 봇 DM 에서는 받지 않는다
_ONLY_IN_SERVER = (card.JOIN_ID, card.LEAVE_ID, builder.CLOSE_ID)
_ONLY_IN_DM = (builder.PLACE_ID,)


async def handle_component(interaction: discord.Interaction) -> None:
    """일정의 버튼, 메뉴, 입력창 제출이면 처리한다(그 외는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id") or ""
    if not custom_id.startswith(PREFIX):
        return
    if in_uninvited_guild(interaction):
        return
    name, colon, rest = custom_id.removeprefix(PREFIX).partition(":")
    step_id, in_dm = f"{PREFIX}{name}{colon}", _in_dm(interaction)
    if in_dm and not in_bot_dm(interaction):  # 그룹 DM 은 다른 사람도 본다
        return
    if step_id in (_ONLY_IN_SERVER if in_dm else _ONLY_IN_DM):
        return
    step = _STEPS.get(step_id)
    if step is not None:
        await _safely(interaction, name, step, rest)


def setup(bot: discord.Client) -> None:
    @bot.tree.command(name=COMMAND, description=texts.PLAN_COMMAND)  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def plan_command(interaction: discord.Interaction) -> None:
        await _safely(interaction, COMMAND, _open)
