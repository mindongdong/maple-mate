"""아이템 표 PNG (순수 렌더, `asyncio.to_thread` 호출 전제). 위에 사람, 아래에 부위마다 한 줄."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from .canvas import (
    BADGE_ROW,
    DARK,
    GRADE_COLORS,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S1, _S2 = PX["space-1"], PX["space-2"]
_S3, _S4 = PX["space-3"], PX["space-4"]
_FACE, _ICON = 52, 64
_ROW = 96
_LEFT = _S4 + 112  # 부위 이름 칸의 오른쪽 끝
_TEXT_WIDTH = 70  # `레전드리` 의 폭
_STAR_Y, _GRADE_GAP = 12, 24
_GRADE_Y, _GRADE_Y_NO_STAR = 40, 27  # 줄 안에서 잠재 등급의 자리


@dataclass(frozen=True)
class Gear:
    """장비 한 개. star 0 은 적지 않는다."""

    icon: bytes | None
    star: int = 0
    potential: str | None = None  # 등급
    additional: str | None = None


@dataclass(frozen=True)
class Wearer:
    name: str
    image: bytes | None  # 캐릭터 PNG(300×300)
    gears: Sequence[Gear | None]  # 부위 차례. 끼지 않았으면 None
    mine: bool = False


def render_items(
    slots: Sequence[str], people: Sequence[Wearer], *, badge: str | None = None
) -> bytes:
    """왼쪽부터 1~4명 → PNG."""
    top = _S3 + _FACE + _S2 + SIZE_BODY + _S3
    bottom = top + len(slots) * (_ROW + _S2) - _S2
    c = Canvas(WIDTH, bottom + (_S3 + BADGE_ROW if badge else _S4))
    column = (WIDTH - _S4 - _S2 - _LEFT) / len(people)
    centers = [_LEFT + column * (n + 0.5) for n in range(len(people))]
    for cx, person in zip(centers, people, strict=True):
        _draw_person(c, person, cx, int(column - _S2))
    for i, slot in enumerate(slots):
        y, gears = top + i * (_ROW + _S2), [person.gears[i] for person in people]
        c.box(_S4, y, WIDTH - _S4, y + _ROW, PX["radius-md"], IMG_BG)
        # 별이 하나도 없는 줄은 등급 두 줄만 가운데에 둔다. 첫 줄은 등급의 이름이 있어 세 줄이다.
        starred = i == 0 or any(gear and gear.star for gear in gears)
        grade_y = y + (_GRADE_Y if starred else _GRADE_Y_NO_STAR)
        x = _S4 + _S3
        if i == 0:
            c.text(x, y + 14, slot, SIZE_SMALL, NAME, bold=True, anchor="la")
            c.text(x, grade_y + 1, "잠재", SIZE_NOTE, MUTED, anchor="la")
            additional_y = grade_y + _GRADE_GAP + 1
            c.text(x, additional_y, "에디셔널", SIZE_NOTE, MUTED, anchor="la")
        else:
            c.text(x, y + _ROW / 2, slot, SIZE_SMALL, NAME, bold=True, anchor="lm")
        for cx, gear in zip(centers, gears, strict=True):
            _draw_gear(c, gear, cx, y, grade_y)
    if badge:
        c.badge(badge)
    return c.png()


def _draw_person(c: Canvas, person: Wearer, cx: float, limit: int) -> None:
    c.face(load_character(person.image), cx - _FACE / 2, _S3, _FACE)
    if person.mine:
        x = cx + _FACE / 2 + _S1 + c.pill_width("나", SIZE_NOTE) / 2
        c.pill(x, _S3, "나", SIZE_NOTE, DARK, NEUTRAL)
    name = c.fit(person.name, SIZE_BODY, True, limit)
    c.text(cx, _S3 + _FACE + _S2, name, SIZE_BODY, NAME, bold=True)


def _draw_gear(
    c: Canvas, gear: Gear | None, cx: float, y: float, grade_y: float
) -> None:
    """왼쪽에 잠재 등급 색 테두리의 그림, 오른쪽에 별과 등급 두 줄."""
    if gear is None:
        c.text(cx, y + _ROW / 2, "-", SIZE_BODY, MUTED, bold=True, anchor="mm")
        return
    x, top = cx - (_ICON + _S2 + _TEXT_WIDTH) / 2, y + (_ROW - _ICON) / 2
    edge = GRADE_COLORS.get(gear.potential, LINE)
    c.box(x, top, x + _ICON, top + _ICON, PX["radius-sm"], PANEL, outline=edge)
    icon = load_character(gear.icon)
    if icon is not None:
        # 도트가 뭉개지지 않게 정수배로만 키운다.
        zoom = max(1, (_ICON - _S1) * SCALE // max(icon.size))
        icon = icon.resize([v * zoom for v in icon.size], Image.Resampling.NEAREST)
        at = (
            round((x + _ICON / 2) * SCALE - icon.width / 2),
            round((top + _ICON / 2) * SCALE - icon.height / 2),
        )
        c.image.paste(icon, at, icon)
    x += _ICON + _S2
    if gear.star:
        star = f"{gear.star}성"
        c.text(x, y + _STAR_Y, star, SIZE_BODY, NAME, bold=True, anchor="la")
    for i, grade in enumerate((gear.potential, gear.additional)):
        color = GRADE_COLORS.get(grade, MUTED)
        at_y = grade_y + i * _GRADE_GAP
        c.text(x, at_y, grade or "-", SIZE_SMALL, color, bold=True, anchor="la")
