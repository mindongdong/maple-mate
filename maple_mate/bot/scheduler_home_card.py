"""스케줄러 홈 카드 — 할 일이 남은 캐릭터의 줄과 다 끝낸 캐릭터의 얼굴 한 장 (순수 렌더, ADR-0036).

세 스케줄러 카드가 함께 쓰는 글과 막대도 여기에 있다. 시안은 docs/mockups/visual-refresh/스케줄러.
"""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
from datetime import date

from PIL import Image

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    BADGE_ROW,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import same_palette
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3, _S4 = PX["space-2"], PX["space-3"], PX["space-4"]
_RIGHT = WIDTH - _S4
_BAR = 10
_TOP = 104  # 머리의 높이
_WIDE_MAX = 4  # 넘으면 한 줄에 둘
_WIDE_H, _WIDE_FACE = 88, 64
_HALF_H, _HALF_FACE = 76, 56
_DONE_FACE = 44
_NAMED_MAX = 3  # 다 끝낸 캐릭터의 이름을 함께 적는 수
BADGE_ROOM = BADGE_ROW - _S2  # 표시 알약이 있을 때 늘어나는 높이


def day_text(day: date) -> str:
    return f"{day.month}월 {day.day}일 {'월화수목금토일'[day.weekday()]}요일"


def left_text(today: int, later: int) -> str:
    """마감이 오늘인 수. 없으면 주간·월간까지 다 끝냈는지."""
    if today:
        return texts.SCHEDULER_LEFT.format(count=today)
    return texts.SCHEDULER_TODAY_DONE if later else texts.SCHEDULER_DONE


def progress(c: Canvas, x1: float, x2: float, y: float, row: HomeRow) -> None:
    """진행 막대. 끝낸 수 ÷ 전체."""
    c.box(x1, y, x2, y + _BAR, _BAR / 2, LINE)
    if row.done:
        width = max(_BAR, (x2 - x1) * row.done / (row.done + row.left))
        c.box(x1, y, x1 + width, y + _BAR, _BAR / 2, TEXT)


def png(image: Image.Image) -> bytes:
    """긴 카드(25명의 홈, 항목 40개의 상세)는 `Canvas.png` 로 0.5초를 넘는다."""
    out = io.BytesIO()
    same_palette([image])[0].save(out, "PNG", compress_level=6)
    return out.getvalue()


