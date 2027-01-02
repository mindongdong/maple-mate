"""스케줄러 홈 카드 — 할 일이 남은 캐릭터의 줄과 다 끝낸 캐릭터의 얼굴 한 장 (순수 렌더, ADR-0036).

세 스케줄러 카드가 함께 쓰는 글과 막대도 여기에 있다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image

from ..plan import rules
from ..scheduler.service import HomeRow
from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    PAD,
    SCALE,
    SIZE_BIG,
    SIZE_BODY,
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
    ramp,
)
from .card_parts import exp_bar, title_row
from .embeds import KST

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_RIGHT = WIDTH - PAD
_TOP = 106  # 머리의 높이
_WIDE_MAX = 4  # 넘으면 한 줄에 둘
_WIDE_H, _HALF_H = 98, 84
_COLUMNS = 28  # 두 줄 사이
_DONE_H, _DONE_FACE = 66, 19  # 다 끝낸 캐릭터의 줄과 얼굴 반지름
_NAMED_MAX = 3  # 다 끝낸 캐릭터의 이름을 함께 적는 수
_PLANS_MAX = 2  # 적는 일정
_PLAN_WHEN, _PLAN_TITLE = 226, 390  # 일정의 시각과 제목의 왼쪽 끝


@dataclass(frozen=True)
class HomePlan:
    """다가오는 일정 하나. title 은 `하드 세렌` 이나 적은 제목, capacity 0 은 정원이 없다."""

    title: str
    at: datetime
    people: int = 1
    capacity: int = 0
    alone: bool = False  # 채널에 올리지 않고 나만 보는 일정

    @property
    def who(self) -> str:
        if self.alone:
            return texts.PLAN_CARD_ALONE
        return headcount(self.people, self.capacity)

    def when(self, today: date) -> str:
        """`오늘 오후 9:30`, `1/8 금 오후 6:00`. 밤 2시까지는 고른 날의 밤이다(`1/8 금 밤 12:30`)."""
        day, minute = rules.split(self.at)
        weekday = "월화수목금토일"[day.weekday()]
        word = "오늘" if day <= today else f"{day.month}/{day.day} {weekday}"
        return f"{word} {rules.time_text(minute)}"


def clock(at: datetime) -> tuple[str, str]:
    """한국 시각의 (`오후`, `9:30`)."""
    at = at.astimezone(KST)
    return "오전" if at.hour < 12 else "오후", f"{at.hour % 12 or 12}:{at:%M}"


def headcount(people: int, capacity: int) -> str:
    return f"{people}/{capacity}명" if capacity else f"{people}명"


def day_text(day: date) -> str:
    return f"{day.month}월 {day.day}일 {'월화수목금토일'[day.weekday()]}요일"


def left_text(today: int, later: int) -> str:
    """마감이 오늘인 수. 없으면 주간·월간까지 다 끝냈는지."""
    if today:
        return texts.SCHEDULER_LEFT.format(count=today)
    return texts.SCHEDULER_TODAY_DONE if later else texts.SCHEDULER_DONE


def draw_left(c: Canvas, today: int, later: int, y: float) -> float:
    """오른쪽 끝의 남은 수. 카드에서 가장 크다. 폭을 돌려준다."""
    left = left_text(today, later)
    size, fill = (SIZE_BIG, ACCENT[:2]) if today else (SIZE_NAME, NAME)
    c.number(_RIGHT, y, left, size, fill, unit=TEXT, anchor="rs")
    return c.number_width(left, size)


def progress(c: Canvas, x1: float, x2: float, y: float, row: HomeRow) -> None:
    """진행 막대. 끝낸 수 ÷ 전체."""
    exp_bar(c, x1, x2, y, row.done / ((row.done + row.left) or 1))


def render_scheduler_home(
    rows: Sequence[HomeRow],
    faces: Mapping[str, bytes | None],
    day: date,
    *,
    badge: str | None = None,
    plans: Sequence[HomePlan] = (),
) -> bytes:
    """rows 는 그릴 순서대로 2~25개이고 하나라도 남은 것이 있다. 다 끝낸 캐릭터는 그 아래에 얼굴로 모은다.

    faces = ocid → 캐릭터 PNG(300×300). badge = 오른쪽 위의 표시(마지막 값의 시각).
    plans = 다가오는 일정 모두, 가까운 것부터. 맨 아래에 둘까지 적고 나머지는 센다.
    """
    images = {row.ocid: load_character(faces.get(row.ocid)) for row in rows}
    work = [row for row in rows if row.left]
    done = [row for row in rows if not row.left]
    wide = len(work) <= _WIDE_MAX
    lines, high = (len(work), _WIDE_H) if wide else (-(-len(work) // 2), _HALF_H)
    top = _TOP + (30 if badge else 0)
    bottom = top + lines * high
    end = bottom + (_DONE_H if done else 0)
    height = end + (_WIDE_H if plans else 0) + (8 if plans or not done else 0)
    c = Canvas(WIDTH, height, ((120, 40, 420, 0.1),))
    title_row(c, texts.SCHEDULER_TITLE, badge=badge)
    c.text(PAD, top - 30, day_text(day), SIZE_NOTE, MUTED)
    later = sum(row.later for row in work)
    y = top - 48 if later else top - 38
    draw_left(c, sum(row.today for row in work), later, y)
    if later:
        c.text(_RIGHT, top - 20, _later(later), SIZE_NOTE, MUTED, anchor="rs")
    width = WIDTH - PAD * 2 if wide else (WIDTH - PAD * 2 - _COLUMNS) / 2
    for i, row in enumerate(work):
        line, column = (i, 0) if wide else divmod(i, 2)
        x, y = PAD + column * (width + _COLUMNS), top + line * high
        c.hair(x, x + width, y)
        _row(c, row, images[row.ocid], x, y + high / 2, x + width, wide)
    if done:
        c.hair(PAD, _RIGHT, bottom)
        named = [(c.printable(row.name), images[row.ocid]) for row in done]
        _done_faces(c, named, bottom + _DONE_H / 2)
    if plans:
        c.hair(PAD, _RIGHT, end)
        _plans(c, plans, day, end + _WIDE_H / 2)
    return c.still()


def home_alt(rows: Sequence[HomeRow], day: date, plans: Sequence[HomePlan] = ()) -> str:
    """홈 카드를 못 보는 사람을 위한 글."""
    total = left_text(sum(row.today for row in rows), sum(row.later for row in rows))
    people = ", ".join(f"{row.name} {left_text(row.today, row.later)}" for row in rows)
    said = [texts.SCHEDULER_TITLE, total, people]
    if plans:
        shown = [f"{p.when(day)} {p.title} {p.who}" for p in plans[:_PLANS_MAX]]
        line = ", ".join(filter(None, [*shown, _more(plans)]))
        said.append(f"{texts.PLAN_CARD_LINE} {line}")
    return ". ".join(said)


def _later(count: int) -> str:
    return texts.SCHEDULER_LATER.format(count=count) if count else ""


def _row(
    c: Canvas, row: HomeRow, image, x: float, middle: float, right: float, wide: bool
) -> None:
    """얼굴, 이름과 진행 막대, 오른쪽 끝에 남은 수와 주간·월간. middle 은 세로 가운데."""
    radius, size, value = (
        (32, SIZE_NAME, SIZE_VALUE) if wide else (27, SIZE_TITLE, SIZE_NAME)
    )
    c.face(image, x + radius + 2, middle, radius)
    left = x + radius * 2 + (20 if wide else 14)
    # 막대의 길이는 카드 안에서 모두 같다
    end = right - c.width(_later(88), SIZE_NOTE, False) - (24 if wide else 12)
    text = texts.SCHEDULER_COUNT.format(count=row.today)
    if row.today:
        c.number(right, middle - 3, text, value, NAME, anchor="rs")
        room = right - left - c.number_width(text, value) - 12
    else:
        text = left_text(0, row.later)
        c.text(right, middle - 4, text, SIZE_NOTE, MUTED, anchor="rs")
        room = right - left - c.width(text, SIZE_NOTE, False) - 12
    c.text(right, middle + 24, _later(row.later), SIZE_NOTE, MUTED, anchor="rs")
    name = c.fit(row.name, size, True, room)
    c.text(left, middle - 4, name, size, NAME, bold=True)
    progress(c, left, end, middle + 15, row)


def _done_faces(
    c: Canvas, done: Sequence[tuple[str, Image.Image | None]], middle: float
) -> None:
    """다 끝낸 캐릭터의 얼굴 한 줄. done = (이름, 그림). 셋까지는 이름도, 자리를 넘으면 `+3`."""
    label, side = texts.SCHEDULER_DONE_CHARACTERS, _DONE_FACE * 2
    if len(done) > _NAMED_MAX:
        label = f"{label} {len(done)}"
    c.text(PAD, middle + 7, label, SIZE_NOTE, MUTED)
    x = PAD + c.width(label, SIZE_NOTE, False) + 16
    if len(done) <= _NAMED_MAX:
        room = (_RIGHT - x + 18) / len(done) - 18 - side - 10
        for name, image in done:
            c.face(image, x + _DONE_FACE, middle, _DONE_FACE)
            x += side + 10
            name = c.fit(name, SIZE_BODY, False, room)
            c.text(x, middle + 7, name, SIZE_BODY, TEXT)
            x += c.width(name, SIZE_BODY, False) + 18
        return
    fit = int((_RIGHT - x + 8) // (side + 8))
    shown = done if len(done) <= fit else done[: fit - 1]
    for _, image in shown:
        c.face(image, x + _DONE_FACE, middle, _DONE_FACE)
        x += side + 8
    if rest := len(done) - len(shown):
        c.text(x + 2, middle + 7, f"+{rest}", SIZE_NOTE, MUTED)


def _more(plans: Sequence[HomePlan]) -> str:
    rest = len(plans) - _PLANS_MAX
    return texts.PLAN_CARD_MORE.format(count=rest) if rest > 0 else ""


def _plans(c: Canvas, plans: Sequence[HomePlan], day: date, middle: float) -> None:
    """메이트의 얼굴과 `일정`, 오른쪽에 한 줄에 하나씩 시각, 제목, 인원수. middle 은 세로 가운데."""
    shown, more = plans[:_PLANS_MAX], _more(plans)
    _mate_face(c, PAD + 34, middle, 32)
    y = middle - 4 if more else middle + 9
    c.text(PAD + 84, y, texts.PLAN_CARD_LINE, SIZE_NAME, NAME, bold=True)
    c.text(PAD + 84, middle + 24, more, SIZE_NOTE, MUTED)
    lines = (middle - 9, middle + 25) if len(shown) > 1 else (middle + 8,)
    for plan, y in zip(shown, lines, strict=True):
        c.text(_PLAN_WHEN, y, plan.when(day), SIZE_NOTE, TEXT)
        c.text(_RIGHT, y, plan.who, SIZE_NOTE, MUTED, anchor="rs")
        room = _RIGHT - _PLAN_TITLE - c.width(plan.who, SIZE_NOTE, False) - 16
        title = c.fit(plan.title, SIZE_BODY, True, room)
        c.text(_PLAN_TITLE, y, title, SIZE_BODY, NAME, bold=True)


@lru_cache(maxsize=1)
def _mate() -> Image.Image:
    path = Path(__file__).parent / "assets" / "mate.webp"
    with Image.open(path) as image:
        return image.convert("RGBA")


def _mate_face(c: Canvas, cx: float, cy: float, radius: float) -> None:
    """캐릭터의 얼굴과 같은 동그라미 안의 메이트."""
    side = round(radius * 2 * SCALE)
    tile = ramp((mix(TILE, NAME, 0.1), mix(TRACK, NAME, 0.03)), side, side)
    wide = round(side * 0.75)
    mate = _mate()
    size = wide, round(mate.height * wide / mate.width)
    mate = mate.resize(size, Image.Resampling.LANCZOS)
    tile.paste(mate, ((side - size[0]) // 2, (side - size[1]) // 2 + SCALE), mate)
    c.box(cx - radius, cy - radius, cx + radius, cy + radius, radius, tile)
