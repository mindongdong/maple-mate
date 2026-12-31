"""아이템 자세히 (순수 렌더, `asyncio.to_thread` 호출 전제). 친구 한 명과 나를 위아래로 견준다 (#291).

옵션이 좋은지 나쁜지는 색이나 글로 가르지 않는다. 값의 풀이도 적지 않는다.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..character.item_summary import Detail, Note
from . import texts
from .canvas import (
    GRADE_COLORS,
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
)
from .card_parts import grade, title_row
from .item_compare_card import Wearer, draw_icon, owner_of

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_TOP, _CELL = 68, 226
_ICON_X, _NAME_X = 66, 116
_NAME_WIDTH = 146
_COLUMNS, _COLUMN_WIDTH = (270, 520), 228  # 잠재, 에디셔널
_ITEM_WIDTH = _COLUMNS[0] - PAD - 14
_NOTE_X, _RIGHT = 318, WIDTH - PAD  # 추옵과 작의 이름, 오른쪽 끝
_STEP = 28  # 글줄 사이

# `캐릭터 기준 9레벨 당 STR +1 (최대 300레벨)` → `9레벨당 STR +1`
_PER_LEVEL = re.compile(r"^캐릭터 기준 (\d+)레벨 당 (.+?)(?: ?\(.*\))?$")


def render_item_detail(
    slot: str,
    people: Sequence[tuple[Wearer, Detail]],
    *,
    challengers: bool = False,
    note: str = "",
    stale: bool = False,
) -> bytes:
    """위에서부터 1~2명."""
    c = Canvas(WIDTH, _TOP + len(people) * _CELL + 8, ((120, 40, 420, 0.1),))
    title_row(c, slot, challengers=challengers, note=note, stale=stale)
    for i, (person, detail) in enumerate(people):
        y = _TOP + i * _CELL
        if i:
            c.hair(PAD, WIDTH - PAD, y, 0.7)
        _draw_person(c, person, detail, y)
    return c.still()


def _draw_person(c: Canvas, person: Wearer, detail: Detail, y: float) -> None:
    """왼쪽에 누구의 무엇인지, 오른쪽에 옵션 여섯 줄과 추옵, 작."""
    x, gear = _COLUMNS[0], person.gear
    starred = gear is not None and gear.star
    owner = owner_of(c, person, _NAME_WIDTH)
    at = _NAME_X, y + (50 if starred else 66)
    c.text(*at, owner, SIZE_NAME, NAME, bold=True)
    draw_icon(c, gear, _ICON_X, y + 58)
    if gear is None:
        c.text(x, y + 66, person.empty, SIZE_TITLE, MUTED)
        return
    if starred:
        star = f"★ {gear.star}"
        c.text(_NAME_X, y + 80, star, SIZE_BODY, GRADE_COLORS["유니크"], bold=True)
    for i, line in enumerate(_two_lines(c, gear.name)):
        c.text(PAD, y + 130 + i * 26, line, SIZE_NOTE, MUTED)
    if gear.ring_level:
        ring = texts.CARD_SPECIAL_RING.format(level=gear.ring_level)
        c.text(x, y + 66, ring, SIZE_NAME, NAME, bold=True)
        return
    _draw_options(c, x, y + 36, "잠재", gear.potential, detail.potential)
    _draw_options(
        c, _COLUMNS[1], y + 36, "에디셔널", gear.additional, detail.additional
    )
    notes = [
        (label, note)
        for label, note in (("추옵", detail.flame), ("작", detail.scroll))
        if note.name or note.parts
    ]
    for i, (label, note) in enumerate(notes):
        _draw_note(c, label, note, y + 162 + i * 30)


def _two_lines(c: Canvas, name: str) -> list[str]:
    """아이템의 전체 이름을 낱말 단위로 두 줄까지. 넘치면 말줄임표."""
    words, first = c.printable(name).split(), ""
    while words:
        longer = f"{first} {words[0]}".strip()
        if first and c.width(longer, SIZE_NOTE, False) > _ITEM_WIDTH:
            break
        first = longer
        words.pop(0)
    lines = [first, " ".join(words)] if words else [first]
    return [c.fit(line, SIZE_NOTE, False, _ITEM_WIDTH) for line in lines]


def _draw_options(
    c: Canvas, x: float, y: float, label: str, got: str | None, lines: Sequence[str]
) -> None:
    """`잠재 • 레전드리` 와 옵션 세 줄."""
    c.text(x, y, label, SIZE_NOTE, MUTED)
    end = x + c.width(label, SIZE_NOTE, False) + 12
    if got is None:
        c.text(end, y, texts.CARD_NONE, SIZE_NOTE, TEXT)
        return
    grade(c, end, y, got)
    for i, line in enumerate(lines, 1):
        c.text(x, y + 4 + i * _STEP, _fit_option(c, line), SIZE_BODY, NAME)


def _fit_option(c: Canvas, line: str) -> str:
    """넘치면 말줄임표. 숫자로 끝나는 줄은 앞말을 줄이고 숫자를 남긴다. 확률 문장은 앞부터 읽어야 해 끝을 줄인다."""
    line = _PER_LEVEL.sub(r"\1레벨당 \2", c.printable(line))
    words, _, number = line.rpartition(" ")
    fits = c.width(line, SIZE_BODY, False) <= _COLUMN_WIDTH
    if fits or "확률로" in line or not re.search(r"\d(%|초)?$", number):
        return c.fit(line, SIZE_BODY, False, _COLUMN_WIDTH)
    room = _COLUMN_WIDTH - c.width(f" {number}", SIZE_BODY, False)
    return f"{c.fit(words, SIZE_BODY, False, room)} {number}"


def _draw_note(c: Canvas, label: str, note: Note, y: float) -> None:
    """이름과 재료. 재료가 넘치면 글자를 줄이고, 그래도 넘치면 말을 줄인다."""
    c.text(_COLUMNS[0], y, label, SIZE_NOTE, MUTED)
    x, parts = _NOTE_X, note.parts
    if note.name:
        c.text(x, y, note.name, SIZE_BODY, NAME, bold=True)
        x += c.width(note.name, SIZE_BODY, True) + 12
    if not parts:
        return
    room = _RIGHT - x
    size = SIZE_BODY if c.width(parts, SIZE_BODY, False) <= room else SIZE_NOTE
    if c.width(parts, size, False) > room:
        parts = parts.replace("올스탯", "올").replace(" · ", " ")
    c.text(x, y, c.fit(parts, size, False, room), size, TEXT)
