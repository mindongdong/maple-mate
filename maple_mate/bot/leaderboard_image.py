"""경험치 그래프 — 한 사람에 한 줄 (순수 렌더, `asyncio.to_thread` 전제, ADR-0011).

줄 순서는 지금 레벨 순위고, 줄마다 첫날 레벨에서 지금 레벨까지 자기 선을 그린다. 줄 안의 눈금은
고르지만 줄끼리는 다르다. 많이 오른 줄의 언덕이 높되 비례하지는 않아, 한 사람이 크게 올라도 남의
선이 눕지 않는다. 다섯 명까지 한 줄에 한 명, 여섯 명부터 두 칸이고 왼쪽 칸부터 채운다.

누구를 어떤 이름과 순위로 넣을지는 부르는 쪽이 정한다. 소식과 `/비교` 의 그래프는 선이 한 번 그려지고 멈추는
그림이다(`Graph.picture`, #271). 다 그린 그림을 한 번만 만들고, 장마다 왼쪽부터 드러낸다.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from itertools import pairwise

from PIL import Image

from . import texts
from .canvas import (
    GOLD,
    GRADE_COLORS,
    METAL,
    MUTED,
    NAME,
    NEUTRAL,
    PAD,
    SCALE,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    Tint,
    load_character,
    smooth,
)
from .card_parts import moving, rank_mark, title_row

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_HEAD, _AXIS = 76, 44  # 제목 줄, 날짜 줄
_COLUMNS = 28  # 두 칸 사이
_ROW_H = {1: 200, 2: 150, 3: 124}  # 네 명부터는 _FULL_H 를 나누되 _MOST_H 까지
_FULL_H, _MOST_H = 522, 100
_ONE_COLUMN = 5  # 이보다 많으면 두 칸
_HALF_ROW = 80
_LOW = 0.25  # 조금이라도 오른 줄의 언덕이 칸에서 차지하는 최소 높이

# ── 움직임 ──────────────────────────────────────────────────────────────────
_STEPS = 13  # 첫 장 뒤로 선이 나아가는 장의 수
_FIRST_MS, _STEP_MS = 600, 110


@dataclass(frozen=True)
class ExpEntry:
    """그래프 한 줄. points = [(날짜, 레벨 + exp%/100 | None)] — 모든 사람의 날짜는 같다."""

    name: str
    level: int
    percent: int | None
    rank: int
    points: Sequence[tuple[date, float | None]] = ()
    face: bytes | None = None  # 캐릭터 PNG(300×300)
    climbed: int = 0  # 기간 첫날보다 오른 순위. `leaderboard.service.climbs` 가 센다
    challengers: bool = False  # 본서버와 섞어 볼 때 이름 옆에 "챌" 표시
    character: str = ""  # name 에 그릴 수 있는 글자가 없으면 대신 쓰는 캐릭터 이름


def render_progress_graph(
    entries: Sequence[ExpEntry],
    *,
    period: int,
    challengers: bool = False,
    stale: bool = False,
) -> bytes:
    """순위순 1~10명의 멈춘 그림. challengers·stale 은 제목 줄의 표시."""
    graph = Graph(entries, period=period, challengers=challengers, stale=stale)
    return graph.render().still()


class Graph:
    """자리를 정해 둔 그래프 한 장. `lines` 는 줄마다 선의 점 [(x, y)] 이고 기록이 없으면 비었다."""

    def __init__(
        self,
        entries: Sequence[ExpEntry],
        *,
        period: int,
        challengers: bool = False,
        stale: bool = False,
    ) -> None:
        self.entries, self.period = entries, period
        self.challengers, self.stale = challengers, stale
        count = len(entries)
        self.alone = count == 1 and entries[0].rank == 1  # 순위도 금색도 없다
        self.halves = count > _ONE_COLUMN
        self._per_column = -(-count // 2) if self.halves else count
        room = (_FULL_H - _HEAD - _AXIS) / self._per_column
        self.row_h = _ROW_H.get(count, min(_MOST_H, room))
        if self.halves:
            self.row_h = _HALF_ROW
        self.row_w = WIDTH - PAD * 2
        if self.halves:
            self.row_w = (self.row_w - _COLUMNS) / 2

        self._known = [[(d, v) for d, v in e.points if v is not None] for e in entries]
        self._days = sorted({d for known in self._known for d, _ in known})
        self._gains = [k[-1][1] - k[0][1] if k else 0.0 for k in self._known]
        self.collecting = len(self._days) == 1  # 모두 하루뿐이라 그을 선이 없다
        # 두 칸은 선이 짧아 날짜를 적지 않는다
        axis = 20 if self.halves and not self.collecting else _AXIS
        self.height = round(_HEAD + self.row_h * self._per_column + axis)
        self.lines = [self._line(i) for i in range(count)]
        self._level_ups = [self._crossings(i) for i in range(count)]

    @property
    def rose(self) -> bool:
        """한 사람이라도 오른 것으로 적히는지."""
        return any(_shown(gain) for gain in self._gains)

    # ── 자리 ────────────────────────────────────────────────────────────────

    def corner(self, i: int) -> tuple[float, float]:
        """줄의 왼쪽 위."""
        column, row = divmod(i, self._per_column)
        return (
            PAD + column * (self.row_w + _COLUMNS),
            _HEAD + row * self.row_h,
        )

    def plot(self, i: int) -> tuple[float, float, float, float]:
        """선이 놓이는 칸 (왼쪽, 위, 오른쪽, 아래)."""
        x, y = self.corner(i)
        if self.halves:
            return x + 200, y + 16, x + 288, y + self.row_h - 14
        return 362, y + 20, 640, y + self.row_h - 14

    def _x(self, i: int, day: date) -> float:
        left, _, right, _ = self.plot(i)
        first, last = self._days[0], self._days[-1]
        return left + (right - left) * (day - first).days / (last - first).days

    def _ticks(self) -> list[date]:
        """날짜를 적을 날. 마지막 날부터 거꾸로, 붙은 날은 건너뛴다."""
        if len(self._days) < 2 or self.halves:
            return []
        gap = (self._days[-1] - self._days[0]).days / 4
        kept = [self._days[-1]]
        for day in reversed(self._days):
            if (kept[-1] - day).days >= gap:
                kept.append(day)
        return kept

    def _line(self, i: int) -> list[tuple[float, float]]:
        """빠진 날은 앞뒤를 잇는다. 가장 낮은 값이 칸의 바닥이라 내려간 날도 칸 안에 있다."""
        known = self._known[i]
        if not known or self.collecting:
            return []
        _, top, _, floor = self.plot(i)
        low = min(v for _, v in known)
        span = max(v for _, v in known) - low
        if _shown(span):
            most = max(*self._gains, 0.01)
            share = _LOW + (1 - _LOW) * math.sqrt(min(1.0, span / most))
            per = (floor - top) * share / span
        else:
            per = 0.0
            floor = (floor + top) / 2 if self.alone else floor
        return [(self._x(i, d), floor - (v - low) * per) for d, v in known]

    def _crossings(self, i: int) -> list[tuple[float, float]]:
        """레벨이 바뀐 자리. 점끼리 겹치는 것은 뺀다(한 달에 30레벨이 오르기도 한다).

        끝점과 겹치는 것은 끝점 바로 앞으로 당긴다. 빼면 어제오늘 오른 레벨이 보이지 않는다.
        """
        line, values = self.lines[i], [v for _, v in self._known[i]]
        if not line:
            return []
        apart = 14
        kept: list[tuple[float, float]] = []
        for (a, (xa, ya)), (b, (xb, yb)) in pairwise(zip(values, line, strict=True)):
            for level in range(math.floor(a) + 1, math.floor(b) + 1):
                part = (level - a) / (b - a)
                at = xa + (xb - xa) * part, ya + (yb - ya) * part
                if math.dist(at, line[-1]) < apart:
                    x = line[-1][0] - apart
                    if x < line[0][0]:
                        continue
                    at = x, _height(line, x)
                if not kept or math.dist(at, kept[-1]) >= 12:
                    kept.append(at)
        return kept

    # ── 움직이는 그림 ───────────────────────────────────────────────────────

    def picture(self, *, motion: bool) -> bytes:
        """선이 한 번 그려지고 멈추는 그림. 오른 사람이 없거나 motion 을 끄면 다 그린 그림이다."""
        done = self.render()
        if not motion or not self.rose:
            return done.still()
        frames = self._reveal(self.render(lines=False), done)
        return moving(frames, [_FIRST_MS] + [_STEP_MS] * _STEPS, loop=1)

    def _reveal(self, bare: Canvas, done: Canvas) -> list[Image.Image]:
        """bare = 선이 없는 그림. 흐린 선을 깔고 왼쪽부터 드러내며, 끝점이 선을 끌고 간다."""
        faint = bare.copy()
        faint.image.paste(Image.blend(bare.image, done.image, 0.28))
        frames = [faint.image]
        for step in range(1, _STEPS):
            frame = faint.copy()
            part = 1 - (1 - step / _STEPS) ** 1.6  # 빠르게 나아가다 천천히 멈춘다
            for i, line in enumerate(self.lines):
                left, _, right, _ = self.plot(i)
                x = left + (right - left) * part
                if not line or x <= line[0][0]:
                    continue
                x, y = min(x, line[-1][0]), self.corner(i)[1] + 1
                box = [round(v * SCALE) for v in (left - 8, y, x, y + self.row_h - 1)]
                frame.image.paste(done.image.crop(box), box[:2])
                frame.tip(x, _height(smooth(line), x), self._tint(i))
            frames.append(frame.image)
        return [*frames, done.image]

    # ── 그리기 ──────────────────────────────────────────────────────────────

    def render(self, *, lines: bool = True) -> Canvas:
        """lines = 선을 그릴지. 글과 얼굴은 늘 같다."""
        c = Canvas(WIDTH, self.height, ((120, 40, 420, 0.1),))
        note = "" if self.collecting else texts.GRAPH_DAYS.format(days=self._length())
        marks = {"challengers": self.challengers, "stale": self.stale}
        title_row(c, texts.GRAPH_TITLE, note=note, **marks)
        for i in range(len(self.entries)):
            x, y = self.corner(i)
            if i % self._per_column:
                c.hair(x, x + self.row_w, y)
            (self._draw_half if self.halves else self._draw_row)(c, i)
            if lines and self.lines[i]:
                self._draw_line(c, i)
        bottom = self.height - 18
        for day in self._ticks():
            label = f"{day.month}.{day.day}"
            c.text(self._x(0, day), bottom, label, SIZE_NOTE, MUTED, anchor="ms")
        if self.collecting:
            at = WIDTH / 2, bottom
            c.text(*at, texts.GRAPH_FIRST_DAY, SIZE_BODY, TEXT, anchor="ms")
        return c

    def _length(self) -> int:
        """기록이 기간보다 짧으면 실제로 그린 날 수."""
        start = min((d for e in self.entries for d, _ in e.points), default=None)
        if not self._days or self._days[0] == start:
            return self.period
        return min(self.period, (self._days[-1] - self._days[0]).days + 1)

    def _draw_line(self, c: Canvas, i: int) -> None:
        line = self.lines[i]
        base = self.corner(i)[1] + self.row_h - 1
        flat = len({y for _, y in line}) == 1
        c.curve(line, self._tint(i), base, dots=self._level_ups[i], flat=flat)

    def _tint(self, i: int) -> Tint:
        """선의 색. 1위만 금색이다."""
        return GOLD if self.entries[i].rank == 1 and not self.alone else NEUTRAL

    def _metal(self, i: int) -> Tint | None:
        return None if self.alone else METAL.get(self.entries[i].rank)

    def _draw_row(self, c: Canvas, i: int) -> None:
        """한 줄에 한 명 — 순위, 얼굴, 이름과 오른 만큼, 첫날 레벨, (선), 지금 레벨."""
        entry, y = self.entries[i], self.corner(i)[1]
        middle, x = y + self.row_h / 2, 152
        if self.alone:
            x = 108
        else:
            self._draw_rank(c, i, 50, middle)
        c.face(load_character(entry.face), x - 44, middle, 29, self._metal(i))
        gain = self._gains[i]
        risen = _shown(gain)  # 오르지 않았으면 비워 둔다
        name_y = middle - 3 if risen else middle + 9
        _draw_name(c, entry, x, name_y, 284 - x, SIZE_TITLE)
        if risen:
            text = texts.GRAPH_GAIN.format(gain=gain)
            c.text(x, middle + 24, text, SIZE_NOTE, MUTED)
        known = self._known[i]
        if len(known) > 1:
            first = f"{math.floor(known[0][1] * 100 + 1e-6) / 100:.2f}"
            c.text(346, middle + 7, first, SIZE_NOTE, MUTED, anchor="rs")
        level = str(entry.level)
        c.text(664, middle + 1, level, SIZE_NAME, NAME, bold=True)
        if entry.percent is not None:
            c.text(664, middle + 26, f"{entry.percent}%", SIZE_NOTE, MUTED)
        self._draw_empty(c, i)

    def _draw_half(self, c: Canvas, i: int) -> None:
        """두 칸 — 이름 밑에 오른 만큼, 선은 짧게. 첫날 레벨은 뺀다."""
        entry, (x, y) = self.entries[i], self.corner(i)
        middle, right = y + self.row_h / 2, x + self.row_w
        self._draw_rank(c, i, x + 14, middle)
        c.face(load_character(entry.face), x + 56, middle, 22, self._metal(i))
        risen = _shown(self._gains[i])
        name_y = middle - 2 if risen else middle + 8
        _draw_name(c, entry, x + 90, name_y, 106, SIZE_BODY)
        if risen:
            text = f"+{self._gains[i]:.2f}"
            c.text(x + 90, middle + 21, text, SIZE_NOTE, MUTED)
        level = str(entry.level)
        c.text(right, middle - 1, level, SIZE_TITLE, NAME, bold=True, anchor="rs")
        if entry.percent is not None:
            percent = f"{entry.percent}%"
            c.text(right, middle + 21, percent, SIZE_NOTE, MUTED, anchor="rs")
        self._draw_empty(c, i)

    def _draw_rank(self, c: Canvas, i: int, x: float, middle: float) -> None:
        """순위. 첫날보다 올랐으면 아래에 `▲2`. 내려간 것은 적지 않는다."""
        entry, radius = self.entries[i], 13 if self.halves else 16
        if entry.climbed:
            text = f"▲{entry.climbed}"
            c.text(x, middle + 28, text, SIZE_NOTE, TEXT, bold=True, anchor="ms")
            middle, radius = middle - 9, 13
        rank_mark(c, x, middle, radius, entry.rank, SIZE_BODY)

    def _draw_empty(self, c: Canvas, i: int) -> None:
        if not self._known[i]:
            left, top, right, bottom = self.plot(i)
            at = (left + right) / 2, (top + bottom) / 2
            size = SIZE_NOTE if self.halves else SIZE_BODY
            words = c.fit(texts.GRAPH_NO_POINTS, size, False, right - left)
            c.text(*at, words, size, MUTED, anchor="mm")


def _draw_name(
    c: Canvas, entry: ExpEntry, x: float, y: float, room: float, size: int
) -> None:
    """이름과 `챌`. 긴 이름은 말줄임표로 끊는다. y 는 밑선."""
    room -= c.width("챌", SIZE_NOTE, True) + 5 if entry.challengers else 0
    name = c.printable(entry.name) or entry.character
    name = c.fit(name, size, True, room)
    c.text(x, y, name, size, NAME, bold=True)
    if entry.challengers:
        x += c.width(name, size, True) + 5
        c.text(x, y, "챌", SIZE_NOTE, GRADE_COLORS["유니크"], bold=True)


def _shown(gain: float) -> bool:
    """`+0.01` 부터 오른 것으로 본다."""
    return round(gain, 2) > 0


def _height(line: Sequence[tuple[float, float]], x: float) -> float:
    """선이 x 를 지나는 y. x 는 선의 처음과 끝 사이다."""
    for (xa, ya), (xb, yb) in pairwise(line):
        if x <= xb:
            return ya + (yb - ya) * (x - xa) / (xb - xa)
    return line[-1][1]
