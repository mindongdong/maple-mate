"""스케줄러를 다 끝낸 날의 카드 — 캐릭터들이 나란히 서서 한 번 폴짝 뛴다 (순수 렌더, ADR-0036)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date
from typing import NamedTuple

from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import corner_badge, play_once
from .scheduler_home_card import day_text

_ROOM = WIDTH - PAD * 2
_MOVING_MAX = 5  # 넘으면 멈춘 그림
_HOP = {3: 20, 2.4: 18, 2: 12}  # 배율 → 뛰는 높이


class _Spot(NamedTuple):
    """캐릭터 하나가 서는 자리. room 은 키가 넘지 않는 높이, half 는 남길 좌우 폭(원본 px)."""

    x: float
    floor: float
    zoom: float
    room: float
    half: int


def render_scheduler_done(
    rows: Sequence[HomeRow],
    pictures: Mapping[str, bytes | None],
    day: date,
    *,
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """rows 는 다 끝낸 캐릭터 1~25명. pictures = ocid → 캐릭터 PNG(300×300).

    다섯 명까지 한 번 움직이고, 여섯 명부터는 멈춘 그림이다. motion 이 꺼졌거나 그림이 하나도 없어도 그렇다.
    """
    if len(rows) == 1:
        base, spots = _alone(rows[0], day)
    else:
        base, spots = _together(rows, day, 34 if badge else 0)
    if badge:
        corner_badge(base, badge)
    people = [
        (spot, load_character(pictures.get(row.ocid)))
        for row, spot in zip(rows, spots, strict=True)
    ]
    motion = motion and len(rows) <= _MOVING_MAX and any(image for _, image in people)
    count, ms = (9, 60) if len(rows) == 1 else (13, 80)
    steps = [i / (count - 1) for i in range(count)] if motion else [1]
    frames = [_frame(base, people, step) for step in steps]
    return play_once(frames, [ms] * len(frames), motion=motion)


def _completed(count: int) -> str:
    return texts.SCHEDULER_COMPLETED.format(count=count)


def _alone(row: HomeRow, day: date) -> tuple[Canvas, list[_Spot]]:
    """왼쪽에 캐릭터, 오른쪽에 글."""
    x, floor = 352, 286
    c = Canvas(WIDTH, 320, ((184, 130, 260, 0.26), (560, 60, 380, 0.06)))
    c.glow(184, 180, 200, ACCENT[1], 0.1)
    c.text(x - 2, 156, texts.SCHEDULER_DONE, SIZE_MOMENT, ACCENT[:2], bold=True)
    name = c.fit(row.name, SIZE_NAME, True, WIDTH - PAD - x)
    c.text(x, 206, name, SIZE_NAME, NAME, bold=True)
    line = f"{day_text(day)} · {_completed(row.done)}"
    c.text(x, 238, line, SIZE_NOTE, MUTED)
    return c, [_Spot(184, floor, 3, 224, 44)]


def _plan(count: int) -> tuple[float, list[int], int, int]:
    """인원 → (배율, 줄마다의 수, 줄 높이, 바닥선 아래 이름의 높이. 0 이면 이름 없음)."""
    if count <= 4:
        return (3 if count < 4 else 2.4), [count], 204, 82
    if count <= 10:
        lines = [count] if count == 5 else [-(-count // 2), count // 2]
        return 2, lines, 166, 46
    lines = 2 if count <= 16 else 3
    return 1.5, [(count + lines - 1 - i) // lines for i in range(lines)], 132, 0


def _together(
    rows: Sequence[HomeRow], day: date, down: int
) -> tuple[Canvas, list[_Spot]]:
    """바닥선마다 나란히. 네 명까지는 이름 아래에 완료 수도 적는다. down = 표시 알약이 차지하는 높이."""
    zoom, lines, high, label = _plan(len(rows))
    top, middle = 124 + down, WIDTH / 2
    height = top + len(lines) * (high + label) + (6 if label else 24)
    c = Canvas(WIDTH, height, ((middle, 170, 420, 0.22),))
    c.glow(middle, 220, 300, ACCENT[1], 0.1)
    word = texts.SCHEDULER_DONE
    c.text(middle, 78 + down, word, SIZE_MOMENT, ACCENT[:2], bold=True, anchor="ms")
    total = f"{day_text(day)} · {_completed(sum(row.done for row in rows))}"
    c.text(middle, 110 + down, total, SIZE_NOTE, MUTED, anchor="ms")

    slot = _ROOM / max(lines)
    # 이름이 없으면 옆 사람과 조금 겹쳐 선다
    half = min(44, int(slot / 2 / zoom) + (0 if label else 6))
    big = len(lines) == 1 and len(rows) <= 4
    size = SIZE_TITLE if big else SIZE_BODY
    spots, left = [], iter(rows)
    for line, count in enumerate(lines):
        floor = top + line * (high + label) + high
        c.hair(PAD, WIDTH - PAD, floor, 1)
        for i in range(count):
            row, x = next(left), middle + slot * (i - (count - 1) / 2)
            spots.append(_Spot(x, floor + 1, zoom, high - 10, half))
            if label:
                name = c.fit(row.name, size, True, slot - 10)
                at = x, floor + (38 if big else 30)
                c.text(*at, name, size, NAME, bold=True, anchor="ms")
            if big:
                done = _completed(row.done)
                c.text(x, floor + 66, done, SIZE_NOTE, MUTED, anchor="ms")
    return c, spots


def _frame(base: Canvas, people: Sequence[tuple], t: float) -> Canvas:
    """t(0~1)의 장. 왼쪽부터 차례로 한 번씩 뛰고, 0 과 1 에는 모두 바닥에 있다."""
    c = base.copy()
    lag = 0.5 / (len(people) - 1) if len(people) > 1 else 0
    span = 0.5 if len(people) > 1 else 1
    for i, ((x, floor, zoom, room, half), image) in enumerate(people):
        now = min(max((t - i * lag) / span, 0), 1)
        up = round(4 * _HOP.get(zoom, 0) * now * (1 - now)) if image else 0
        c.character(image, x, floor, zoom=zoom, room=room, half=half, up=up)
    return c
