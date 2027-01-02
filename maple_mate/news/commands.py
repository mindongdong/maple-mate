"""소식에 붙는 버튼 (ADR-0031).

고정 custom_id 라 봇이 재시작해도 동작하고(ADR-0026), 답은 모두 누른 사람만 본다(ADR-0034).
`축하하기` 만 채널의 소식을 고친다. 본문의 맨 아래에 누른 사람의 이름을 더한다(#304).
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import suppress
from weakref import WeakValueDictionary

import discord

from ..bot import cooldowns, status, texts
from ..bot.scope import in_uninvited_guild
from ..compare import people
from ..onboarding import start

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


def _button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def message_view(
    compare_id: str | None = None,
    gear_id: str | None = None,
    graph_id: str | None = None,
    *,
    cheer: bool = False,
) -> discord.ui.View:
    """모든 소식에 붙는 버튼. compare_id = `비교하기`, gear_id = `내 것과 비교`, graph_id = `30일 보기` 가 여는 화면.

    cheer = `축하하기` 를 붙일지. 파랑은 앞의 하나다.
    """
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    if gear_id is not None:
        view.add_item(_button(texts.NEWS_GEAR, gear_id, primary=True))
    if compare_id is not None:
        view.add_item(_button(texts.NEWS_COMPARE, compare_id, primary=gear_id is None))
    if graph_id is not None:
        view.add_item(_button(texts.GRAPH_WEEKLY_MONTH, graph_id))
    if cheer:
        view.add_item(_button(texts.NEWS_CHEER, CHEER_ID))
    # `내 것과 비교` 가 있으면 한 줄에 다 들어가지 않는다
    view.add_item(start.settings_button(row=None if gear_id is None else 1))
    return view


# ── 축하하기 (#304) ─────────────────────────────────────────────────────────


async def handle_component(interaction: discord.Interaction) -> None:
    """`축하하기` 면 처리한다(그 외는 무시). 남기지 못한 까닭은 누른 사람에게만 알린다."""
    custom_id = (interaction.data or {}).get("custom_id")
    if (
        custom_id != CHEER_ID
        or interaction.guild_id is None
        or in_uninvited_guild(interaction)
        or not _has_cheer(interaction.message)
    ):
        return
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
