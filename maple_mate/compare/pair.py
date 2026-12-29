"""둘이 선 카드 — 우클릭 `나와 비교`. #114 가 채운다."""

from __future__ import annotations

from .context import Context, Notice, Screen


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:pair:<분야>:<월드>:<ID들>`"""
    return None
