"""한 명 카드 PNG — 참여 1명, 참여 전의 내 카드, 나만 값이 있을 때 (순수 렌더).

순위가 없는 카드라 주황으로 칠하지 않는다.
"""

from __future__ import annotations

from .canvas import (
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import exp_bar, exp_text, same_size, title_row
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_FLOOR = 316
_PAD = PX["space-4"]
_CAPTION_ROW = 40
_TEXT_X = 400
_BAR = 300  # 경험치 막대의 폭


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

    sub 는 값 아래의 한 줄(`강화 12번`), exp 는 값 옆의 % 와 그 밑의 경험치 막대(0~1),
    caption 은 바닥 줄 한 줄, marks 는 `title_row` 에 넘기는 표시다.
    """
    c = Canvas(WIDTH, _FLOOR + _PAD + (_CAPTION_ROW if caption else 0))
    c.character(load_character(image), 206, _FLOOR, zoom=3.5, half=44, height=76)
    c.box(58, _FLOOR, 354, _FLOOR + 3, 1, LINE)
    room = WIDTH - _TEXT_X - _PAD
    name = c.printable(name)
    owner = c.printable(owner) or name
    shown = c.fit(owner, SIZE_NAME, True, room)
    up = 12 if exp is not None else 0  # 막대가 들어갈 자리
    c.text(_TEXT_X, 148 - up, shown, SIZE_NAME, NAME, bold=True, anchor="ls")
    detail = " · ".join(filter(None, (detail, name if name != owner else "")))
    detail = c.fit(detail, SIZE_BODY, False, room)
    c.text(_TEXT_X, 176 - up, detail, SIZE_BODY, MUTED, anchor="ls")
    size = same_size(c, [value], room, (SIZE_MOMENT, SIZE_VALUE))
    c.text(_TEXT_X, 248 - up, value, size, NAME, bold=True, anchor="ls")
    if exp is not None:
        x = _TEXT_X + c.width(value, size, True) + 12
        c.text(x, 248 - up, exp_text(exp), SIZE_TITLE, TEXT, anchor="ls")
        exp_bar(c, _TEXT_X, _TEXT_X + _BAR, 260, exp)
    if sub:
        c.text(_TEXT_X, 284, sub, SIZE_BODY, MUTED, anchor="ls")
    if caption:
        c.text(WIDTH / 2, _FLOOR + _PAD, caption, SIZE_BODY, TEXT)
    title_row(c, title, **marks)
    return c.png()
