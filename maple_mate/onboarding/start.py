"""시작하기 화면과 버튼 `mm:start:*` (ADR-0034 결정 8, #106).

본인만 보는 메시지 한 장이 단계마다 바뀐다: 키 안내 → 캐릭터와 참여 동의 → 비교. 단계는 저장하지 않고
키와 참여에서 읽으므로(`stage_of`) 그만뒀다 와도, 봇이 재시작해도 이어진다. 누른 사람만 다루고,
채널에 공개된 메시지에서 누르면 본인만 보는 새 메시지로 답한다. 동의는 보여 줄 캐릭터가 있을 때만 묻는다(#107).
봇 DM 에서는 참여를 묻지 않고 비교 대신 스케줄러 홈으로 끝난다. 일반 메시지로 새로 보낸다(ADR-0036, #185).
"""

from __future__ import annotations

import io
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from functools import partial

import discord

from ..bot import cooldowns, status, texts
from ..bot.embeds import Mate, make_embed
from ..bot.scope import in_bot_dm, in_uninvited_guild
from ..compare import data as compare_data
from ..compare import ids, luck_fill, people
from ..compare.people import Standing
from ..dependencies import Deps
from ..news.service import join
from ..registration import service
from ..registration.auto_sync import sync_characters
from ..registration.commands import render_list
from ..registration.key_state import KeyState, key_state
from ..registration.realm import realm_of
from ..scheduler import fetch
from ..share import service as share
from .key_notice import (
    KEY_ID,
    dead_key,
    dead_key_buttons,
    how_button,
    show_merge_notice,
)

log = logging.getLogger(__name__)

SETTINGS_ID = "mm:me:home"  # 내 설정(`settings/me.py`)
OPEN_ID = "mm:start:open"
JOIN_ID, LATER_ID = "mm:start:join", "mm:start:later"
JOIN_SHARED_ID = "mm:start:join:share"  # 공유 링크가 적힌 동의 화면의 `참여하기`
_PUBLIC_URL = "https://maplemate.site/privacy#out"  # 채널에 올라가는 값의 표
SUBMIT_ID = "mm:start:submit"  # 입력창 제출
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다
_MODAL_TIMEOUT = 600.0

# 여러 서버에서 눌러도 한 사람으로 센다.
_SUBMIT_COOLDOWN = cooldowns.ComponentCooldown(
    cooldowns.SETTINGS_PER, key=cooldowns.per_person
)
_OPEN_COOLDOWN = cooldowns.ComponentCooldown(
    cooldowns.SETTINGS_PER, key=cooldowns.per_person
)
# 한 사람이 1분에 넣는 수. 서버의 몫보다 훨씬 작아 몇 사람이 그 서버의 등록을 막지 못한다.
_SUBMITS_OF_ONE = cooldowns.ComponentCooldown(60.0, 5, cooldowns.per_person)
# 서버마다 1분에 받는 수
_SUBMITS_IN_GUILD = cooldowns.ComponentCooldown(60.0, 30, cooldowns.per_guild)
_OPENS_IN_GUILD = cooldowns.ComponentCooldown(60.0, 30, cooldowns.per_guild)

# 틀린 키를 이만큼 이어서 넣으면 쉬게 한다. 더 틀릴 때마다 두 배로 는다.
_WRONG_FREE = 3
_WRONG_WAIT, _WRONG_WAIT_MAX = 60.0, 600.0
_WRONG_KEPT = 3600.0  # 마지막으로 틀리고 이만큼(초) 지나면 잊는다
_wrong: dict[int, tuple[int, float]] = {}  # 유저 → (이어서 틀린 수, 마지막 시각)

Step = Callable[[Deps, discord.Interaction], Awaitable[None]]


# ── 화면 ────────────────────────────────────────────────────────────────────


def _button(label: str, custom_id: str, *, primary: bool = True) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def _switch(label: str, custom_id: str, on: bool) -> discord.ui.Button:
    """켜져 있으면 초록이고 누르면 꺼진다."""
    return discord.ui.Button(
        label=f"{label} {texts.ME_ON if on else texts.ME_OFF}",
        custom_id=f"{custom_id}:{'off' if on else 'on'}",
        style=discord.ButtonStyle.success if on else discord.ButtonStyle.secondary,
    )


