"""순위 얼굴 칸과 전체 순위 카드 PNG (순수 렌더, `asyncio.to_thread` 호출 전제)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    DARK,
    MUTED,
    NAME,
    NEUTRAL,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import same_size, title_row
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
CELL_HEIGHT = 72
_FACE = 52
_PAD, _GAP = PX["space-4"], PX["space-2"]
_HEADER = 60  # 제목 줄
_LEFT = 102  # 칸의 왼쪽 끝에서 별명까지
_VALUE = 132  # 넓은 칸에서 값이 이보다 길면 글자를 줄인다
_ME = 32, 22  # `나` 알약의 폭과 높이


@dataclass(frozen=True)
class RankCell:
    """얼굴 칸의 한 사람. 순위와 주황은 부르는 쪽이 정한다."""

    rank: int
    name: str
    owner: str  # 서버 별명. 없으면 빈 문자열
    value: str
    image: bytes | None = None  # 캐릭터 PNG(300×300)
    tied: bool = False
    accent: bool = False  # 순위 숫자를 주황으로 (1위)
    mine: bool = False
    sub: str = ""  # 값 아래에 적는 작은 글 (강화 횟수)


def draw_rank_cells(
    c: Canvas,
    cells: Sequence[RankCell],
    spots: Sequence[tuple[float, float]],
    width: float,
    *,
    wide: bool = False,
) -> None:
    """한 카드의 얼굴 칸 모두. spots = 칸마다 왼쪽 위.

    값의 글자 크기는 모든 칸을 보고 하나로 정한다. 칸마다 고르면 한 카드에 섞인다(#354).
    """
    room = _VALUE if wide else width - _LEFT - _GAP
    sizes = (SIZE_TITLE, SIZE_BODY) if wide else (SIZE_BODY, SIZE_SMALL)
    if wide and any(cell.sub for cell in cells):  # 별명의 자리를 줄이지 않는다
        sizes = (SIZE_BODY,)
    size = same_size(c, [cell.value for cell in cells], room, sizes, bold=wide)
    for cell, (x, y) in zip(cells, spots, strict=True):
        _draw_cell(c, cell, size, x, y, width, wide=wide)


def _draw_cell(
    c: Canvas,
    cell: RankCell,
    value_size: int,
    x: float,
    y: float,
    width: float,
    *,
    wide: bool,
) -> None:
    """좁은 칸은 별명 아래에 값, 넓은 칸(wide)은 별명 아래에 캐릭터 이름이고 값은 오른쪽 끝이다.

    sub 는 어느 칸에서나 값 아래에 적는다. 넓은 칸의 줄은 별명, 캐릭터 이름과 높이가 같다(#357). 좁은 칸은
    별명, 값, sub 의 세 줄이라 별명을 작게 쓴다(#377).
    """
    c.box(x, y, x + width, y + CELL_HEIGHT, PX["radius-md"], TILE)
    color, center = ACCENT if cell.accent else TEXT, x + 21
    size = SIZE_TITLE if cell.rank < 100 else SIZE_SMALL
    rank_y = y + CELL_HEIGHT / 2
    if cell.tied:  # 옆으로 쓰면 이름 자리가 모자라 숫자 위에 작게 올린다
        c.text(center, y + 22, "공동", SIZE_NOTE, MUTED, bold=True, anchor="mm")
        rank_y = y + 45
    c.text(center, rank_y, str(cell.rank), size, color, bold=True, anchor="mm")
    c.face(load_character(cell.image), x + 42, y + 10, _FACE)

    left, right = x + _LEFT, x + width - _GAP
    name = c.printable(cell.name)
    owner = c.printable(cell.owner) or name
    if not wide:
        name_y, value_y = (24, 45) if cell.sub else (32, 58)
        sizes = (SIZE_BODY,) if cell.sub else (SIZE_TITLE, SIZE_BODY)
        _draw_owner(c, owner, cell.mine, left, y + name_y, right - left, sizes)
        value = c.fit(cell.value, value_size, False, int(right - left))
        c.text(left, y + value_y, value, value_size, TEXT, anchor="ls")
        c.text(left, y + 65, cell.sub, SIZE_SMALL, MUTED, anchor="ls")
        return
    value = cell.value
    right -= 4
    if cell.sub:
        c.text(right, y + 32, value, value_size, NAME, bold=True, anchor="rs")
        c.text(right, y + 57, cell.sub, SIZE_SMALL, MUTED, anchor="rs")
    else:
        middle = y + CELL_HEIGHT / 2
        c.text(right, middle, value, value_size, NAME, bold=True, anchor="rm")
    taken = max(c.width(value, value_size, True), c.width(cell.sub, SIZE_SMALL, False))
    room = right - taken - 12 - left
    if name == owner:  # 두 이름이 같거나 별명을 그릴 수 없다
        _draw_owner(c, owner, cell.mine, left, y + 44, room)
        return
    _draw_owner(c, owner, cell.mine, left, y + 32, room)
    name = c.fit(name, SIZE_SMALL, False, int(room))
    c.text(left, y + 57, name, SIZE_SMALL, MUTED, anchor="ls")


def _draw_owner(
    c: Canvas,
    owner: str,
    mine: bool,
    x: float,
    base_y: float,
    room: float,
    sizes: Sequence[int] = (SIZE_TITLE, SIZE_BODY),
) -> None:
    """별명과 바로 뒤의 `나` 알약. 넘치면 글자를 줄이고, 그래도 넘치면 말줄임표로 줄인다."""
    width, height = _ME
    room -= width + 6 if mine else 0
    size = same_size(c, [owner], room, sizes)
    owner = c.fit(owner, size, True, int(room))
    c.text(x, base_y, owner, size, NAME, bold=True, anchor="ls")
    if mine:
        x += c.width(owner, size, True) + 6
        y = base_y - 8
        c.box(x, y - height / 2, x + width, y + height / 2, height / 2, NEUTRAL)
        c.text(x + width / 2, y, "나", SIZE_NOTE, DARK, bold=True, anchor="mm")


def render_rank_page(
    title: str, count: int, cells: Sequence[RankCell], **marks
) -> bytes:
    """전체 순위 한 쪽 1~10명 → PNG. 두 줄로 나눠 왼쪽 줄부터 채운다.

    count 는 참여 인원, marks 는 `title_row` 에 넘기는 표시다.
    """
    per_column = -(-len(cells) // 2)
    c = Canvas(WIDTH, _HEADER + per_column * (CELL_HEIGHT + _GAP) - _GAP + 20)
    title_row(c, title, count=count, **marks)
    width = (WIDTH - _PAD * 2 - _GAP) / 2
    spots = []
    for i in range(len(cells)):
        column, row = divmod(i, per_column)
        x = _PAD + column * (width + _GAP)
        spots.append((x, _HEADER + row * (CELL_HEIGHT + _GAP)))
    draw_rank_cells(c, cells, spots, width, wide=True)
    return c.png()
