"""스케줄러를 다 끝낸 날의 카드 — 캐릭터들이 나란히 서서 한 번 폴짝 뛴다 (순수 렌더, ADR-0036).

시안은 docs/mockups/visual-refresh/스케줄러.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import NamedTuple

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    BADGE_ROW,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .card_parts import play_once
from .scheduler_home_card import day_text, png
from .tokens import PX

_S4 = PX["space-4"]
_RIGHT = WIDTH - _S4
_ROOM = _RIGHT - _S4
_MOVING_MAX = 5  # 넘으면 멈춘 그림. GIF 가 1MB 에 가까워진다
_HOP = {3: 20, 2.5: 18, 2: 9}  # 배율 → 뛰는 높이


class _Spot(NamedTuple):
    """캐릭터 하나가 서는 자리. half, height 는 남길 좌우 폭과 키(원본 px)."""

    x: float
    floor: float
    zoom: float
    half: int
    height: int


def render_scheduler_done(
    rows: Sequence[HomeRow],
    pictures: Mapping[str, bytes | None],
    day: date,
    *,
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """rows 는 다 끝낸 캐릭터 1~25명. pictures = ocid → 캐릭터 PNG(300×300).

    다섯 명까지 한 번 움직이는 GIF, 여섯 명부터 PNG 다. motion 이 꺼졌거나 그림이 하나도 없어도 PNG 다.
    """
    below = BADGE_ROW if badge else 0
    if len(rows) == 1:
        base, spots = _alone(rows[0], day, below)
    else:
        base, spots = _together(rows, day, below)
    if badge:
        base.badge(badge)
    people = []
    for row, spot in zip(rows, spots, strict=True):
        image = load_character(pictures.get(row.ocid))
        people.append((spot, image and fade_sides(image, spot.half)))

    if not motion or len(rows) > _MOVING_MAX or not any(image for _, image in people):
        return png(_frame(base, people, 1).image)
    count, ms = (9, 60) if len(rows) == 1 else (13, 80)
    frames = [_frame(base, people, i / (count - 1)).image for i in range(count)]
    return play_once(frames, [ms] * count, motion=True)


def _alone(row: HomeRow, day: date, below: int) -> tuple[Canvas, list[_Spot]]:
    """왼쪽에 캐릭터, 오른쪽에 글."""
    c = Canvas(WIDTH, 300 + below)
    x, floor = 300, 277
    title = f"{texts.SCHEDULER_TITLE} · {day_text(day)}"
    c.text(x, 66, title, SIZE_BODY, MUTED, anchor="la")
    c.text(x, 100, texts.SCHEDULER_DONE, SIZE_MOMENT, ACCENT, bold=True, anchor="la")
    name = c.fit(row.name, SIZE_NAME, True, _RIGHT - x)
    c.text(x, 180, name, SIZE_NAME, NAME, bold=True, anchor="la")
    c.text(x, 220, _completed(row.done), SIZE_BODY, MUTED, anchor="la")
    _floor(c, floor)
    return c, [_Spot(160, floor, 3, 36, 80)]


def _completed(count: int) -> str:
    return texts.SCHEDULER_COMPLETED.format(count=count)


def _floor(c: Canvas, y: float) -> None:
    c.box(_S4, y - 1, _RIGHT, y + 2, 1, LINE)


def _plan(count: int) -> tuple[float, list[int], int, int]:
    """인원 → (배율, 줄마다의 수, 줄 높이, 바닥선 아래 이름의 높이. 0 이면 이름 없음)."""
    if count <= 4:
        zoom, height = (2.5, 224) if count == 4 else (3, 264)
        return zoom, [count], height, 74
    if count <= 10:
        lines = [count] if count == 5 else [-(-count // 2), count // 2]
        return 2, lines, 168, 36
    lines = 2 if count <= 16 else 3
    return 1.5, [(count + lines - 1 - i) // lines for i in range(lines)], 136, 0


def _together(
    rows: Sequence[HomeRow], day: date, below: int
) -> tuple[Canvas, list[_Spot]]:
    """바닥선마다 나란히. 네 명까지는 이름 아래에 완료 수도 적는다."""
    zoom, lines, height, label = _plan(len(rows))
    top = 108 if len(lines) == 1 else 92
    margin = _S4 if not label else 6
    c = Canvas(WIDTH, top + len(lines) * (height + label) + margin + below)
    c.text(_S4, 24, texts.SCHEDULER_DONE, SIZE_MOMENT, ACCENT, bold=True, anchor="la")
    c.text(_RIGHT, 30, texts.SCHEDULER_TITLE, SIZE_BODY, MUTED, anchor="ra")
    total = f"{day_text(day)} · {_completed(sum(row.done for row in rows))}"
    c.text(_RIGHT, 58, total, SIZE_BODY, MUTED, anchor="ra")

    slot = _ROOM / max(lines)
    # 이름이 없으면 옆 사람과 조금 겹쳐 선다
    half = min(44, int(slot / 2 / zoom) + (0 if label else 6))
    big = len(lines) == 1 and len(rows) <= 4
    size, gap = (SIZE_TITLE, 12) if big else (SIZE_BODY, 9)
    spots, left = [], iter(rows)
    for line, count in enumerate(lines):
        floor = top + line * (height + label) + height
        _floor(c, floor)
        for i in range(count):
            row, x = next(left), WIDTH / 2 + slot * (i - (count - 1) / 2)
            spots.append(_Spot(x, floor, zoom, half, int((height - 6) / zoom)))
            if label:
                name = c.fit(row.name, size, True, slot - 10)
                c.text(x, floor + gap, name, size, NAME, bold=True)
            if big:
                c.text(x, floor + 44, _completed(row.done), SIZE_BODY, MUTED)
    return c, spots


def _frame(base: Canvas, people: Sequence[tuple], t: float) -> Canvas:
    """t(0~1)의 장. 왼쪽부터 차례로 한 번씩 뛰고, 0 과 1 에는 모두 바닥에 있다."""
    c = Canvas(WIDTH, base.image.height // SCALE)
    c.image.paste(base.image)
    lag = 0.5 / (len(people) - 1) if len(people) > 1 else 0
    span = 0.5 if len(people) > 1 else 1
    for i, (spot, image) in enumerate(people):
        x, floor, zoom, half, height = spot
        if image is None:  # 실루엣은 조금 작게, 뛰지 않는다
            c.character(None, x, floor, zoom=zoom * 0.8, half=half, height=height)
            continue
        now = min(max((t - i * lag) / span, 0), 1)
        up = round(4 * _HOP.get(zoom, 0) * now * (1 - now))
        c.character(image, x, floor - up, zoom=zoom, half=half, height=height)
    return c