def render_scheduler_home(
    rows: Sequence[HomeRow],
    faces: Mapping[str, bytes | None],
    day: date,
    *,
    badge: str | None = None,
) -> bytes:
    """rows 는 그릴 순서대로 2~25개이고 하나라도 남은 것이 있다. 다 끝낸 캐릭터는 맨 아래에 얼굴로 모은다.

    faces = ocid → 캐릭터 PNG(300×300). badge = 맨 아래의 표시 알약.
    """
    images = {row.ocid: load_character(faces.get(row.ocid)) for row in rows}
    work = [row for row in rows if row.left]
    done = [row for row in rows if not row.left]
    wide = len(work) <= _WIDE_MAX
    lines, height = (len(work), _WIDE_H) if wide else (-(-len(work) // 2), _HALF_H)
    bottom = _TOP + lines * (height + _S2) - _S2
    more = _S3 + _DONE_FACE - 4 if done else 0
    c = Canvas(WIDTH, bottom + more + _S4 + (BADGE_ROOM if badge else 0))
    _head(c, sum(row.today for row in work), sum(row.later for row in work), day)
    # 막대의 길이는 카드 안에서 모두 같다
    note = max(c.width(_note(row), SIZE_BODY, False) for row in work)
    if wide:
        for i, row in enumerate(work):
            _wide_row(c, row, images[row.ocid], _TOP + i * (height + _S2), note)
    else:
        width = (_RIGHT - _S4 - _S2) / 2
        for i, row in enumerate(work):
            line, column = divmod(i, 2)
            x, y = _S4 + column * (width + _S2), _TOP + line * (height + _S2)
            _half_row(c, row, images[row.ocid], x, y, width, note)
    if done:
        named = [(c.printable(row.name), images[row.ocid]) for row in done]
        _done_faces(c, named, bottom + _S3 - 2)
    if badge:
        c.badge(badge)
    return png(c.image)


def _head(c: Canvas, today: int, later: int, day: date) -> None:
    c.text(_S4, 22, texts.SCHEDULER_TITLE, SIZE_TITLE, NAME, bold=True, anchor="la")
    c.text(_S4, 56, day_text(day), SIZE_BODY, MUTED, anchor="la")
    left, color = left_text(today, later), ACCENT if today else NAME
    c.text(_RIGHT, 18, left, SIZE_VALUE, color, bold=True, anchor="ra")
    if later:
        rest = texts.SCHEDULER_LATER.format(count=later)
        c.text(_RIGHT, 64, rest, SIZE_BODY, MUTED, anchor="ra")


def _note(row: HomeRow) -> str:
    return texts.SCHEDULER_LATER.format(count=row.later) if row.later else ""


def _name_line(
    c: Canvas, row: HomeRow, x: float, right: float, y: float, size: int
) -> None:
    """왼쪽에 이름, 오른쪽 끝에 남은 수."""
    left, color = left_text(row.today, row.later), NAME if row.today else MUTED
    c.text(right, y, left, size, color, bold=True, anchor="ra")
    room = right - x - c.width(left, size, True) - 12
    c.text(x, y, c.fit(row.name, size, True, room), size, NAME, bold=True, anchor="la")


def _wide_row(c: Canvas, row: HomeRow, image, y: float, note: float) -> None:
    """한 줄에 하나."""
    c.box(_S4, y, _RIGHT, y + _WIDE_H, PX["radius-md"], TILE)
    c.face(image, _S4 + _S3, y + 12, _WIDE_FACE)
    x, right = _S4 + _S3 * 2 + _WIDE_FACE, _RIGHT - _S3
    _name_line(c, row, x, right, y + 12, SIZE_NAME)
    c.text(right, y + 53, _note(row), SIZE_BODY, MUTED, anchor="ra")
    progress(c, x, right - (note + _S3 if note else 0), y + 59, row)


def _half_row(
    c: Canvas, row: HomeRow, image, x: float, y: float, width: float, note: float
) -> None:
    """한 줄에 둘."""
    c.box(x, y, x + width, y + _HALF_H, PX["radius-md"], TILE)
    c.face(image, x + _S2, y + (_HALF_H - _HALF_FACE) / 2, _HALF_FACE)
    left, right = x + _S2 * 2 + _HALF_FACE, x + width - 12
    _name_line(c, row, left, right, y + 10, SIZE_TITLE)
    c.text(right, y + 45, _note(row), SIZE_BODY, MUTED, anchor="ra")
    progress(c, left, right - (note + 12 if note else 0), y + 51, row)


def _done_faces(c: Canvas, done: Sequence[tuple[str, Image.Image | None]], y) -> None:
    """다 끝낸 캐릭터의 수와 얼굴 한 줄. done = (이름, 그림). 셋까지는 이름도, 자리를 넘으면 `+3`."""
    middle = y + _DONE_FACE / 2
    label = texts.SCHEDULER_DONE_CHARACTERS.format(count=len(done))
    c.text(_S4, middle, label, SIZE_BODY, MUTED, anchor="lm")
    x = _S4 + c.width(label, SIZE_BODY, False) + _S3
    if len(done) <= _NAMED_MAX:
        room = (_RIGHT - x + _S3) / len(done) - _S3 - _DONE_FACE - 10
        for name, image in done:
            c.face(image, x, y, _DONE_FACE)
            x += _DONE_FACE + 10
            name = c.fit(name, SIZE_BODY, False, room)
            c.text(x, middle, name, SIZE_BODY, TEXT, anchor="lm")
            x += c.width(name, SIZE_BODY, False) + _S3
        return
    fit = int((_RIGHT - x + _S2) // (_DONE_FACE + _S2))
    shown = done if len(done) <= fit else done[: fit - 1]
    for _, image in shown:
        c.face(image, x, y, _DONE_FACE)
        x += _DONE_FACE + _S2
    if rest := len(done) - len(shown):
        c.text(x + 2, middle, f"+{rest}", SIZE_BODY, MUTED, anchor="lm")
