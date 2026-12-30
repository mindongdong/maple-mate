"""아이템 자세히 PNG (순수 렌더, `asyncio.to_thread` 호출 전제). 친구 한 명과 나를 위아래 두 칸으로 견준다 (#291).

옵션이 좋은지 나쁜지는 색이나 글로 가르지 않는다. 값의 풀이도 적지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..character.item_summary import Detail, Note
from . import texts
from .canvas import (
    GRADE_COLORS,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
)
from .card_parts import title_row
from .item_compare_card import ICON, Wearer, draw_icon, draw_owner
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3 = PX["space-2"], PX["space-3"]
_TOP, _HEAD_Y = 56, 32  # 제목 줄의 높이와 글자 가운데
_MARKS_ROW = 34  # 표시 알약이 `잠재`·`에디셔널` 의 자리에 서면 둘은 한 줄 아래다
_CELL = 208
_NAME_X, _NAME_WIDTH = 32, 200
_COLUMNS, _COLUMN_WIDTH = (248, 510), 238  # 잠재, 에디셔널
_NOTE_X, _RIGHT = 296, WIDTH - _S3 - _S2  # 추옵과 작의 이름, 오른쪽 끝
_STEP = 30  # 글줄 사이


def render_item_detail(
    slot: str,
    people: Sequence[tuple[Wearer, Detail]],
    *,
    challengers: bool = False,
    note: str = "",
    stale: bool = False,
) -> bytes:
    """위에서부터 1~2명 → PNG. 두 명이면 높이 496 이라 디스코드가 글자를 더 줄이지 않는다."""
    lined = any(person.gear and not person.gear.ring_level for person, _ in people)
    # `챌린저스` 는 부위 이름이 `포켓 아이템` 일 때만 `잠재` 까지 간다.
    crowded = stale or (challengers and len(slot) > 5)
    lower = _MARKS_ROW if lined and crowded else 0
    top = _TOP + lower
    c = Canvas(WIDTH, top + len(people) * (_CELL + _S2) - _S2 + _S3)
    title_row(c, slot, challengers=challengers, note=note, stale=stale)
    if lined:
        for x, label in zip(_COLUMNS, ("잠재", "에디셔널"), strict=True):
            c.text(x, _HEAD_Y + lower, label, SIZE_TITLE, MUTED, anchor="lm")
    for i, (person, detail) in enumerate(people):
        y = top + i * (_CELL + _S2)
        c.box(_S3, y, WIDTH - _S3, y + _CELL, PX["radius-md"], IMG_BG)
        _draw_person(c, person, detail, y)
    return c.png()


def _draw_person(c: Canvas, person: Wearer, detail: Detail, y: float) -> None:
    """왼쪽에 누구의 무엇인지, 오른쪽에 옵션 여섯 줄과 추옵, 작."""
    draw_owner(c, person, _NAME_X, y + 28, _NAME_WIDTH)
    x, middle, gear = _COLUMNS[0], y + _CELL / 2, person.gear
    if gear is None:
        c.text(x, middle, person.empty, SIZE_TITLE, MUTED, anchor="lm")
        return
    draw_icon(c, gear, _NAME_X, y + 54)
    if gear.star:
        star = f"{gear.star}성"
        at = _NAME_X + ICON + 14, y + 54 + ICON / 2
        c.text(*at, star, SIZE_NAME, NAME, bold=True, anchor="lm")
    for i, line in enumerate(_two_lines(c, gear.name)):
        at = _NAME_X, y + 150 + i * _STEP
        c.text(*at, line, SIZE_TITLE, MUTED, anchor="lm")
    if gear.ring_level:
        ring = texts.CARD_SPECIAL_RING.format(level=gear.ring_level)
        c.text(x, middle, ring, SIZE_HERO, NAME, bold=True, anchor="lm")
        return
    _draw_options(c, x, y + 26, gear.potential, detail.potential)
    _draw_options(c, _COLUMNS[1], y + 26, gear.additional, detail.additional)
    notes = [
        (label, note)
        for label, note in (("추옵", detail.flame), ("작", detail.scroll))
        if note.name or note.parts
    ]
    if notes:
        c.box(x, y + 134, _RIGHT, y + 135, 0, LINE)
    for i, (label, note) in enumerate(notes):
        _draw_note(c, label, note, y + 156 + i * _STEP)


def _two_lines(c: Canvas, name: str) -> list[str]:
    """아이템의 전체 이름을 낱말 단위로 두 줄까지. 넘치면 말줄임표."""
    words, first = c.printable(name).split(), ""
    while words:
        longer = f"{first} {words[0]}".strip()
        if first and c.width(longer, SIZE_TITLE, False) > _NAME_WIDTH:
            break
        first = longer
        words.pop(0)
    lines = [first, " ".join(words)] if words else [first]
    return [c.fit(line, SIZE_TITLE, False, _NAME_WIDTH) for line in lines]


def _draw_options(
    c: Canvas, x: float, y: float, grade: str | None, lines: Sequence[str]
) -> None:
    if grade is None:
        c.text(x, y, texts.CARD_NONE, SIZE_TITLE, MUTED, anchor="lm")
        return
    color = GRADE_COLORS.get(grade, MUTED)
    c.text(x, y, grade, SIZE_TITLE, color, bold=True, anchor="lm")
    for i, line in enumerate(lines, 1):
        shown = _fit_option(c, line)
        c.text(x, y + i * _STEP, shown, SIZE_TITLE, TEXT, anchor="lm")


def _fit_option(c: Canvas, line: str) -> str:
    """넘치면 말줄임표. 숫자로 끝나는 줄은 앞말을 줄이고 숫자를 남긴다. 확률 문장은 앞부터 읽어야 해 끝을 줄인다."""
    line = c.printable(line)
    words, _, number = line.rpartition(" ")
    fits = c.width(line, SIZE_TITLE, False) <= _COLUMN_WIDTH
    if fits or "확률로" in line or not re.search(r"\d(%|초)?$", number):
        return c.fit(line, SIZE_TITLE, False, _COLUMN_WIDTH)
    room = _COLUMN_WIDTH - c.width(f" {number}", SIZE_TITLE, False)
    return f"{c.fit(words, SIZE_TITLE, False, room)} {number}"


def _draw_note(c: Canvas, label: str, note: Note, y: float) -> None:
    """이름과 재료. 재료가 넘치면 글자를 줄이고, 그래도 넘치면 말을 줄인다."""
    c.text(_COLUMNS[0], y, label, SIZE_BODY, MUTED, anchor="lm")
    x, parts = _NOTE_X, note.parts
    if note.name:
        c.text(x, y, note.name, SIZE_TITLE, NAME, bold=True, anchor="lm")
        x += c.width(note.name, SIZE_TITLE, True) + 12
    if not parts:
        return
    room = int(_RIGHT - x)
    size = SIZE_TITLE if c.width(parts, SIZE_TITLE, False) <= room else SIZE_BODY
    if c.width(parts, size, False) > room:
        parts = parts.replace("올스탯", "올").replace(" · ", " ")
    c.text(x, y, c.fit(parts, size, False, room), size, TEXT, anchor="lm")
