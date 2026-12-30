"""한 명 카드와 친구 초대. 둘이 된 뒤에도 9명까지는 둘째 줄에 `친구 초대하기` 가 있다 (#113, #282)."""

from __future__ import annotations

import asyncio
from datetime import date

import discord

from ..bot import status, texts
from ..bot.names import safe_name
from ..bot.solo_card import render_solo
from ..character.motion import pose_image
from ..news.rules import news_day
from ..nexon.client import KST
from . import cast, data, limits
from .context import Context, Notice, Player

# 채널 → 초대 글을 마지막으로 올린 날. 재시작으로 사라지면 그날 한 번 더 올릴 수 있다.
_invited: dict[int, date] = {}


def alone(ctx: Context) -> bool:
    """이 월드의 참여자가 나 한 명인지. 그러면 분야가 없고 전투력만 보여 준다. 강화 운을 끈 친구도 센다."""
    return [p.discord_user_id for p in (*ctx.players, *ctx.hidden)] == [ctx.me]


async def draw(
    ctx: Context,
    player: Player,
    image_url: str | None,
    value: str,
    *,
    title: str,
    detail: str = "",
    sub: str = "",
    exp: float | None = None,
) -> bytes:
    """참여자가 한 명이거나, 한 명만 값이 있거나, 참여하기 전일 때의 카드.

    detail 은 캐릭터 이름 앞에, sub 는 값 아래에 적는 말, exp 는 레벨의 경험치 막대다.
    """
    caption = texts.SOLO_CAPTION if alone(ctx) else ""
    if not ctx.joined:
        caption = texts.COMPARE_NOT_JOINED
    image = await data.picture(
        pose_image(ctx.deps.nexon, image_url, "A00", "E02"), None
    )
    return await asyncio.to_thread(
        render_solo,
        player.nickname,
        player.owner,
        value,
        title=title,
        detail=detail,
        sub=sub,
        exp=exp,
        caption=caption,
        image=image,
        **ctx.marks,
    )


def button(ctx: Context) -> discord.ui.Button | None:
    """참여자가 한 명일 때 분야 버튼 대신 나오는 버튼."""
    return invite_button() if alone(ctx) else None


def more_button(ctx: Context) -> discord.ui.Button | None:
    """친구가 참여한 뒤 둘째 줄에 두는 회색 버튼.

    참여 인원은 두 월드를 합친 서버 전체다. 10명부터는 이 자리를 `전체 순위` 가 쓴다.
    """
    joined = {
        p.discord_user_id for ps in (*ctx.people.values(), ctx.hidden) for p in ps
    }
    if (
        alone(ctx)
        or len(joined) >= cast.RANKING
        or not limits.can_write(ctx.interaction)
        or all(m.bot or m.id in joined for m in ctx.interaction.guild.members)
    ):
        return None
    button = invite_button()
    button.style, button.row = discord.ButtonStyle.secondary, 1
    return button


def invite_button() -> discord.ui.Button:
    return _next(texts.INVITE_BUTTON, "mm:invite")


async def invite(ctx: Context, values: list[str]) -> Notice | None:
    """`mm:invite` — 참여 안내를 채널에 공개로 올린다. 채널마다 하루 한 번."""
    if values:
        return None
    interaction = ctx.interaction
    if not limits.can_write(interaction):
        return Notice(status.empty(texts.INVITE_CLOSED))
    channel = interaction.channel_id
    today = news_day(interaction.created_at.astimezone(KST))
    before = _invited.get(channel, date.min)
    if before >= today:
        return Notice(status.empty(texts.INVITE_ALREADY))
    if (left := limits.post(interaction)) is not None:
        raise limits.TooSoon(left)
    _invited[channel] = today  # 보내기 전에 적는다 — 여럿이 함께 눌러도 한 장이다
    view = discord.ui.View()
    # 클릭은 시작하기 흐름(#106)이 받는다.
    view.add_item(_next(texts.INVITE_START, "mm:start:open"))
    text = texts.INVITE.format(who=safe_name(interaction.user.display_name))
    try:
        await interaction.followup.send(embed=status.empty(text), view=view)
    except Exception:
        _invited[channel] = before
        raise
    return Notice(status.empty(texts.INVITE_POSTED))


def _next(label: str, custom_id: str) -> discord.ui.Button:
    """다음 행동 버튼."""
    style = discord.ButtonStyle.primary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)
