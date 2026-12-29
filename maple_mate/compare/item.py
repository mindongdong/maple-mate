"""카드에 나온 사람들의 아이템. #118 이 채운다."""

from __future__ import annotations

import discord

from .context import Context, Notice, Screen


def button(ctx: Context, screen: Screen) -> discord.ui.Button | None:
    """비교할 사람은 `screen.cast` 다."""
    return None


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:item:<화면>:<분야>:<월드>:<ID들>:<부위>`"""
    return None
