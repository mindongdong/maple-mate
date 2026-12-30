"""스케줄러 캐릭터 상세 카드 — 한 캐릭터의 남은 것 (순수 렌더, ADR-0036). 시안은 docs/mockups/dm-scheduler/home-next.png."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_SMALL,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .scheduler_home_card import name_line, png, progress
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3, _S4 = PX["space-2"], PX["space-3"], PX["space-4"]
_FACE = 64
_TOP = _S4 + _FACE + _S4  # 머리의 높이
_TITLE_H = 30
_ITEM_H = 44
_SECTION_GAP = 20
_ITEM_W = (WIDTH - _S4 * 2 - _S2) / 2


@dataclass(frozen=True)
class Section:
    """작은 제목 하나와 그 아래의 남은 것."""

    title: str
    due: str  # 마감. 없으면 빈 글
    items: tuple[tuple[str, str], ...]  # (이름, 덧붙는 값)
    today: bool  # 마감이 오늘인지

    @property
    def height(self) -> int:
        lines = -(-len(self.items) // 2)
        return _TITLE_H + lines * (_ITEM_H + _S2) - _S2


def render_scheduler_detail(
    row: HomeRow, info: str, sections: Sequence[Section], face: bytes | None
) -> bytes:
    """info = 레벨과 월드. face = 캐릭터 PNG(300×300)."""
    heights = [section.height for section in sections]
    if row.done:
        heights.append(SIZE_SMALL)
    c = Canvas(WIDTH, _TOP + sum(heights) + _SECTION_GAP * (len(heights) - 1) + _S4)
    _head(c, row, info, face)
    y = _TOP
    for section in sections:
        _section(c, section, y)
        y += section.height + _SECTION_GAP
    if row.done:
        completed = texts.SCHEDULER_COMPLETED.format(count=row.done)
        c.text(_S4, y, completed, SIZE_SMALL, MUTED, anchor="la")
    return png(c.image)


def _head(c: Canvas, row: HomeRow, info: str, face: bytes | None) -> None:
    c.face(load_character(face), _S4, _S4, _FACE)
    x, right = _S4 + _FACE + _S3, WIDTH - _S4
    name_line(c, row, x, right, 22, SIZE_NAME, ACCENT if row.today else NAME)
    c.text(right, 63, info, SIZE_BODY, MUTED, anchor="ra")
    progress(c, x, right - c.width(info, SIZE_BODY, False) - _S3, 70, row)


def _section(c: Canvas, section: Section, y: float) -> None:
    c.text(_S4, y, section.title, SIZE_SMALL, TEXT, bold=True, anchor="la")
    if section.due:
        x = _S4 + c.width(section.title, SIZE_SMALL, True)
        c.text(x, y, f" · {section.due}", SIZE_SMALL, MUTED, anchor="la")
    for i, (name, extra) in enumerate(section.items):
        line, column = divmod(i, 2)
        x = _S4 + column * (_ITEM_W + _S2)
        _item(c, name, extra, x, y + _TITLE_H + line * (_ITEM_H + _S2))


def _item(c: Canvas, name: str, extra: str, x: float, y: float) -> None:
    """항목 칸. 이름이 길면 줄이고, 덧붙는 값은 다 보인다."""
    c.box(x, y, x + _ITEM_W, y + _ITEM_H, PX["radius-md"], TILE)
    x, middle = x + _S3, y + _ITEM_H / 2
    room = _ITEM_W - _S3 * 2
    if extra:
        room -= c.width(f" {extra}", SIZE_BODY, False)
    name = c.fit(name, SIZE_BODY, False, room)
    c.text(x, middle, name, SIZE_BODY, NAME, anchor="lm")
    if extra:
        x += c.width(f"{name} ", SIZE_BODY, False)
        c.text(x, middle, extra, SIZE_BODY, MUTED, anchor="lm")
