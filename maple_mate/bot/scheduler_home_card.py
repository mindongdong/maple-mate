"""스케줄러 홈 카드 — 전 캐릭터의 남은 것 한 장 (순수 렌더, ADR-0036). 시안은 docs/mockups/dm-scheduler/home.png."""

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
    NEUTRAL,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import COLOR, PX, RGB

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3, _S4 = PX["space-2"], PX["space-3"], PX["space-4"]
_BAR = 10
_TOP = 100  # 머리의 높이
_WIDE_MAX = 4  # 넘으면 한 줄에 둘
_WIDE_H, _WIDE_FACE = 96, 64
_HALF_H, _HALF_FACE = 88, 52


def left_text(today: int, later: int) -> str:
    """마감이 오늘인 수. 없으면 주간·월간까지 다 끝냈는지."""
    if today:
        return texts.SCHEDULER_LEFT.format(count=today)
    return texts.SCHEDULER_TODAY_DONE if later else texts.SCHEDULER_DONE


def progress(c: Canvas, x1: float, x2: float, y: float, row: HomeRow) -> None:
    """진행 막대. 끝낸 수 ÷ 전체. 다 끝낸 막대는 한 단계 어둡게 물러난다."""
    c.box(x1, y, x2, y + _BAR, _BAR / 2, LINE)
    if row.done:
        width = max(_BAR, (x2 - x1) * row.done / (row.done + row.left))
        fill = TEXT if row.left else NEUTRAL
        c.box(x1, y, x1 + width, y + _BAR, _BAR / 2, fill)


def name_line(
    c: Canvas, row: HomeRow, x: float, right: float, y: float, size: int, color: RGB
) -> None:
    """왼쪽에 이름, 오른쪽 끝에 color 로 남은 수."""
    left = left_text(row.today, row.later)
    c.text(right, y, left, size, color, bold=True, anchor="ra")
    room = right - x - c.width(left, size, True) - _S3
    c.text(x, y, c.fit(row.name, size, True, room), size, NAME, bold=True, anchor="la")


def render_scheduler_home(
    rows: Sequence[HomeRow],
    faces: Mapping[str, bytes | None],
    day: date,
    *,
    badge: str | None = None,
) -> bytes:
    """rows 는 그릴 순서대로 1~25개. faces = ocid → 캐릭터 PNG(300×300). badge = 맨 아래의 표시 알약."""
    wide = len(rows) <= _WIDE_MAX
    lines, height = (len(rows), _WIDE_H) if wide else (-(-len(rows) // 2), _HALF_H)
    below = BADGE_ROW - _S2 if badge else 0
    c = Canvas(WIDTH, _TOP + lines * (height + _S2) - _S2 + _S4 + below)
    _head(c, sum(row.today for row in rows), sum(row.later for row in rows), day)
    images = [load_character(faces.get(row.ocid)) for row in rows]
    if wide:
        note_width = max(c.width(_note(row), SIZE_TITLE, False) for row in rows)
        for i, (row, image) in enumerate(zip(rows, images, strict=True)):
            _wide_row(c, row, image, _TOP + i * (height + _S2), note_width)
    else:
        width = (WIDTH - _S4 * 2 - _S2) / 2
        for i, (row, image) in enumerate(zip(rows, images, strict=True)):
            line, column = divmod(i, 2)
            x, y = _S4 + column * (width + _S2), _TOP + line * (height + _S2)
            _half_row(c, row, image, x, y, width)
    if badge:
        c.badge(badge)
    return png(c.image)


def png(image: Image.Image) -> bytes:
    """긴 카드(25명의 홈, 항목 40개의 상세)는 `Canvas.png` 로 0.5초를 넘는다.

    색은 반으로 줄인 그림에서 고르고, 토큰의 색은 달라지지 않게 먼저 넣는다.
    """
    half = image.resize((image.width // 2, image.height // 2), Image.Resampling.NEAREST)
    palette = Image.new("P", (1, 1))
    # 단상 색은 스케줄러에 없다. 넣으면 비슷한 회색 몇 점이 그 색으로 밀린다.
    tokens = [band for k, color in COLOR.items() if k != "stand" for band in color]
    palette.putpalette(tokens + half.quantize(200).getpalette())
    out = io.BytesIO()
    image.quantize(palette=palette, dither=Image.Dither.NONE).save(
        out, "PNG", compress_level=6
    )
    return out.getvalue()


def _head(c: Canvas, today: int, later: int, day: date) -> None:
    c.text(_S4, 24, texts.SCHEDULER_TITLE, SIZE_TITLE, NAME, bold=True, anchor="la")
    weekday = "월화수목금토일"[day.weekday()]
    written = f"{day.month}월 {day.day}일 {weekday}요일"
    c.text(_S4, 58, written, SIZE_SMALL, MUTED, anchor="la")
    right, y = WIDTH - _S4, 20 if later else 34
    color = ACCENT if today else NAME
    c.text(right, y, left_text(today, later), SIZE_HERO, color, bold=True, anchor="ra")
    if later:
        rest = texts.SCHEDULER_LATER.format(count=later)
        c.text(right, 62, rest, SIZE_BODY, MUTED, anchor="ra")


def _note(row: HomeRow) -> str:
    if row.later:
        return texts.SCHEDULER_LATER.format(count=row.later)
    return "" if row.today else texts.SCHEDULER_COMPLETED.format(count=row.done)


def _color(row: HomeRow) -> RGB:
    return NAME if row.today else MUTED


def _wide_row(c: Canvas, row: HomeRow, image, y: float, note_width: float) -> None:
    """한 줄에 하나. 막대 길이는 카드 안에서 모두 같다."""
    c.box(_S4, y, WIDTH - _S4, y + _WIDE_H, PX["radius-md"], TILE)
    c.face(image, _S4 + _S3, y + _S3, _WIDE_FACE)
    x, right = _S4 + _S3 * 2 + _WIDE_FACE, WIDTH - _S4 - _S3
    name_line(c, row, x, right, y + 14, SIZE_NAME, _color(row))
    c.text(right, y + 54, _note(row), SIZE_TITLE, MUTED, anchor="ra")
    end = right - note_width - _S3 if note_width else right
    progress(c, x, end, y + 63, row)


def _half_row(c: Canvas, row: HomeRow, image, x: float, y: float, width: float) -> None:
    """한 줄에 둘. `주간·월간` 은 막대 아래에."""
    c.box(x, y, x + width, y + _HALF_H, PX["radius-md"], TILE)
    c.face(image, x + _S2, y + (_HALF_H - _HALF_FACE) / 2, _HALF_FACE)
    left, right = x + _S2 * 2 + _HALF_FACE, x + width - _S3
    name_line(c, row, left, right, y + 9, SIZE_TITLE, _color(row))
    progress(c, left, right, y + 42, row)
    c.text(left, y + 59, _note(row), SIZE_SMALL, MUTED, anchor="la")
