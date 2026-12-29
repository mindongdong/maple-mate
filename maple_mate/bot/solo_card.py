"""한 명 카드 PNG — 참여 1명, 참여 전의 내 카드, 나만 값이 있을 때 (순수 렌더).

순위가 없는 카드라 주황으로 칠하지 않는다.
"""

from __future__ import annotations

from .canvas import (
    BADGE_ROW,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_SMALL,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_FLOOR = 304
_PAD = PX["space-4"]
_CAPTION_ROW = 40
_TEXT_X = 408


def render_solo(
    name: str,
    detail: str,
    label: str,
    value: str,
    *,
    caption: str = "",
    image: bytes | None = None,
    badge: str | None = None,
) -> bytes:
    """예: `단풍이`, `Lv.285 (34%)`, `전투력`, `2억 8700만`. caption 은 바닥 줄 한 줄."""
    height = _FLOOR + _PAD
    height += (_CAPTION_ROW if caption else 0) + (BADGE_ROW if badge else 0)
    c = Canvas(WIDTH, height)
    c.character(load_character(image), 212, _FLOOR, zoom=3.5, half=42, height=80)
    c.box(64, _FLOOR, 360, _FLOOR + 3, 1, LINE)
    name = c.fit(name, SIZE_HERO, True, WIDTH - _TEXT_X - _PAD)
    c.text(_TEXT_X, 84, name, SIZE_HERO, NAME, bold=True, anchor="la")
    detail = c.fit(detail, SIZE_BODY, False, WIDTH - _TEXT_X - _PAD)
    c.text(_TEXT_X, 129, detail, SIZE_BODY, TEXT, anchor="la")
    c.text(_TEXT_X, 186, label, SIZE_SMALL, MUTED, anchor="la")
    c.text(_TEXT_X, 212, value, SIZE_HERO, NAME, bold=True, anchor="la")
    if caption:
        c.text(WIDTH / 2, _FLOOR + _PAD, caption, SIZE_SMALL, TEXT)
    if badge:
        c.badge(badge)
    return c.png()
