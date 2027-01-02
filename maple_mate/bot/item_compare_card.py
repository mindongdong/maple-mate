"""아이템 줄 (순수 렌더, `asyncio.to_thread` 호출 전제). 부위 하나를 사람마다 한 줄로 견준다 (#290).

순위 숫자, 주황, 좋고 나쁨은 그리지 않는다. 0성과 안 바른 작은 적지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from . import texts
from .canvas import (
    GRADE_COLORS,
    MUTED,
    NAME,
    NEUTRAL,
    PAD,
    SCALE,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    TRACK,
    WIDTH,
    Canvas,
    load_character,
    mix,
)
from .card_parts import both_names, grade, title_row

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_TOP, _ROW = 74, 112
_FACE_X = 64
_NAME_X, _NAME_WIDTH = 112, 168
_ICON_X, ICON = 326, 34  # 그림의 가운데 x, 절반 크기
_TEXT_X = 392
_TEXT_WIDTH = WIDTH - PAD - _TEXT_X
_MORE = "+…"  # 고정값이 더 있다는 가장 짧은 표시


@dataclass(frozen=True)
class Gear:
    """장비 한 개. star 0 은 적지 않는다."""

    name: str
    icon: bytes | None
    star: int = 0
    potential: str | None = None  # 등급
    additional: str | None = None
    total: Sequence[str] = ()  # 잠재 합의 묶음. 앞에 있을수록 중요하다
    notes: Sequence[str] = ()  # 추옵, 작
    ring_level: int = 0  # 특수 반지의 레벨. 있으면 이것만 적는다
    flat: Sequence[str] = ()  # 잠재의 고정값. 잠재 합의 뒤에 작게 적는다


@dataclass(frozen=True)
class Wearer:
    name: str
    owner: str  # 서버 별명
    image: bytes | None  # 캐릭터 PNG(300×300)
    gear: Gear | None
    empty: str = texts.CARD_NOT_WORN  # gear 가 없을 때 그 자리에 적는 말


def render_items(
    slot: str,
    people: Sequence[Wearer],
    *,
    challengers: bool = False,
    note: str = "",
    stale: bool = False,
) -> bytes:
    """위에서부터 1~5명."""
    c = Canvas(WIDTH, _TOP + len(people) * _ROW + 16, ((120, 40, 420, 0.1),))
    title_row(c, slot, challengers=challengers, note=note, stale=stale)
    for i, person in enumerate(people):
        y, gear = _TOP + i * _ROW, person.gear
        if i:
            c.hair(PAD, WIDTH - PAD, y)
        middle = y + _ROW / 2
        c.face(load_character(person.image), _FACE_X, middle, 32)
        draw_icon(c, gear, _ICON_X, middle)
        item_name = gear.name if gear else ""
        if gear is None:
            c.text(_TEXT_X, middle + 8, person.empty, SIZE_TITLE, MUTED)
        elif not has_words(gear):  # 이름 말고는 적을 것이 없는 장비(훈장, 뱃지)
            shown = c.fit(item_name, SIZE_TITLE, False, _TEXT_WIDTH)
            c.text(_TEXT_X, middle + 8, shown, SIZE_TITLE, TEXT)
            item_name = ""
        else:
            draw_words(c, gear, _TEXT_X, middle, _TEXT_WIDTH)
        _draw_name(c, person, item_name, middle)
    return c.still()


def _draw_name(c: Canvas, person: Wearer, item_name: str, middle: float) -> None:
    """서버 별명과 그 아래 아이템 이름. 넘치면 글자를 줄이지 않고 말줄임표로 끊는다."""
    owner = owner_of(c, person, _NAME_WIDTH)
    at = _NAME_X, middle + (-4 if item_name else 9)
    c.text(*at, owner, SIZE_NAME, NAME, bold=True)
    if item_name:
        shown = c.fit(item_name, SIZE_NOTE, False, _NAME_WIDTH)
        c.text(_NAME_X, middle + 24, shown, SIZE_NOTE, MUTED)


def owner_of(c: Canvas, person: Wearer, room: float) -> str:
    """서버 별명. 그릴 수 있는 별명이 없으면 캐릭터 이름을 쓴다."""
    return c.fit(both_names(c, person.owner, person.name)[0], SIZE_NAME, True, room)


def draw_icon(c: Canvas, gear: Gear | None, x: float, y: float, half=ICON) -> None:
    """장비 그림. 잠재 등급의 색이 뒤에서 번지고 밑에 가는 선으로 선다. 끼지 않았으면 빈 칸이다."""
    color = GRADE_COLORS.get(gear.potential, NEUTRAL[2]) if gear else None
    if color:
        c.glow(x, y, half * 1.4, color, 0.3)
    c.box(x - half, y - half, x + half, y + half, 12, (TILE, TRACK) if gear else TRACK)
    if color:
        dim = mix(color, TRACK, 0.6)
        side, bottom = half * 0.65, y + half
        edge = dim, mix(color, NAME, 0.3), dim
        c.box(x - side, bottom - 3, x + side, bottom, 1.5, edge, angle=0)
    icon = load_character(gear.icon) if gear else None
    if icon is None:
        return
    # 도트가 뭉개지지 않게 정수배로만 키운다.
    zoom = max(1, round(half * 1.75) * SCALE // max(icon.size))
    icon = icon.resize([v * zoom for v in icon.size], Image.Resampling.NEAREST)
    at = round(x * SCALE - icon.width / 2), round(y * SCALE - icon.height / 2)
    c.image.paste(icon, at, icon)


def has_words(gear: Gear) -> bool:
    """이름 말고도 적을 것이 있는지."""
    return bool(
        gear.ring_level
        or gear.star
        or gear.potential
        or gear.additional
        or gear.total
        or gear.flat
        or gear.notes
    )


def draw_words(c: Canvas, gear: Gear, x: float, middle: float, room: float) -> None:
    """별과 등급 / 잠재 합 / 추옵과 작. 적을 것이 없는 줄은 빼고 가운데로 모은다."""
    if gear.ring_level:
        text = texts.CARD_SPECIAL_RING.format(level=gear.ring_level)
        c.text(x, middle + 8, text, SIZE_NAME, NAME, bold=True)
        return
    head = bool(gear.star or gear.potential or gear.additional)
    total = gear.total or gear.flat
    lines = [bool(part) for part in (head, total, gear.notes)]
    above = {"head": 22, "total": 34, "notes": 28}  # 앞줄의 밑선에서 이 줄의 밑선까지
    tall = sum(high for high, shown in zip(above.values(), lines, strict=True) if shown)
    y = middle - tall / 2 - 3
    if head:
        y += above["head"]
        draw_grades(c, gear, x, y)
    if total:
        y += above["total"]
        parts = list(gear.total)
        # 고정값은 다 못 적어도 있다는 표시를 남긴다
        mark = c.width(_MORE, SIZE_NOTE, False) + 14 if gear.flat else 0
        while len(parts) > 1 and _total_width(c, parts) + mark > room:
            parts.pop()  # 칸을 넘으면 뒤 묶음부터 통째로 뺀다
        at = x
        for part in parts:
            c.number(at, y, part, SIZE_VALUE, NAME, unit=TEXT)
            at += c.number_width(part, SIZE_VALUE) + 14
        if gear.flat:
            c.text(at, y, _flat(c, gear.flat, x + room - at), SIZE_NOTE, TEXT)
    if gear.notes:
        y += above["notes"]
        notes = list(gear.notes)
        while len(notes) > 1 and c.width(" · ".join(notes), SIZE_NOTE, False) > room:
            notes.pop()
        line = c.fit(" · ".join(notes), SIZE_NOTE, False, room)
        c.text(x, y, line, SIZE_NOTE, MUTED)


def _total_width(c: Canvas, parts: Sequence[str]) -> float:
    return sum(c.number_width(part, SIZE_VALUE) + 14 for part in parts) - 14


def _flat(c: Canvas, values: Sequence[str], room: float) -> str:
    """`+공 12 · 9레벨당 STR 1`. 넘치면 뒤의 값부터 통째로 빼고, 하나도 못 적으면 있다고만 적는다."""
    shown = [f"+{' · '.join(values)}"]
    for count in range(len(values) - 1, 0, -1):
        shown.append(f"+{' · '.join(values[:count])} …")
    shown.append(f"+{texts.CARD_FLAT}")
    fits = (text for text in shown if c.width(text, SIZE_NOTE, False) <= room)
    return next(fits, _MORE)


def draw_grades(c: Canvas, gear: Gear, x: float, y: float) -> None:
    """`★ 22 • 레전드리 에디셔널 • 유니크`. 하나만 없으면 `-`, 둘 다 없으면 `잠재 없음`."""
    if gear.star:
        star = f"★ {gear.star}"
        c.text(x, y, star, SIZE_NOTE, GRADE_COLORS["유니크"], bold=True)
        x += c.width(star, SIZE_NOTE, True) + 14
    if not (gear.potential or gear.additional):
        c.text(x, y, texts.CARD_NO_POTENTIAL, SIZE_NOTE, MUTED)
        return
    for name, label in ((gear.potential, ""), (gear.additional, "에디셔널")):
        if label:  # 등급이 나란해 둘째가 무엇인지 적는다(#354)
            c.text(x, y, label, SIZE_NOTE, MUTED)
            x += c.width(label, SIZE_NOTE, False) + 8
        if name:
            x = grade(c, x, y, name) + 14
        else:
            c.text(x, y, "-", SIZE_NOTE, MUTED)
            x += c.width("-", SIZE_NOTE, False) + 14
