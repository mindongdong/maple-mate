"""순위 얼굴 칸과 전체 순위 카드 (순수 렌더, `asyncio.to_thread` 호출 전제)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    METAL,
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
from .card_parts import both_names, rank_mark, same_size, title_row

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_CELL_ROW, _CELL_TALL = 60, 82  # 시상대 밑의 한 줄. 값 아래에 횟수가 있으면 뒤의 것
_TOP, _ROW = 74, 80  # 전체 순위의 제목 줄과 한 줄
_COLUMNS = 28  # 두 줄 사이
_VALUE = 150  # 넓은 칸에서 값이 이보다 길면 글자를 줄인다


@dataclass(frozen=True)
class RankCell:
    """얼굴 칸의 한 사람. 순위는 부르는 쪽이 정한다."""

    rank: int
    name: str
    owner: str  # 서버 별명. 없으면 빈 문자열
    value: str
    image: bytes | None = None  # 캐릭터 PNG(300×300)
    sub: str = ""  # 값 아래에 적는 작은 글 (성공 횟수)


def cell_row(cells: Sequence[RankCell]) -> int:
    """시상대 밑의 한 줄의 높이. 한 카드에서는 모든 줄이 같다."""
    return _CELL_TALL if any(cell.sub for cell in cells) else _CELL_ROW


def draw_rank_cells(
    c: Canvas,
    cells: Sequence[RankCell],
    spots: Sequence[tuple[float, float]],
    width: float,
) -> None:
    """시상대 밑의 칸 모두. spots = 칸마다 (왼쪽, 세로 가운데). 별명 아래에 값, 그 아래에 횟수를 쓴다."""
    text_x, room = 92, width - 92 - 10
    for cell, (x, y) in zip(cells, spots, strict=True):
        rank_mark(c, x + 18, y, 12, cell.rank, SIZE_BODY)
        c.face(load_character(cell.image), x + 58, y, 21)
        owner = c.fit(both_names(c, cell.owner, cell.name)[0], SIZE_BODY, True, room)
        up = 11 if cell.sub else 0
        c.text(x + text_x, y - 3 - up, owner, SIZE_BODY, NAME, bold=True)
        c.number(x + text_x, y + 20 - up, cell.value, SIZE_NOTE, TEXT, unit=MUTED)
        c.text(x + text_x, y + 32, cell.sub, SIZE_NOTE, MUTED)


def render_rank_page(
    title: str, count: int, cells: Sequence[RankCell], **marks
) -> bytes:
    """전체 순위 한 쪽 1~10명. 두 줄로 나눠 왼쪽 줄부터 채운다.

    count 는 참여 인원, marks 는 `title_row` 에 넘기는 표시다.
    """
    per_column = -(-len(cells) // 2)
    c = Canvas(WIDTH, _TOP + per_column * _ROW + 20, ((120, 40, 420, 0.1),))
    title_row(c, title, count=count, **marks)
    width = (WIDTH - PAD * 2 - _COLUMNS) / 2
    # 값의 글자 크기는 한 카드의 모든 칸이 같다
    sizes = (SIZE_NAME, SIZE_TITLE, SIZE_BODY, SIZE_NOTE)
    size = same_size(c, [cell.value for cell in cells], _VALUE, sizes, number=True)
    for i, cell in enumerate(cells):
        column, row = divmod(i, per_column)
        x, y = PAD + column * (width + _COLUMNS), _TOP + row * _ROW
        if row:
            c.hair(x, x + width, y)
        _wide_cell(c, cell, x, y + _ROW / 2, x + width, size)
    return c.still()


def _wide_cell(
    c: Canvas, cell: RankCell, x: float, y: float, right: float, size: int
) -> None:
    """별명 아래에 캐릭터 이름, 오른쪽 끝에 값. y 는 세로 가운데."""
    rank_mark(c, x + 15, y, 13, cell.rank, SIZE_BODY)
    metal = METAL.get(cell.rank)
    c.face(load_character(cell.image), x + 60, y, 23, metal)
    at = y - 2 if cell.sub else y + 9
    c.number(right, at, cell.value, size, NAME, unit=TEXT, anchor="rs")
    if cell.sub:
        c.text(right, y + 23, cell.sub, SIZE_NOTE, MUTED, anchor="rs")
    taken = max(c.number_width(cell.value, size), c.width(cell.sub, SIZE_NOTE, False))
    left = x + 96
    room = right - taken - 12 - left
    owner, name = both_names(c, cell.owner, cell.name)
    owner = c.fit(owner, SIZE_TITLE, True, room)
    c.text(left, y - 2 if name else y + 8, owner, SIZE_TITLE, NAME, bold=True)
    if name:
        name = c.fit(name, SIZE_NOTE, False, room)
        c.text(left, y + 23, name, SIZE_NOTE, MUTED)
