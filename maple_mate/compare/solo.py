"""한 명 카드와 친구 초대. 문구와 `친구 초대하기` 는 #113 이 채운다."""

from __future__ import annotations

import asyncio

import discord

from ..bot.solo_card import render_solo
from ..character.motion import pose_image
from . import data
from .cast import Place
from .context import Context, Notice, Screen


async def draw(
    ctx: Context,
    place: Place,
    image_url: str | None,
    detail: str,
    label: str,
    value: str,
) -> bytes:
    """참여자가 한 명이거나 한 명만 값이 있을 때의 카드."""
    image = await data.picture(
        pose_image(ctx.deps.nexon, image_url, "A00", "E02"), None
    )
    return await asyncio.to_thread(
        render_solo,
        place.player.nickname,
        detail,
        label,
        value,
        image=image,
        badge=ctx.badge,
    )


def button(ctx: Context) -> discord.ui.Button | None:
    """참여자가 한 명일 때 분야 버튼 대신 나오는 버튼."""
    return None


async def invite(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:invite`"""
    return None