def start_button(label: str = texts.START) -> discord.ui.Button:
    """시작하기를 여는 버튼. 어느 메시지에 붙여도 된다."""
    return _button(label, OPEN_ID)


def settings_button(row: int | None = None) -> discord.ui.Button:
    """내 설정을 여는 버튼. 어느 메시지에 붙여도 되고, 누른 사람의 설정이 본인에게만 열린다."""
    button = _button(texts.ME, SETTINGS_ID, primary=False)
    button.row = row
    return button


def _screen(
    embed: discord.Embed,
    buttons: Sequence[discord.ui.Item] = (),
    picture: bytes | None = None,
) -> dict:
    """메시지를 바꾸는 인자. 앞 화면의 글, 그림, 버튼은 남기지 않는다."""
    view = None
    if buttons:
        view = discord.ui.View(timeout=_VIEW_TIMEOUT)
        for button in buttons:
            view.add_item(button)
    files = [discord.File(io.BytesIO(picture), "characters.webp")] if picture else []
    return {"content": None, "embed": embed, "attachments": files, "view": view}


def key_guide() -> dict:
    return _screen(
        make_embed(
            texts.START_KEY_TITLE, texts.START_KEY_GUIDE, parts=texts.START_KEY_STEPS
        ),
        [_button(texts.KEY_REGISTER, KEY_ID), how_button(), settings_button()],
    )


def key_rejected() -> dict:
    """넥슨이 거절했거나 모양이 틀린 키."""
    embed = status.error(texts.START_KEY_RECOPY)
    embed.title = texts.START_KEY_REJECTED
    return _screen(embed, [_button(texts.START_KEY_AGAIN, KEY_ID), how_button()])


def key_unchecked() -> dict:
    """넥슨이 답하지 못해 키를 확인하지 못했다. 키는 저장되지 않았다."""
    embed = status.error(texts.START_KEY_UNCHECKED, mate=Mate.SLEEP)
    return _screen(embed, [_button(texts.START_KEY_AGAIN, KEY_ID)])


def no_characters() -> dict:
    """키는 저장했고, 계정에 캐릭터가 없다."""
    return _screen(
        status.empty(texts.START_NO_CHARACTER, mate=Mate.HELLO),
        [
            _button(texts.START_RELOAD, OPEN_ID),
            _button(texts.START_OTHER_KEY, KEY_ID, primary=False),
        ],
    )


def list_unavailable() -> dict:
    """키는 저장했는데 캐릭터 목록을 받지 못했다."""
    embed = status.error(texts.START_NO_LIST, mate=Mate.SLEEP)
    return _screen(embed, [start_button(texts.RETRY)])


async def consent(deps: Deps, characters: list[service.CharacterInfo]) -> dict:
    lines = []
    if len({realm_of(c.world) for c in characters}) > 1:
        lines.append(texts.START_TWO_WORLDS)
    if len(characters) >= service.MAX_CHARACTERS_PER_USER:
        lines.append(texts.START_TOP_LEVELS)
    shared = share.is_on(deps)
    return _screen(
        make_embed(
            texts.START_CONSENT_TITLE,
            texts.START_CONSENT[deps.config.game_achievements],
            footer=" · ".join(lines),
            parts=[texts.START_SHARE] if shared else (),
        ),
        [
            _button(texts.START_JOIN, JOIN_SHARED_ID if shared else JOIN_ID),
            _button(texts.START_LATER, LATER_ID, primary=False),
            discord.ui.Button(label=texts.START_CONSENT_MORE, url=_PUBLIC_URL, row=1),
            settings_button(row=1),
        ],
        await render_list(deps, characters, {}),
    )


# ── 답하기 ──────────────────────────────────────────────────────────────────


