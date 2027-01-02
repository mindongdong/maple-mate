"""일정 카드 — 약속의 시각과 함께 갈 사람들 (순수 렌더, `asyncio.to_thread` 호출 전제, #415).

들어온 순서로 바닥선 위에 서고 정원이 있으면 빈자리를 점선으로 그린다. 키가 없거나 참여하지 않은 친구는
두건을 쓴 캐릭터다. 일곱 명부터는 얼굴 줄이고, 시작하면 모두 걷는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from ..plan import rules
from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    PAD,
    SIZE_BIG,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
    span,
)
from .card_parts import both_names, moving, name_tag, one_line, title_row
from .scheduler_home_card import day_text, headcount

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_RIGHT = WIDTH - PAD
_STAND_MAX = 6  # 넘으면 얼굴 줄이고, 한 줄에 놓는 얼굴 수이기도 하다
_HEAD = 140  # 캐릭터가 넘지 않는 높이. 시각의 아래
_UNDER = 84  # 바닥선 아래 이름표의 높이
_ZOOM = {1: 2.8, 2: 2.8, 3: 2.8, 4: 2.5, 5: 2.3, 6: 2.0}  # 자리 수 → 배율
_COLUMN_MAX = 200
_FACE = 32  # 얼굴 줄의 반지름
_FACE_TOP, _FACE_ROW = 160, 112


@dataclass(frozen=True)
class Member:
    """함께 가는 한 사람. 키가 없는 친구는 별명만 있다."""

    owner: str  # 서버 별명
    name: str = ""  # 캐릭터 이름
    image: bytes | None = None  # 서 있는 그림
    walk: Sequence[bytes] = ()  # 걷는 장들. 시작한 카드에만 쓴다


def plan_alt(
    title: str,
    at: datetime,
    people: Sequence[Member],
    *,
    capacity: int = 0,
    started: bool = False,
) -> str:
    """카드를 못 보는 사람을 위한 글."""
    count = headcount(len(people), capacity)
    return texts.PLAN_CARD_ALT.format(
        title=title,
        at=_moment(at),
        count=texts.PLAN_CARD_STARTED if started else count,
        people=", ".join(filter(None, (p.owner or p.name for p in people))),
    )


def render_plan(
    title: str,
    at: datetime,
    people: Sequence[Member],
    *,
    capacity: int = 0,
    started: bool = False,
    frame_ms: int,
    motion: bool = True,
) -> bytes:
    """title 은 `하드 세렌 약속` 이나 적은 제목, people 은 들어온 순서로 1~25명, capacity 0 은 정원이 없다.

    started 면 빈자리가 사라지고 시상대처럼 계속 걷는다. 걷는 장을 못 받은 사람은 서 있는 그림이다.
    motion 은 `Config.card_motion` 이고, 끄면 걷기의 둘째 장(`A02.1`)만 보낸다.
    """
    if len(people) > _STAND_MAX:
        return _faces(title, at, people, capacity, started).still()
    seats = len(people) if started else max(capacity, len(people))
    column = min((WIDTH - PAD * 2) / seats, _COLUMN_MAX)
    xs = [WIDTH / 2 + (i - (seats - 1) / 2) * column for i in range(seats)]
    zoom, floor = _ZOOM[seats], 312 if seats == _STAND_MAX else 338
    lit = (xs[0] + xs[len(people) - 1]) / 2
    base = Canvas(WIDTH, floor + _UNDER, ((lit, 210, 340, 0.26),))
    _head(base, title, at, len(people), capacity, started)
    base.hair(PAD, _RIGHT, floor, 1)
    for x in xs[len(people) :]:
        base.seat(x, floor + 1, zoom=zoom)
    for person, x in zip(people, xs, strict=False):
        room = column - 8
        owner, name = _names(base, person)
        name_tag(base, x, floor + 38, room, owner=owner, name=name)

    half = 44 if seats < 5 else 36
    poses = []  # 사람마다 (그릴 장들, 머리 끝과 발)
    for person in people:
        walk = [load_character(frame) for frame in person.walk if started]
        if not walk or None in walk:
            walk = list(filter(None, [load_character(person.image)]))
        poses.append((walk, span(walk, half) if walk else None))
    frames = []
    count = max(len(images) for images, _ in poses)
    for i in range(count or 1) if motion else (1,):
        c = base.copy()
        for (images, reach), x in zip(poses, xs, strict=False):
            c.character(
                images[i % len(images)] if images else None,
                x,
                floor + 1,
                zoom=zoom,
                room=floor - _HEAD,
                half=half,
                reach=reach,
            )
        frames.append(c)
    if len(frames) == 1:
        return frames[0].still()
    return moving([frame.image for frame in frames], [frame_ms] * len(frames))


def _faces(
    title: str, at: datetime, people: Sequence[Member], capacity: int, started: bool
) -> Canvas:
    rows = -(-len(people) // _STAND_MAX)
    lights = ((WIDTH / 2, 210, 340, 0.26),)
    c = Canvas(WIDTH, _FACE_TOP + rows * _FACE_ROW + 8, lights)
    _head(c, title, at, len(people), capacity, started)
    column = (WIDTH - PAD * 2) / _STAND_MAX
    for i, person in enumerate(people):
        row, place = divmod(i, _STAND_MAX)
        x, y = PAD + column * (place + 0.5), _FACE_TOP + _FACE_ROW * row
        c.face(load_character(person.image), x, y + _FACE, _FACE)
        owner = c.fit(_names(c, person)[0], SIZE_BODY, True, column - 12)
        c.text(x, y + 90, owner, SIZE_BODY, NAME, bold=True, anchor="ms")
    return c


def _names(c: Canvas, person: Member) -> tuple[str, str]:
    """이름표의 두 이름. 그릴 수 있는 것이 하나도 없으면(이모지뿐인 별명) `친구` 다."""
    owner, name = both_names(c, person.owner, person.name)
    return owner or texts.NEWS_AIM_NAMELESS, name


def _head(
    c: Canvas, title: str, at: datetime, people: int, capacity: int, started: bool
) -> None:
    """제목과 그 아래의 시각, 날짜, 인원수. 시작하면 `시작했어요` 가 크다."""
    title_row(c, c.fit(title, SIZE_TITLE, True, WIDTH - PAD * 2))
    if started:
        c.text(PAD, 112, texts.PLAN_CARD_STARTED, SIZE_BIG, NAME, bold=True)
        c.text(_RIGHT, 110, _moment(at), SIZE_BODY, MUTED, anchor="rs")
        return
    day, half, hour = _when(at)
    parts = (
        (f"{half} ", SIZE_NAME, ACCENT[1], True),
        (hour, SIZE_MOMENT, ACCENT[:2], True),
    )
    wide = one_line(c, PAD, 118, parts, "l")
    c.text(PAD + wide + 16, 118, day, SIZE_BODY, TEXT)
    count = headcount(people, capacity)
    c.number(_RIGHT, 116, count, SIZE_BIG, NAME, unit=TEXT, anchor="rs")


def _moment(at: datetime) -> str:
    """`1월 5일 화요일 오후 9:30`."""
    return " ".join(_when(at))


def _when(at: datetime) -> tuple[str, str, str]:
    """(`1월 5일 화요일`, `오후`, `9:30`). 밤 2시까지는 고른 날의 밤이다(`1월 6일 수요일 밤 12:30`)."""
    day, minute = rules.split(at)
    half, hour = rules.time_text(minute).split()
    return day_text(day), half, hour
