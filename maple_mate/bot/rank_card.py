"""순위 얼굴 칸과 전체 순위 카드 PNG (순수 렌더, `asyncio.to_thread` 호출 전제)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    BADGE_ROW,
    DARK,
    MUTED,
    NAME,
    NEUTRAL,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_TITLE,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
CELL_HEIGHT = 72
_FACE = 52
_PAD, _GAP = PX["space-4"], PX["space-2"]
_HEADER = 68


@dataclass(frozen=True)
class RankCell:
    """얼굴 칸의 한 사람. 순위와 주황은 부르는 쪽이 정한다."""

    rank: int
    name: str
    value: str
    image: bytes | None = None  # 캐릭터 PNG(300×300)
    tied: bool = False
    accent: bool = False  # 순위 숫자를 주황으로 (1위)
    mine: bool = False


def draw_rank_cell(c: Canvas, cell: RankCell, x: float, y: float, width: float) -> None:
    c.box(x, y, x + width, y + CELL_HEIGHT, PX["radius-md"], TILE)
    color, center = ACCENT if cell.accent else MUTED, x + 21
    size = SIZE_TITLE if cell.rank < 100 else SIZE_SMALL
    rank_y = y + CELL_HEIGHT / 2
    if cell.tied:  # 옆으로 쓰면 이름 자리가 모자라 숫자 위에 작게 올린다
        c.text(center, y + 24, "공동", SIZE_NOTE, color, bold=True, anchor="mm")
        rank_y = y + 47
    c.text(center, rank_y, str(cell.rank), size, color, bold=True, anchor="mm")
    c.face(load_character(cell.image), x + 42, y + 10, _FACE)

    left, right = x + 104, x + width - _GAP
    if cell.mine:
        pill = c.pill_width("나", SIZE_NOTE)
        c.pill(right - pill / 2, y + _GAP, "나", SIZE_NOTE, DARK, NEUTRAL)
        right -= pill + PX["space-1"]
    name = c.fit(c.printable(cell.name), SIZE_BODY, True, int(right - left))
    c.text(left, y + 12, name, SIZE_BODY, NAME, bold=True, anchor="la")
    c.text(left, y + 41, cell.value, SIZE_NOTE, MUTED, anchor="la")


def render_rank_page(
    title: str, count: int, cells: Sequence[RankCell], *, badge: str | None = None
) -> bytes:
    """전체 순위 한 쪽 1~10명 → PNG. count = 참여 인원. 두 줄로 나눠 왼쪽 줄부터 채운다."""
    per_column = -(-len(cells) // 2)
    bottom = _HEADER + per_column * (CELL_HEIGHT + _GAP) - _GAP
    c = Canvas(WIDTH, bottom + (_PAD - _GAP + BADGE_ROW if badge else _PAD))
    c.heading(24, title, f"{count}명")
    width = (WIDTH - _PAD * 2 - _GAP) / 2
    for i, cell in enumerate(cells):
        column, row = divmod(i, per_column)
        x = _PAD + column * (width + _GAP)
        draw_rank_cell(c, cell, x, _HEADER + row * (CELL_HEIGHT + _GAP), width)
    if badge:
        c.badge(badge)
    return c.png()