async def _show(
    interaction: discord.Interaction, screen: dict, *, private: bool = False
) -> None:
    """이미 답했으면 그 자리를, 본인만 보는 메시지면 그 메시지를 바꾼다. 아니면 본인에게 새로 보낸다.

    봇 DM 에서는 늘 새로 보낸다. 다시 열어도 남는 일반 메시지이고, private 이면 본인만 보는 메시지다.
    """
    in_dm = interaction.guild_id is None
    if interaction.response.is_done():
        await interaction.edit_original_response(**screen)
    elif not in_dm and interaction.message and interaction.message.flags.ephemeral:
        await interaction.response.edit_message(**screen)
    else:
        view = {"view": screen["view"]} if screen["view"] else {}
        await interaction.response.send_message(
            embed=screen["embed"], ephemeral=private or not in_dm, **view
        )


def _wait(retry_after: float, again: str) -> dict:
    """기다리라는 안내. again = `다시 시도` 가 여는 곳."""
    embed = cooldowns.cooldown_embed(retry_after)
    return _screen(embed, [_button(texts.RETRY, again)])


async def _safely(
    interaction: discord.Interaction, step: Step, again: str = OPEN_ID
) -> None:
    """어디서 실패해도 다시 누를 수 있는 안내로 끝낸다. again = `다시 시도` 가 여는 곳."""
    try:
        await step(interaction.client.deps, interaction)  # type: ignore[attr-defined]
    except discord.NotFound:  # 그 사이 본인이 메시지를 닫았다
        log.debug("본인만 보는 화면이 닫혔음", exc_info=True)
    except cooldowns.TooSoon as exc:  # 그림의 줄이 길다
        with suppress(discord.HTTPException):
            await _show(interaction, _wait(exc.retry_after, again))
    except Exception:
        log.exception("본인만 보는 화면을 잇지 못함 (%s)", again)
        screen = _screen(status.error(texts.BROKEN), [_button(texts.RETRY, again)])
        with suppress(discord.HTTPException):
            await _show(interaction, screen)


async def _too_soon(
    interaction: discord.Interaction,
    cooldown: cooldowns.ComponentCooldown,
    again: str,
    *more: cooldowns.ComponentCooldown,
) -> bool:
    """넥슨을 부르기 전의 간격. 아직이면 안내하고 True. again = `다시 시도` 가 여는 곳."""
    retry_after = cooldowns.first_wait(interaction, cooldown, *more)
    if retry_after is None:
        return False
    await _show(interaction, _wait(retry_after, again), private=True)
    return True


# ── 단계 ────────────────────────────────────────────────────────────────────


async def stage_of(deps: Deps, interaction: discord.Interaction) -> Standing:
    """누른 사람이 이 서버에서 어디까지 했는지. 봇 DM 에서는 키만 있으면 다 된 것이다."""
    sf, me = deps.session_factory, interaction.user.id
    if interaction.guild_id is None:
        ready = await service.has_personal_key(sf, me)
        return Standing.READY if ready else Standing.NO_KEY
    return await people.standing(sf, interaction.guild_id, me)


async def _ask_for_key(deps: Deps, interaction: discord.Interaction) -> None:
    """쓸 수 있는 키가 없는 사람(`Standing.NO_KEY`)의 화면."""
    from ..scheduler import home  # 순환 import 회피

    me = interaction.user.id
    if interaction.guild_id is None:
        screen = (await home.no_key(deps, me)).edit()
    elif await key_state(deps.session_factory, me) is KeyState.INVALID:
        screen = _screen(dead_key(), dead_key_buttons())
    else:
        screen = key_guide()
    await _show(interaction, screen)


async def _sync(deps: Deps, user_id: int) -> bool:
    """계정의 캐릭터를 가져온다. 목록을 못 받았으면 False."""
    return await sync_characters(
        nexon=deps.nexon,
        cipher=deps.cipher,
        session_factory=deps.session_factory,
        discord_user_id=user_id,
    )


