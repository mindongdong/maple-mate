"""한 명 카드 — 참여 1명, 참여 전의 내 카드, 나만 값이 있을 때 (순수 렌더).

순위가 없는 카드라 메달도 주황도 없다.
"""

from __future__ import annotations

from .canvas import (
    MUTED,
    NAME,
    SIZE_BIG,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import (
    MOMENT_CX,
    MOMENT_END,
    MOMENT_ROOM,
    MOMENT_X,
    both_names,
    exp_bar,
    exp_text,
    same_size,
    title_row,
)

_HEIGHT, _FLOOR = 352, 318


def render_solo(
    name: str,
    owner: str,
    value: str,
    *,
    title: str,
    detail: str = "",
    sub: str = "",
    exp: float | None = None,
    caption: str = "",
    image: bytes | None = None,
    **marks,
) -> bytes:
    """예: `단풍이`, 별명 `민지`, `2억 8700만`, 제목 `전투력`, `Lv.286 79%`.

    sub 는 값 아래의 한 줄(`12번 중 5번 성공`), exp 는 값 옆의 % 와 그 밑의 경험치 막대(0~1),
    caption 은 맨 아래 한 줄, marks 는 `title_row` 에 넘기는 표시다.
    """
    c = Canvas(WIDTH, _HEIGHT, ((MOMENT_CX, 160, 260, 0.26), (560, 90, 380, 0.06)))
    body = load_character(image)
    c.character(body, MOMENT_CX, _FLOOR, zoom=3.4, room=_FLOOR - 66)
    down = 0 if caption else 14  # 맨 아래 줄이 없으면 글을 가운데로 내린다
    owner, name = both_names(c, owner, name)
    shown = c.fit(owner, SIZE_NAME, False, MOMENT_ROOM)
    c.text(MOMENT_X, 118 + down, shown, SIZE_NAME, TEXT)
    percent = exp_text(exp) if exp is not None else ""
    room = MOMENT_ROOM - (c.width(percent, SIZE_TITLE, False) + 12 if percent else 0)
    size = same_size(c, [value], room, (SIZE_MOMENT, SIZE_BIG, SIZE_VALUE), number=True)
    c.number(MOMENT_X - 2, 186 + down, value, size, NAME, unit=TEXT)
    if exp is None:
        c.hair(MOMENT_X, MOMENT_END, 220 + down, 0.7)
    else:
        x = MOMENT_X + c.number_width(value, size) + 10
        c.text(x, 186 + down, percent, SIZE_TITLE, MUTED)
        exp_bar(c, MOMENT_X, MOMENT_END, 217 + down, exp, height=6)
    below = " · ".join(filter(None, (sub, detail, name)))
    below = c.fit(below, SIZE_TITLE, False, MOMENT_ROOM)
    c.text(MOMENT_X, 256 + down, below, SIZE_TITLE, TEXT)
    if caption:
        caption = c.fit(caption, SIZE_NOTE, False, MOMENT_ROOM)
        c.text(MOMENT_X, 290 + down, caption, SIZE_NOTE, MUTED)
    title_row(c, title, **marks)
    return c.still()
