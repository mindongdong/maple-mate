"""자랑 카드 (순수 렌더, `asyncio.to_thread` 호출 전제). 한 사람의 장비 하나를 크게 보여 준다 (#293).

칭찬도 평가도 적지 않는다.
"""

from __future__ import annotations

from .canvas import (
    GRADE_COLORS,
    NAME,
    NEUTRAL,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    load_character,
)
from .card_parts import (
    MOMENT_END,
    MOMENT_ROOM,
    MOMENT_X,
    both_names,
    corner_badge,
    moment_body,
    moment_stage,
)
from .item_compare_card import Wearer, draw_icon, draw_words, has_words

_ICON = 52  # 그림의 절반 크기
_ICON_X = MOMENT_X + _ICON
_NAME_X = _ICON_X + _ICON + 20


def render_brag(
    person: Wearer, *, challengers: bool = False, png: bool = False
) -> bytes:
    """왼쪽에 전신, 오른쪽에 장비 그림과 별명, 아이템의 전체 이름, 그 아래에 아이템 줄과 같은 글."""
    gear = person.gear
    c = moment_stage(GRADE_COLORS.get(gear.potential, NEUTRAL[1]), 0.1)
    if challengers:
        corner_badge(c, "챌린저스")
    moment_body(c, load_character(person.image))
    middle = 104 if has_words(gear) else 160
    draw_icon(c, gear, _ICON_X, middle, _ICON)
    room = MOMENT_END - _NAME_X
    owner, _ = both_names(c, person.owner, person.name)
    owner = c.fit(owner, SIZE_NAME, False, room)
    lines = _item_lines(c, gear.name, room)
    y = middle - 4 - (len(lines) - 1) * 14
    c.text(_NAME_X, y, owner, SIZE_NAME, TEXT)
    for i, line in enumerate(lines, 1):
        c.text(_NAME_X, y + 6 + i * 28, line, SIZE_TITLE, NAME, bold=True)
    if has_words(gear):
        c.hair(MOMENT_X, MOMENT_END, 178, 0.7)
        draw_words(c, gear, MOMENT_X, 236, MOMENT_ROOM)
    return c.still(png=png)


def _item_lines(c, name: str, room: float) -> list[str]:
    """아이템의 전체 이름. 한 줄을 넘으면 낱말 단위로 두 줄까지."""
    words, first = c.printable(name).split(), ""
    while words and c.width(f"{first} {words[0]}".strip(), SIZE_TITLE, True) <= room:
        first = f"{first} {words.pop(0)}".strip()
    lines = [line for line in (first, " ".join(words)) if line]
    return [c.fit(line, SIZE_TITLE, True, room) for line in lines]