async def _open(deps: Deps, interaction: discord.Interaction) -> None:
    from ..scheduler.commands import _OPEN_COOLDOWNS  # 순환 import 회피

    # 봇 DM 에서는 키가 없어도 누를 때마다 새 메시지가 하나 온다. `/스케줄러` 와 함께 센다(#142).
    if interaction.guild_id is None and await _too_soon(
        interaction, _OPEN_COOLDOWNS[None], OPEN_ID
    ):
        return
    if await stage_of(deps, interaction) is Standing.NO_KEY:
        await _ask_for_key(deps, interaction)
        return
    if await _too_soon(interaction, _OPEN_COOLDOWN, OPEN_ID, _OPENS_IN_GUILD):
        return
    await _show(interaction, _screen(status.loading(texts.START_LOADING)))
    me = interaction.user.id
    listed = None
    if not await service.get_characters(deps.session_factory, me):
        listed = await _sync(deps, me)  # 목록을 못 받았거나 캐릭터가 없던 사람
    await after_key(deps, interaction, listed=listed)
    await show_merge_notice(deps, interaction)


async def _ask_key(deps: Deps, interaction: discord.Interaction) -> None:
    # 입력창은 첫 답으로만 열 수 있다. 여기서 DB 나 넥슨을 기다리지 않는다.
    await interaction.response.send_modal(
        KeyModal(timeout=_MODAL_TIMEOUT, custom_id=SUBMIT_ID)
    )


def _typed_key(interaction: discord.Interaction) -> str:
    """제출 데이터의 글상자 값. 없거나 글자열이 아니면 빈 글이고, 틀린 키로 다룬다."""
    for label in interaction.data.get("components") or ():
        value = (label.get("component") or {}).get("value")
        if isinstance(value, str):
            return value.strip()
    return ""


def _wrong_wait(user_id: int, now: float) -> float | None:
    """틀린 키를 이어서 넣은 사람이 더 기다릴 초."""
    count, at = _wrong.get(user_id, (0, 0.0))
    if count < _WRONG_FREE:
        return None
    wait = min(_WRONG_WAIT * 2 ** (count - _WRONG_FREE), _WRONG_WAIT_MAX)
    return left if (left := at + wait - now) > 0 else None


def _count_wrong(user_id: int, now: float) -> None:
    for old in [u for u, (_, at) in _wrong.items() if now - at > _WRONG_KEPT]:
        del _wrong[old]
    count, _ = _wrong.get(user_id, (0, 0.0))
    _wrong[user_id] = count + 1, now


async def _submit(deps: Deps, interaction: discord.Interaction) -> None:
    # 비교가 실패했을 때의 `다시 시도`. 입력창 제출은 버튼으로 다시 누를 수 없다.
    interaction.extras["retry"] = ids.compare_id("power", None)
    me, now = interaction.user.id, interaction.created_at.timestamp()
    if (left := _wrong_wait(me, now)) is not None:
        await _show(interaction, _wait(left, KEY_ID), private=True)
        return
    if await _too_soon(
        interaction, _SUBMIT_COOLDOWN, KEY_ID, _SUBMITS_OF_ONE, _SUBMITS_IN_GUILD
    ):
        return
    await _show(interaction, _screen(status.loading(texts.START_LOADING)))
    typed = _typed_key(interaction)
    chosen = await service.chosen_representative(deps.session_factory, me)
    result = await service.register_key(
        nexon=deps.nexon,
        cipher=deps.cipher,
        session_factory=deps.session_factory,
        discord_user_id=me,
        api_key=typed,
    )
    if result.ok:
        _wrong.pop(me, None)
        fetch.forget(me)
        compare_data.forget(me)
        listed = await _sync(deps, me)
        luck_fill.start(deps, me, again=True)  # 전부터 참여 중이면 새 키로 다시 받는다
        kept = await service.chosen_representative(deps.session_factory, me)
        await after_key(deps, interaction, listed=listed)
        if chosen and kept is None:
            with suppress(discord.HTTPException):  # 그 사이 본인이 닫았다
                await interaction.followup.send(
                    embed=status.notice(texts.START_OTHER_ACCOUNT), ephemeral=True
                )
    elif result.error == service.KEY_REJECTED:
        if service.looks_like_key(typed):  # 넥슨에 물어본 것만 센다
            _count_wrong(me, now)
        await _show(interaction, key_rejected())
    else:
        await _show(interaction, key_unchecked())


