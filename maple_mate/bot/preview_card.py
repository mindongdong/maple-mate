"""공유 링크의 미리보기 그림 (순수 렌더, `asyncio.to_thread` 호출 전제, #366).

대화방에서 작게 보이므로 글이 없다. 무엇인지는 링크의 제목이 말한다. 카카오톡이 위아래를 자르지 않는 2:1 이고,
실제 크기는 800×400 이다.
"""

from __future__ import annotations

from collections.abc import Sequence

from .canvas import (
    GRADE_COLORS,
    METAL,
    NAME,
    NEUTRAL,
    SIZE_BIG,
    SIZE_MOMENT,
    Canvas,
    load_character,
)
from .item_compare_card import Gear, draw_icon

_WIDTH, _HEIGHT = 400, 200
_TOPS = {0: 112, 1: 126, 2: 138, 3: 146}  # 앞선 사람부터 단상의 위
_GAP, _SIDE = 8, 20
_HEAD = 10  # 캐릭터가 넘지 않는 높이
_WIDEST = 130  # 둘이 서도 단상이 이보다 넓지 않다


def render_preview(people: Sequence[tuple[int, bytes | None]]) -> bytes:
    """왼쪽부터 (순위, 캐릭터 PNG) 둘에서 넷. 카드와 같은 순서다."""
    c = Canvas(_WIDTH, _HEIGHT, ((_WIDTH / 2, 60, 200, 0.24),))
    count = len(people)
    column = min(_WIDEST, (_WIDTH - _SIDE * 2 - _GAP * (count - 1)) / count)
    order = sorted({rank for rank, _ in people})
    spots = []
    for i, (rank, image) in enumerate(people):
        x = _WIDTH / 2 + (i - (count - 1) / 2) * (column + _GAP)
        top, metal = _TOPS[order.index(rank)], METAL.get(rank, NEUTRAL)
        c.stage(x, column, top, _HEIGHT, metal, 0.55 if rank in METAL else 0.2)
        size = SIZE_MOMENT if rank == order[0] and rank < 100 else SIZE_BIG
        shine = (NAME, *metal[:2])
        y = (top + _HEIGHT) / 2 + size * 0.36 + 2
        c.text(x, y, str(rank), size, shine, bold=True, anchor="ms")
        spots.append((top, x, image))
    # 낮은 단상부터 그려 날개와 망토가 옆 사람을 가리지 않게 한다
    for top, x, image in sorted(spots, key=lambda spot: -spot[0]):
        body, room = load_character(image), top - _HEAD
        c.character(body, x, top + 2, zoom=1.5, room=room)
    return c.still(png=True)


def render_brag_preview(image: bytes | None, gear: Gear) -> bytes:
    """왼쪽에 캐릭터, 오른쪽에 장비 그림."""
    c = Canvas(_WIDTH, _HEIGHT, ((120, 80, 190, 0.26),))
    c.glow(120, 110, 130, GRADE_COLORS.get(gear.potential, NEUTRAL[1]), 0.12)
    c.character(load_character(image), 120, 184, zoom=2.5, room=168)
    draw_icon(c, gear, 276, 100, 60)
    return c.still(png=True)
