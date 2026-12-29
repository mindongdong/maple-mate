"""전체 순위. #115 가 채운다."""

from __future__ import annotations

import discord

from .context import Context, Notice, Screen


def button(ctx: Context) -> discord.ui.Button | None:
    return None


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:rank:<분야>:<월드>:<쪽>`"""
    return None
