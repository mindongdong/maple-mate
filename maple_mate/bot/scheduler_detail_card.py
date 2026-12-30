"""스케줄러 캐릭터 상세 카드 — 한 캐릭터의 남은 것 (순수 렌더, ADR-0036). 시안은 docs/mockups/visual-refresh/스케줄러."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .scheduler_home_card import BADGE_ROOM, day_text, left_text, png, progress
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3, _S4 = PX["space-2"], PX["space-3"], PX["space-4"]
_RIGHT = WIDTH - _S4
_HEAD = 168  # 머리의 높이. 바닥선까지
_HALF = 34  # 전신이 글까지 오지 않는 폭(원본 px)
_TITLE_H = 38
_ITEM_W, _ITEM_H = (_RIGHT - _S4 - _S2) / 2, 48
_GAP = 20


class Item(NamedTuple):
    """남은 것 하나."""

    name: str
    extra: str = ""  # 이름 옆의 난이도나 횟수
    when: str = ""  # 칸 오른쪽의 마감이나 묶음


def render_scheduler_detail(
    row: HomeRow,
    info: str,
    today: Sequence[Item],
    later: Sequence[Item],
    picture: bytes | None,
    day: date,
    *,
    badge: str | None = None,
) -> bytes:
    """info = 레벨과 월드. picture = 캐릭터 PNG(300×300). badge = 맨 아래의 표시 알약."""
    parts = [_block_height(items) for items in (today, later) if items]
    if row.done:
        parts.append(SIZE_BODY)
    height = _HEAD + _S4 + sum(parts) + _GAP * (len(parts) - 1) + _S4
    c = Canvas(WIDTH, height + (BADGE_ROOM if badge else 0))
    _head(c, row, info, picture, day)
    y = _HEAD + _S4
    if today:
        title = texts.SCHEDULER_DUE_TODAY
        c.text(_S4, y, title, SIZE_TITLE, NAME, bold=True, anchor="la")
        y = _items(c, today, y, urgent=True)
    if later:
        title = texts.SCHEDULER_LATER.format(count=len(later))
        c.text(_S4, y + 3, title, SIZE_BODY, MUTED, anchor="la")
        y = _items(c, later, y, urgent=False)
    if row.done:
        completed = texts.SCHEDULER_COMPLETED.format(count=row.done)
        c.text(_S4, y, completed, SIZE_BODY, MUTED, anchor="la")
    if badge:
        c.badge(badge)
    return png(c.image)


def _head(c: Canvas, row: HomeRow, info: str, picture: bytes | None, day: date) -> None:
    image = load_character(picture)
    if image is not None:
        image = fade_sides(image, _HALF)
    c.character(image, 88, _HEAD - 1, zoom=2 if image else 1.6, half=_HALF, height=80)
    c.box(_S4, _HEAD - 1, _RIGHT, _HEAD + 2, 1, LINE)
    x = 168
    title = f"{texts.SCHEDULER_TITLE} · {day_text(day)}"
    c.text(x, 30, title, SIZE_BODY, MUTED, anchor="la")
    left, color = left_text(row.today, row.later), ACCENT if row.today else NAME
    c.text(_RIGHT, 56, left, SIZE_VALUE, color, bold=True, anchor="ra")
    room = _RIGHT - x - c.width(left, SIZE_VALUE, True) - _S3
    name = c.fit(row.name, SIZE_NAME, True, room)
    c.text(x, 61, name, SIZE_NAME, NAME, bold=True, anchor="la")
    c.text(x, 98, info, SIZE_BODY, MUTED, anchor="la")
    progress(c, x, _RIGHT, 134, row)


def _block_height(items: Sequence[Item]) -> int:
    return _TITLE_H + -(-len(items) // 2) * (_ITEM_H + _S2) - _S2


def _items(c: Canvas, items: Sequence[Item], y: float, *, urgent: bool) -> float:
    """y 에서 시작하는 덩어리의 칸들. 다음 덩어리의 y 를 돌려준다."""
    for i, item in enumerate(items):
        line, column = divmod(i, 2)
        x = _S4 + column * (_ITEM_W + _S2)
        _item(c, item, x, y + _TITLE_H + line * (_ITEM_H + _S2), urgent)
    return y + _block_height(items) + _GAP


def _item(c: Canvas, item: Item, x: float, y: float, urgent: bool) -> None:
    """항목 칸. 이름이 길면 줄이고, 난이도와 마감은 다 보인다."""
    c.box(x, y, x + _ITEM_W, y + _ITEM_H, PX["radius-md"], TILE)
    left, right, middle = x + _S3, x + _ITEM_W - _S3, y + _ITEM_H / 2
    if item.when:
        c.text(right, middle, item.when, SIZE_BODY, MUTED, anchor="rm")
        right -= c.width(item.when, SIZE_BODY, False) + 12
    if item.extra:
        right -= c.width(item.extra, SIZE_BODY, False) + _S2
    size, color = (SIZE_TITLE, NAME) if urgent else (SIZE_BODY, TEXT)
    name = c.fit(item.name, size, urgent, right - left)
    c.text(left, middle, name, size, color, bold=urgent, anchor="lm")
    if item.extra:
        left += c.width(name, size, urgent) + _S2
        c.text(left, middle, item.extra, SIZE_BODY, MUTED, anchor="lm")
