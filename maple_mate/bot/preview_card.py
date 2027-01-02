"""공유 링크의 미리보기 그림 (순수 렌더, `asyncio.to_thread` 호출 전제, #366).

대화방에서 작게 보이므로 글이 없다. 무엇인지는 링크의 제목이 말한다. 카카오톡이 위아래를 자르지 않는 2:1 이고,
실제 크기는 800×400 이다. 카드와 같은 무대라 눌렀을 때 그림이 이어진다.
"""

from __future__ import annotations

from collections.abc import Sequence

from .canvas import (
    ACCENT,
    METAL,
    NAME,
    NEUTRAL,
    SIZE_BIG,
    SIZE_MOMENT,
    Canvas,
    load_character,
)
from .card_parts import rank_mark
from .item_compare_card import Gear, draw_icon

_WIDTH, _HEIGHT = 400, 200
_TOPS = {0: 130, 1: 144, 2: 154, 3: 160}  # 앞선 사람부터 단상의 위
_GAP, _SIDE = 8, 20
_HEAD = 10  # 캐릭터가 넘지 않는 높이
_PAIR_X = (122, 278)
_LEVEL_FLOOR = 156

People = Sequence[tuple[int, bytes | None]]  # 왼쪽부터 (순위, 캐릭터 PNG)


def _stage(people: People, xs: Sequence[float]) -> Canvas:
    """빛은 그림이 있는 사람의 뒤에서 번진다."""
    shown = [x for x, (_, image) in zip(xs, people, strict=True) if image]
    return Canvas(_WIDTH, _HEIGHT, [(x, 80, 150, 0.3) for x in shown])


def render_preview(people: People) -> bytes:
    """시상대. 셋이나 넷, 둘이면 두 사람 카드처럼 앞선 사람이 크고 주황이다."""
    if len(people) == 2:
        return _pair(people)
    count = len(people)
    column = (_WIDTH - _SIDE * 2 - _GAP * (count - 1)) / count
    xs = [_WIDTH / 2 + (i - (count - 1) / 2) * (column + _GAP) for i in range(count)]
    order = sorted({rank for rank, _ in people})
    c = _stage(people, xs)
    spots = []
    for x, (rank, image) in zip(xs, people, strict=True):
        top, metal = _TOPS[order.index(rank)], METAL.get(rank, NEUTRAL)
        c.stage(x, column, top, _HEIGHT, metal, 0.55 if rank in METAL else 0.2)
        size = SIZE_MOMENT if rank == order[0] and rank < 100 else SIZE_BIG
        y = (top + _HEIGHT) / 2 + size * 0.36 + 1
        shine = (NAME, *metal[:2])
        c.text(x, y, str(rank), size, shine, bold=True, anchor="ms")
        spots.append((top, x, image))
    # 낮은 단상부터 그려 날개와 망토가 옆 사람을 가리지 않게 한다
    for top, x, image in sorted(spots, key=lambda spot: -spot[0]):
        c.character(load_character(image), x, top + 2, zoom=1.7, room=top - _HEAD)
    return c.still(png=True)


def _pair(people: People) -> bytes:
    c = _stage(people, _PAIR_X)
    best = min(rank for rank, _ in people)
    tied = people[0][0] == people[1][0]
    for x, (rank, image) in zip(_PAIR_X, people, strict=True):
        first = rank == best and not tied
        top, zoom = (146, 1.9) if tied else (138, 1.9) if first else (154, 1.7)
        metal, shine = (ACCENT, 0.34) if first else (NEUTRAL, 0.16)
        c.stage(x, 148, top, _HEIGHT, metal, shine)
        rank_mark(c, x, (top + _HEIGHT) / 2 + 2, 14, rank)
        c.character(load_character(image), x, top + 2, zoom=zoom, room=top - _HEAD)
    return c.still(png=True)


def render_level_preview(people: People) -> bytes:
    """레벨. 단상이 없고 바닥선 아래에 순위가 온다."""
    gap = 120 if len(people) == 3 else 156
    xs = [_WIDTH / 2 + (i - (len(people) - 1) / 2) * gap for i in range(len(people))]
    c = _stage(people, xs)
    c.hair(_SIDE, _WIDTH - _SIDE, _LEVEL_FLOOR, 1)
    for x, (rank, image) in zip(xs, people, strict=True):
        body = load_character(image)
        c.character(body, x, _LEVEL_FLOOR + 1, zoom=2, room=_LEVEL_FLOOR - _HEAD - 6)
        rank_mark(c, x, 178, 13, rank)
    return c.still(png=True)


def render_brag_preview(image: bytes | None, gear: Gear) -> bytes:
    """왼쪽에 캐릭터, 오른쪽에 장비 그림."""
    c = Canvas(_WIDTH, _HEIGHT, ((116, 80, 190, 0.26),))
    c.character(load_character(image), 116, 186, zoom=2.5, room=170)
    draw_icon(c, gear, 282, 100, 64)
    return c.still(png=True)