async def after_key(
    deps: Deps, interaction: discord.Interaction, *, listed: bool | None
) -> None:
    """키가 있는 사람의 다음 화면. `불러오는 중` 을 띄운 뒤에 부른다.

    listed = 방금 캐릭터 목록을 받았는지. 이미 저장돼 있어 묻지 않았으면 None.
    """
    from ..scheduler.commands import fill_home  # 순환 import 회피

    characters = await service.get_characters(deps.session_factory, interaction.user.id)
    stage = await stage_of(deps, interaction)
    if stage is Standing.NO_KEY:  # 목록을 받다가 죽은 키로 드러났거나 그 사이 지웠다
        await _ask_for_key(deps, interaction)
    elif not characters:
        await _show(interaction, no_characters() if listed else list_unavailable())
    elif interaction.guild_id is None:
        fetched = texts.SCHEDULER_FETCHED.format(count=len(characters))
        await fill_home(interaction, fetched if listed else None)
    elif stage is Standing.READY:
        await after_join(deps, interaction)
    else:
        await _show(interaction, await consent(deps, characters))


async def _join(
    deps: Deps, interaction: discord.Interaction, *, shared: bool = False
) -> None:
    """shared = 누른 동의 화면에 공유 링크가 적혀 있었는지."""
    from ..news import newcomer  # 비교의 안내도 이 파일을 쓴다
    from ..settings import notices

    stage = await stage_of(deps, interaction)
    if stage is Standing.NO_KEY:  # 그 사이 키를 지웠다
        await _ask_for_key(deps, interaction)
        return
    await _show(interaction, _screen(status.loading(texts.COMPARE_LOADING)))
    await join(
        deps.session_factory,
        interaction.guild_id,
        interaction.user.id,
        achievements=deps.config.game_achievements,
        shared=shared,
    )
    luck_fill.start(deps, interaction.user.id)
    try:
        await after_join(deps, interaction)
    finally:  # 본인이 화면을 닫았어도 환영은 한다
        if stage is Standing.NOT_JOINED:
            await newcomer.greet(deps, interaction)
    if stage is Standing.NOT_JOINED and not await notices.show_stops(deps, interaction):
        await notices.show_next(deps, interaction)


async def after_join(deps: Deps, interaction: discord.Interaction) -> None:
    """참여한 사람의 다음 화면 — 비교 결과. `불러오는 중` 을 띄운 뒤에 부른다."""
    from ..compare.commands import fill_compare  # 비교의 안내도 이 파일을 쓴다

    await fill_compare(deps, interaction)


async def _later(deps: Deps, interaction: discord.Interaction) -> None:
    embed = status.empty(texts.START_LATER_NOTICE)
    await _show(interaction, _screen(embed, [start_button(texts.START_JOIN)]))


# ── 입력창과 버튼 받기 ──────────────────────────────────────────────────────


class KeyModal(discord.ui.Modal, title=texts.KEY_REGISTER):
    """띄우기만 한다. 제출은 버튼처럼 `handle_component` 가 받아, 오래 열어 두었거나 봇이 재시작해도 이어진다."""

    api_key = discord.ui.Label(
        text=texts.START_KEY_LABEL,
        description=texts.START_KEY_SAFE,
        component=discord.ui.TextInput(placeholder=texts.KEY_PLACEHOLDER, min_length=1),
    )


_STEPS: dict[str, Step] = {
    OPEN_ID: _open,
    KEY_ID: _ask_key,
    JOIN_ID: _join,
    JOIN_SHARED_ID: partial(_join, shared=True),
    LATER_ID: _later,
    SUBMIT_ID: _submit,
}


async def handle_open(interaction: discord.Interaction) -> None:
    """다른 화면의 버튼에서 시작하기를 연다."""
    await _safely(interaction, _open)


async def handle_component(interaction: discord.Interaction) -> None:
    """시작하기의 버튼과 입력창 제출이면 처리한다(그 외는 무시). 봇이 있는 서버와 봇 DM 에서 받는다."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    step = _STEPS.get(custom_id)
    if step is None or in_uninvited_guild(interaction):
        return
    if interaction.guild_id is None:
        in_server = JOIN_ID, JOIN_SHARED_ID, LATER_ID
        if custom_id in in_server or not in_bot_dm(interaction):
            return
    await _safely(interaction, step)
