"""소식에 붙는 버튼 (ADR-0031).

고정 custom_id 라 봇이 재시작해도 동작하고(ADR-0026), 답은 모두 누른 사람만 본다(ADR-0034).
`축하하기` 만 채널의 소식을 고친다. 본문의 맨 아래에 누른 사람의 이름을 더한다(#304).
`같이 노릴 업적` 은 누른 사람이 다음으로 이룰 것과 먼저 이룬 친구를 보여 준다(#312).
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from datetime import datetime
from weakref import WeakValueDictionary

import discord

from ..bot import cooldowns, drawing, status, texts
from ..bot.achievement_card import Ahead, Goal, render_aims
from ..bot.embeds import append_source, format_footer, make_embed
from ..bot.names import safe_name
from ..bot.scope import in_uninvited_guild
from ..character.motion import pose_image
from ..compare import data as compare_data
from ..compare import ids, limits, people
from ..compare.context import Player
from ..dependencies import Deps
from ..nexon.client import KST
from ..onboarding import start
from ..registration.service import Target
from . import broadcast, game_achievements, service

log = logging.getLogger(__name__)

_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다

CHEER_ID = "mm:news:cheer"
_MAX_CHEERS = 10
_CHEER_COOLDOWN = cooldowns.ComponentCooldown(
    3.0,  # 임시값
    key=lambda interaction: (interaction.message.id, interaction.user.id),
)
# 본문의 맨 아래 줄. 누가 축하했는지는 여기에만 있다. 별명의 `<` 는 `safe_name` 이 막아 섞이지 않는다
_CHEERED = re.compile(r"\n-# <@\d+>.*$")
# 고치기가 몰리면 디스코드가 몇십 분 뒤에 다시 보내라고 하고, 라이브러리는 그만큼 기다린다
_EDIT_LIMIT = 5.0  # 임시값
# 소식마다 한 번에 하나씩 고친다. 쓰는 동안만 남는다. 봇은 한 대만 돈다
_editing: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


AIM_ID = "mm:news:aim"
_FACES = 2  # `같이 노릴 업적` 의 한 줄에 이름과 얼굴을 보일 친구
# 넥슨에서 얼굴을 받기도 하므로 비교 화면과 같은 한도를 함께 쓴다(#142)
_AIM_LIMIT, *_MORE_LIMITS = limits._ACTIONS


def _button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def message_view(
    compare_id: str | None = None,
    gear_id: str | None = None,
    graph_id: str | None = None,
    *,
    aim: bool = False,
    cheer: bool = False,
) -> discord.ui.View:
    """모든 소식에 붙는 버튼. compare_id = `비교하기`, gear_id = `내 것과 비교`, graph_id = `30일 보기` 가 여는 화면.

    aim = `같이 노릴 업적`, cheer = `축하하기` 를 붙일지. 파랑은 앞의 하나다.
    """
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    if gear_id is not None:
        view.add_item(_button(texts.NEWS_GEAR, gear_id, primary=True))
    if compare_id is not None:
        view.add_item(_button(texts.NEWS_COMPARE, compare_id, primary=gear_id is None))
    if graph_id is not None:
        view.add_item(_button(texts.GRAPH_WEEKLY_MONTH, graph_id))
    if aim:
        view.add_item(_button(texts.NEWS_AIM, AIM_ID))
    if cheer:
        view.add_item(_button(texts.NEWS_CHEER, CHEER_ID))
    # `내 것과 비교` 나 `같이 노릴 업적` 이 있으면 한 줄에 다 들어가지 않는다
    wide = aim or gear_id is not None
    view.add_item(start.settings_button(row=1 if wide else None))
    return view


async def handle_component(interaction: discord.Interaction) -> None:
    """소식의 버튼이면 처리한다(그 외는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id")
    if interaction.guild_id is None or in_uninvited_guild(interaction):
        return
    if custom_id == AIM_ID:
        await start._safely(interaction, _aim, AIM_ID)
    elif custom_id == CHEER_ID and _has_cheer(interaction.message):
        await _press_cheer(interaction)


# ── 축하하기 (#304) ─────────────────────────────────────────────────────────


async def _press_cheer(interaction: discord.Interaction) -> None:
    """남기지 못한 까닭은 누른 사람에게만 알린다."""
    await interaction.response.defer()
    try:
        notice = await _cheer(interaction)
    except Exception:
        log.warning("축하를 표시하지 못함", exc_info=True)
        notice = {"embed": status.error(texts.NEWS_CHEER_FAILED)}
    if notice:
        with suppress(discord.HTTPException):
            await interaction.followup.send(**notice, ephemeral=True)


def _has_cheer(message: discord.Message) -> bool:
    """`축하하기` 가 달린 글인지. 이름은 그 글에만 남긴다."""
    parts = [part for row in message.components for part in row.children]
    return any(part.custom_id == CHEER_ID for part in parts)


async def _cheer(interaction: discord.Interaction) -> dict | None:
    """누른 사람의 이름을 소식에 더하거나 뺀다. 소식을 고치지 않았으면 본인에게 할 말."""
    if (left := _CHEER_COOLDOWN.retry_after(interaction)) is not None:
        return {"embed": cooldowns.cooldown_embed(left)}
    me, deps = interaction.user.id, interaction.client.deps  # type: ignore[attr-defined]
    standing = await people.standing(deps.session_factory, interaction.guild_id, me)
    if standing is not people.Standing.READY:
        view = discord.ui.View(timeout=_VIEW_TIMEOUT)
        view.add_item(start.start_button())
        return {"embed": status.empty(texts.NEWS_CHEER_NOT_JOINED), "view": view}
    lock = _editing.setdefault(interaction.message.id, asyncio.Lock())
    async with lock, asyncio.timeout(_EDIT_LIMIT):
        # 누를 때 함께 온 글은 그사이 낡았을 수 있어 차례가 오면 다시 받는다
        news = await interaction.original_response()
        content = _toggled(news.content, me)
        if content is None:
            return {"embed": status.empty(texts.NEWS_CHEER_FULL)}
        await interaction.edit_original_response(
            content=content, allowed_mentions=discord.AllowedMentions.none()
        )
    return None


def _toggled(content: str, user_id: int) -> str | None:
    """이름을 더한 본문. 이미 있으면 뺀 본문, 자리가 없으면 None."""
    line = _CHEERED.search(content)
    names = re.findall(r"<@\d+>", line[0]) if line else []
    body = content[: line.start()] if line else content
    if (mine := f"<@{user_id}>") in names:
        names.remove(mine)
    elif len(names) >= _MAX_CHEERS:
        return None
    else:
        names.append(mine)
    if not names:
        return body
    return f"{body}\n{texts.NEWS_CHEERED.format(who=' '.join(names))}"


# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────


async def _aim(deps: Deps, interaction: discord.Interaction) -> None:
    """누른 사람만 보는 새 메시지로 답한다. `다시 시도` 는 그 자리를 바꾼다."""
    if await start._too_soon(interaction, _AIM_LIMIT, AIM_ID, *_MORE_LIMITS):
        return
    await start._show(interaction, start._screen(status.loading(texts.COMPARE_LOADING)))
    await start._show(interaction, await _aim_screen(deps, interaction))


async def _aim_screen(deps: Deps, interaction: discord.Interaction) -> dict:
    """저장해 둔 업적만 읽는다. 이름이 나오는 친구는 지금 이 서버에서 업적 소식을 켠 사람이고, 나도 켜야 본다."""
    guild, me = interaction.guild, interaction.user.id
    settings = start.settings_button()
    both = [
        _button(texts.NEWS_COMPARE, ids.compare_id("power", None), primary=True),
        settings,
    ]
    if not deps.config.game_achievements:
        return start._screen(status.empty(texts.NEWS_AIM_CLOSED), both)
    sf = deps.session_factory
    if await people.standing(sf, guild.id, me) is not people.Standing.READY:
        embed = status.empty(texts.NEWS_AIM_NOT_JOINED)
        return start._screen(embed, [start.start_button()])
    if not await broadcast._members_ready(guild):
        raise RuntimeError("멤버 목록을 받지 못함")
    names, everyone = await broadcast._achievers(deps, guild)
    if me not in names:
        return start._screen(status.empty(texts.NEWS_AIM_OFF), [settings])
    # 처음 적는 중이면 일부만 왔을 수 있어 아직 말하지 않는다
    saved = {
        uid: one
        for uid, one in (await service.load_achievements(sf, names)).items()
        if one.accounts
    }
    if me not in saved:
        return start._screen(status.empty(texts.NEWS_AIM_CHECKING), both)
    items = game_achievements.aims(saved[me].states)
    if not items:
        return start._screen(status.empty(texts.NEWS_AIM_DONE), both)

    friends = sorted(saved.keys() - {me}, key=names.__getitem__)
    ahead = [[u for u in friends if saved[u].states.get(i.id)] for i in items]
    faces = await _faces(
        deps, guild.id, {uid for line in ahead for uid in line[:_FACES]}
    )
    nobody = (texts.NEWS_AIM_NAMELESS, None)
    goals = [
        Goal(
            item.what,
            item.how,
            [Ahead(names[u], *faces.get(u, nobody)) for u in line[:_FACES]],
            len(line),
        )
        for item, line in zip(items, ahead, strict=True)
    ]
    # 나뿐인지는 끈 사람까지 센다. 끈 친구가 있다는 것을 드러내지 않는다
    alone = everyone == {me}
    notes = [texts.NEWS_AIM_ALONE] * alone + [texts.NEWS_AIM_SHARED]
    try:
        picture = await drawing.draw(render_aims, goals, alone=alone)
    except cooldowns.TooSoon:
        raise
    except Exception:
        log.warning("같이 노릴 업적을 그리지 못함 — 글로 보냄", exc_info=True)
        picture = None
        lines = [_aim_line(goal, alone) for goal in goals]
        embed = make_embed(texts.NEWS_AIM, "\n".join([*lines, "", *notes]))
    else:
        embed = status.notice("\n".join(notes))
    as_of = format_footer(min(one.at for one in saved.values()), datetime.now(KST))
    embed.set_footer(text=append_source(as_of))
    return start._screen(embed, both, picture)


def _aim_line(goal: Goal, alone: bool) -> str:
    """카드의 한 줄과 같은 글."""
    said = ""
    if goal.ahead:
        who = " · ".join(safe_name(friend.name) for friend in goal.ahead)
        rest = goal.count - len(goal.ahead)
        tail = texts.NEWS_AIM_REST.format(count=rest) if rest else ""
        said = f"　{texts.NEWS_AIM_AHEAD} {who}{tail}"
    elif not alone:
        said = f"　{'. '.join(texts.NEWS_AIM_NOBODY)}"
    return f"**{goal.what} {goal.how}**{said}"


async def _faces(
    deps: Deps, guild_id: int, user_ids: set[int]
) -> dict[int, tuple[str, bytes | None]]:
    """유저 → (대표 캐릭터의 이름, 그림). 비교가 받아 둔 주소를 쓰고 없으면 앱 키로 받는다."""

    async def face(target: Target) -> tuple[str, bytes | None]:
        url = await compare_data.image_url(deps, Player(**vars(target)))
        picture = pose_image(deps.nexon, url, "A00", "E02")
        return target.nickname, await compare_data.picture(picture, None)

    seats = await broadcast._seats(deps, guild_id, user_ids)
    found = await asyncio.gather(*(face(target) for _, target in seats.values()))
    return dict(zip(seats, found, strict=True))
