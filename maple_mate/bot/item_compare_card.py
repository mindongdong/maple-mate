"""아이템 줄 PNG (순수 렌더, `asyncio.to_thread` 호출 전제). 부위 하나를 사람마다 한 줄로 견준다 (#290).

순위 숫자, 주황, 좋고 나쁨은 그리지 않는다. 0성과 안 바른 작은 적지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from PIL import Image

from . import texts
from .canvas import (
    GRADE_COLORS,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .card_parts import same_size, title_row
from .tokens import PX, RGB

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S1, _S2, _S3 = PX["space-1"], PX["space-2"], PX["space-3"]
_TOP, _HEAD_Y = 60, 32  # 제목 줄의 높이와 글자 가운데
_STALE_ROW = 34  # 마지막 값 표시가 오른쪽 끝에 서면 `잠재`·`에디셔널` 은 한 줄 아래다
_ROW = 98
_BODY_X, _BODY_ZOOM, _BODY_HALF = 80, 1.5, 42  # 몸 중심, 배율, 남길 좌우(원본 px)
_NAME_X, _NAME_WIDTH = 148, 164
_NAME_STEP = 25  # 두 줄로 나눈 아이템 이름의 줄 사이
_ICON_X, ICON = 320, 72
_TEXT_X, _TEXT_WIDTH = 404, 352
_STAR_WIDTH, _GRADE_WIDTH = 64, 108  # 등급이 줄마다 같은 자리에서 시작한다
_LABELS = "잠재", "에디셔널"  # 등급 위에 적는 이름
_INK = {
    SIZE_BODY: 18.5,
    SIZE_TITLE: 22.5,
    SIZE_NAME: 29.5,
    SIZE_HERO: 29.5,
}  # 글자가 차지하는 높이


class _Word(NamedTuple):
    x: float
    text: str
    size: int
    color: RGB
    bold: bool = True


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


@dataclass(frozen=True)
class Wearer:
    name: str
    owner: str  # 서버 별명
    image: bytes | None  # 캐릭터 PNG(300×300)
    gear: Gear | None
    mine: bool = False
    empty: str = texts.CARD_NOT_WORN  # gear 가 없을 때 그 자리에 적는 말


def render_items(
    slot: str,
    people: Sequence[Wearer],
    *,
    challengers: bool = False,
    note: str = "",
    stale: bool = False,
) -> bytes:
    """위에서부터 1~5명 → PNG."""
    gears = [person.gear for person in people if person.gear]
    starred = any(gear.star for gear in gears)
    graded = any(gear.potential or gear.additional for gear in gears)
    grade_x = _TEXT_X + (_STAR_WIDTH if starred else 0)
    lower = _STALE_ROW if stale and graded else 0
    top = _TOP + lower
    c = Canvas(WIDTH, top + len(people) * (_ROW + _S2) - _S2 + _S3)
    title_row(c, slot, challengers=challengers, note=note, stale=stale)
    if graded:
        for i, label in enumerate(_LABELS):
            x, y = grade_x + i * _GRADE_WIDTH, _HEAD_Y + lower
            c.text(x, y, label, SIZE_TITLE, MUTED, anchor="lm")
    for i, person in enumerate(people):
        y, gear = top + i * (_ROW + _S2), person.gear
        c.box(_S3, y, WIDTH - _S3, y + _ROW, PX["radius-md"], IMG_BG)
        _draw_body(c, person.image, y)
        draw_icon(c, gear, _ICON_X, y + (_ROW - ICON) / 2)
        if gear is None:
            lines = [[_Word(_TEXT_X, person.empty, SIZE_TITLE, MUTED, False)]]
        else:
            head = starred or graded
            lines = _lines(c, gear, _TEXT_X, grade_x, _TEXT_WIDTH, head)
        item_name = gear.name if gear else ""
        if (
            not lines
        ):  # 이름 말고는 적을 것이 없는 장비(훈장, 뱃지)는 이름을 넓은 자리에
            shown = c.fit(item_name, SIZE_TITLE, False, _TEXT_WIDTH)
            lines, item_name = [[_Word(_TEXT_X, shown, SIZE_TITLE, TEXT, False)]], ""
        _draw_name(c, person, item_name, y + _ROW / 2)
        draw_lines(c, lines, y, _ROW)
    return c.png()


def _draw_body(c: Canvas, image: bytes | None, y: float) -> None:
    """줄 바닥까지 오는 몸. 그 아래의 발끝은 자른다."""
    picture = load_character(image)
    if picture is None:
        c.character(None, _BODY_X, y + _ROW, zoom=1.4, half=0, height=0)
        return
    body = fade_sides(picture, _BODY_HALF)
    height = int((_ROW - _S1) / _BODY_ZOOM)
    box = body.getbbox()
    bottom = box[1] + height if box else None
    c.character(
        body,
        _BODY_X,
        y + _ROW,
        zoom=_BODY_ZOOM,
        half=_BODY_HALF,
        height=height,
        bottom=bottom,
    )


def _draw_name(c: Canvas, person: Wearer, item_name: str, middle: float) -> None:
    """서버 별명과 그 아래 아이템 이름. 이름이 한 줄에 들어가지 않으면 두 줄이다."""
    lines = two_lines(c, item_name, _NAME_WIDTH) if item_name else []
    owner_y, first = ((0, 0), (-17, 18), (-26, 5))[len(lines)]
    draw_owner(c, person, _NAME_X, middle + owner_y, _NAME_WIDTH)
    for i, line in enumerate(lines):
        y = middle + first + i * _NAME_STEP
        c.text(_NAME_X, y, line, SIZE_TITLE, MUTED, anchor="lm")


def draw_owner(c: Canvas, person: Wearer, x: float, y: float, room: float) -> None:
    """서버 별명과 ` (나)`. 그릴 수 있는 별명이 없으면 캐릭터 이름을 쓴다. y 는 글자 가운데."""
    owner = c.printable(person.owner) or person.name
    me = " (나)" if person.mine else ""
    room = int(room - c.width(me, SIZE_BODY, False))
    size = same_size(c, [owner], room, (SIZE_NAME, SIZE_TITLE))
    owner = c.fit(owner, size, True, room)
    c.text(x, y, owner, size, NAME, bold=True, anchor="lm")
    if me:
        x += c.width(owner, size, True)
        c.text(x, y + 2, me, SIZE_BODY, MUTED, anchor="lm")


def two_lines(c: Canvas, name: str, room: int) -> list[str]:
    """아이템의 전체 이름을 낱말 단위로 두 줄까지. 앞의 세트 이름과 뒤의 종류가 모두 보인다. 넘치면 말줄임표."""
    words, first = c.printable(name).split(), ""
    while words:
        longer = f"{first} {words[0]}".strip()
        if first and c.width(longer, SIZE_TITLE, False) > room:
            break
        first = longer
        words.pop(0)
    lines = [first, " ".join(words)] if words else [first]
    return [c.fit(line, SIZE_TITLE, False, room) for line in lines]


def draw_icon(
    c: Canvas, gear: Gear | None, x: float, y: float, side: int = ICON
) -> None:
    """잠재 등급 색 테두리의 장비 그림. 끼지 않았으면 빈 칸이다."""
    edge = GRADE_COLORS.get(gear.potential, LINE) if gear else LINE
    fill = PANEL if gear else IMG_BG
    c.box(x, y, x + side, y + side, PX["radius-sm"], fill, outline=edge)
    icon = load_character(gear.icon) if gear else None
    if icon is None:
        return
    # 도트가 뭉개지지 않게 정수배로만 키운다.
    zoom = max(1, (side - _S1) * SCALE // max(icon.size))
    icon = icon.resize([v * zoom for v in icon.size], Image.Resampling.NEAREST)
    at = (
        round((x + side / 2) * SCALE - icon.width / 2),
        round((y + side / 2) * SCALE - icon.height / 2),
    )
    c.image.paste(icon, at, icon)


def summary_of(c: Canvas, gear: Gear, x: float, room: int) -> list[list[_Word]]:
    """줄 화면 밖의 장비 하나에 적는 글. 등급이 있으면 그 위에 두 잠재의 이름을 얹는다.

    이름 말고는 적을 것이 없는 장비(훈장, 뱃지)면 비어 있다.
    """
    grade_x = x + (_STAR_WIDTH if gear.star else 0)
    graded = bool(gear.potential or gear.additional) and not gear.ring_level
    lines = _lines(c, gear, x, grade_x, room, bool(gear.star or graded))
    if graded:
        labels = [
            _Word(grade_x + i * _GRADE_WIDTH, label, SIZE_BODY, MUTED, False)
            for i, label in enumerate(_LABELS)
        ]
        lines.insert(0, labels)
    return lines


def _lines(
    c: Canvas, gear: Gear, left: float, grade_x: float, room: int, head: bool
) -> list[list[_Word]]:
    """별과 등급 / 잠재 합 / 추옵과 작. 적을 것이 없는 줄은 뺀다. head = 카드에 별이나 등급이 있는지."""
    if gear.ring_level:
        text = texts.CARD_SPECIAL_RING.format(level=gear.ring_level)
        return [[_Word(left, text, SIZE_HERO, NAME)]]
    lines = []
    if head:
        words = []
        if gear.star:
            words.append(_Word(left, f"{gear.star}성", SIZE_TITLE, NAME))
        if gear.potential or gear.additional:
            for i, grade in enumerate((gear.potential, gear.additional)):
                color = GRADE_COLORS.get(grade, MUTED)
                x = grade_x + i * _GRADE_WIDTH
                words.append(_Word(x, grade or "-", SIZE_TITLE, color))
        else:
            none = texts.CARD_NO_POTENTIAL
            words.append(_Word(grade_x, none, SIZE_TITLE, MUTED, False))
        lines.append(words)
    if gear.total:
        whole = " ".join(gear.total)
        size = same_size(c, [whole], room, (SIZE_HERO, SIZE_NAME))
        total = _join(c, gear.total, " ", size, True, room)
        lines.append([_Word(left, total, size, NAME)])
    if gear.notes:
        notes = _join(c, gear.notes, " · ", SIZE_TITLE, False, room)
        lines.append([_Word(left, notes, SIZE_TITLE, TEXT, False)])
    return lines


def _join(
    c: Canvas, parts: Sequence[str], between: str, size: int, bold: bool, room: int
) -> str:
    """칸을 넘으면 뒤 묶음부터 통째로 뺀다."""
    parts = list(parts)
    while len(parts) > 1 and c.width(between.join(parts), size, bold) > room:
        parts.pop()
    return c.fit(between.join(parts), size, bold, room)


def draw_lines(
    c: Canvas, lines: Sequence[Sequence[_Word]], y: float, room: float
) -> None:
    """높이 room 의 가운데로 모은다."""
    heights = [_INK[words[0].size] for words in lines]
    gap = 7 if len(lines) >= 3 else 10
    y += (room - sum(heights) - gap * (len(lines) - 1)) / 2
    for words, height in zip(lines, heights, strict=True):
        for x, text, size, color, bold in words:
            at = y + height / 2
            c.text(x, at, text, size, color, bold=bold, anchor="lm")
        y += height + gap
