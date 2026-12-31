"""스케줄러 캐릭터 상세 카드 — 한 캐릭터의 남은 것 (순수 렌더, ADR-0036)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import NamedTuple

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import corner_badge
from .scheduler_home_card import day_text, draw_left, progress

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_RIGHT = WIDTH - PAD
_HEAD = 150  # 머리의 높이. 바닥선까지
_TITLE_H = 38
_TODAY_H, _LATER_H = 44, 38  # 한 줄의 높이
_COLUMNS = 32  # 두 줄 사이
_LONG = 6  # 이보다 많으면 한 줄에 둘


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
    """info = 레벨과 월드. picture = 캐릭터 PNG(300×300). badge = 오른쪽 위의 표시(마지막 값의 시각)."""
    top = _HEAD + (40 if badge else 0)
    parts = [
        _TITLE_H + _lines(items) * high + 12
        for items, high in ((today, _TODAY_H), (later, _LATER_H))
        if items
    ]
    line = 12 if len(parts) == 2 else 0  # 두 덩어리 사이의 선
    height = top + 8 + sum(parts) + line + (36 if row.done else 4)
    c = Canvas(WIDTH, height, ((110, 80, 260, 0.2),))
    if badge:
        corner_badge(c, badge)
    _head(c, row, info, picture, day, top)
    y = top + 8
    if today:
        y = _block(c, texts.SCHEDULER_DUE_TODAY, today, y, urgent=True)
        if later:
            c.hair(PAD, _RIGHT, y, 0.6)
            y += 12
    if later:
        title = texts.SCHEDULER_LATER.format(count=len(later))
        y = _block(c, title, later, y, urgent=False)
    if row.done:
        completed = texts.SCHEDULER_COMPLETED.format(count=row.done)
        c.text(PAD, y + 14, completed, SIZE_NOTE, MUTED)
    return c.still()


def _head(
    c: Canvas, row: HomeRow, info: str, picture: bytes | None, day: date, top: float
) -> None:
    body = load_character(picture)
    c.character(body, 88, top - 3, zoom=1.9, room=126, half=34)
    c.hair(PAD, _RIGHT, top - 4, 1)
    x = 156
    wide = draw_left(c, row.today, row.later, top - 72)
    c.text(_RIGHT, top - 40, day_text(day), SIZE_NOTE, MUTED, anchor="rs")
    room = _RIGHT - x - max(wide, 170) - 16
    name = c.fit(row.name, SIZE_NAME, True, room)
    c.text(x, top - 82, name, SIZE_NAME, NAME, bold=True)
    c.text(x, top - 54, c.fit(info, SIZE_NOTE, False, room), SIZE_NOTE, MUTED)
    progress(c, x, _RIGHT - 190, top - 34, row)


def _lines(items: Sequence[Item]) -> int:
    return len(items) if len(items) <= _LONG else -(-len(items) // 2)


def _block(
    c: Canvas, title: str, items: Sequence[Item], y: float, *, urgent: bool
) -> float:
    """y 에서 시작하는 덩어리. 다음 덩어리의 y 를 돌려준다. 많으면 두 줄로 나눠 왼쪽부터 채운다."""
    high = _TODAY_H if urgent else _LATER_H
    c.text(PAD, y + 26, title, SIZE_BODY, ACCENT[1] if urgent else TEXT, bold=True)
    lines = _lines(items)
    two = lines < len(items)
    width = (WIDTH - PAD * 2 - (_COLUMNS if two else 0)) / (2 if two else 1)
    for i, item in enumerate(items):
        column, line = divmod(i, lines)
        x = PAD + column * (width + _COLUMNS)
        _item(c, item, x, x + width, y + _TITLE_H + line * high + 28, urgent)
    return y + _TITLE_H + lines * high + 12


def _item(
    c: Canvas, item: Item, left: float, right: float, y: float, urgent: bool
) -> None:
    """한 줄. 이름이 길면 줄이고, 난이도와 마감은 다 보인다. y 는 밑선."""
    if urgent:
        c.ring(left + 8, y - 8, 6, ACCENT[1])
        left += 28
    if item.when:
        c.text(right, y, item.when, SIZE_NOTE, MUTED, anchor="rs")
        right -= c.width(item.when, SIZE_NOTE, False) + 12
    if item.extra:
        right -= c.width(item.extra, SIZE_NOTE, False) + 10
    size, color = (SIZE_TITLE, NAME) if urgent else (SIZE_BODY, TEXT)
    name = c.fit(item.name, size, urgent, right - left)
    c.text(left, y, name, size, color, bold=urgent)
    if item.extra:
        left += c.width(name, size, urgent) + 10
        c.text(left, y, item.extra, SIZE_NOTE, MUTED)
