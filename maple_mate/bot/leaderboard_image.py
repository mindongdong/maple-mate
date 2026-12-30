"""경험치 그래프 PNG 렌더 — 한 사람에 한 줄 (순수 렌더, `asyncio.to_thread` 전제, ADR-0011).

줄 순서는 지금 레벨 순위고, 줄마다 첫날 레벨에서 지금 레벨까지 자기 선을 그린다. 줄 안의 눈금은
고르지만 줄끼리는 다르다. 많이 오른 줄의 언덕이 높되 비례하지는 않아, 한 사람이 크게 올라도 남의
선이 눕지 않는다. 다섯 명까지 한 줄에 한 명, 여섯 명부터 두 칸이고 왼쪽 칸부터 채운다.

누구를 어떤 이름과 순위로 넣을지는 부르는 쪽이 정한다. 소식과 `/비교` 의 그래프는 선이 한 번 그려지고 멈추는
GIF 다(`Graph.picture`, #271). 다 그린 그림과 선이 흐린 그림을 한 번씩만 그리고, 장마다 왼쪽부터 옮겨 붙인다.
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
    ACCENT,
    CHALLENGERS,
    DARK,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    SCALE,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
    round_mask,
)
from .card_parts import corner_badge, exp_text, same_palette, save_once, title_row
from .tokens import PX, RGB

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_PAD, _GAP = PX["space-4"], PX["space-2"]
_HEAD, _AXIS = 60, 34  # 제목 줄, 날짜 줄
_FULL_H = 496  # PC 가 첨부 그림을 가장 크게 보여 주는 높이(폭 780)
_ROW_H = {1: 214, 2: 153, 3: 124}  # 네 명부터는 _FULL_H 를 나눈다
_ONE_COLUMN = 5  # 이보다 많으면 두 칸
_LOW = 0.25  # 조금이라도 오른 줄의 언덕이 칸에서 차지하는 최소 높이

# ── 움직임 ──────────────────────────────────────────────────────────────────
_STEPS = 20  # 첫 장 뒤로 선이 나아가는 장의 수
_FIRST_MS, _STEP_MS = 600, 80
_MOST_BYTES = 1_000_000  # 넘으면 멈춘 그림으로 보낸다(PRODUCT.md 성능 예산)


@dataclass(frozen=True)
class ExpEntry:
    """그래프 한 줄. points = [(날짜, 레벨 + exp%/100 | None)] — 모든 사람의 날짜는 같다."""

    name: str
    level: int
    percent: int | None
    rank: int
    points: Sequence[tuple[date, float | None]] = ()
    face: bytes | None = None  # 캐릭터 PNG(300×300)
    tied: bool = False  # 공동 순위
    climbed: int = 0  # 기간 첫날보다 오른 순위. `leaderboard.service.climbs` 가 센다
    mine: bool = False
    challengers: bool = False  # 본서버와 섞어 볼 때 이름 옆에 "챌" 표시
    character: str = ""  # name 에 그릴 수 있는 글자가 없으면 대신 쓰는 캐릭터 이름


def render_progress_graph(
    entries: Sequence[ExpEntry],
    *,
    period: int,
    challengers: bool = False,
    stale: bool = False,
) -> bytes:
    """순위순 1~10명 → PNG 바이트. challengers·stale 은 제목 줄의 표시."""
    graph = Graph(entries, period=period, challengers=challengers, stale=stale)
    return graph.render().png()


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
        self.alone = count == 1 and entries[0].rank == 1  # 순위도 주황도 없다
        self.halves = count > _ONE_COLUMN
        self._per_column = -(-count // 2) if self.halves else count
        gaps = _GAP * (self._per_column - 1)
        self.row_h = _ROW_H.get(
            count, (_FULL_H - _HEAD - _AXIS - gaps) / self._per_column
        )
        self.height = round(_HEAD + _AXIS + self.row_h * self._per_column + gaps)
        self.row_w = (WIDTH - _PAD * 2 - _GAP) / 2 if self.halves else WIDTH - _PAD * 2

        self._known = [[(d, v) for d, v in e.points if v is not None] for e in entries]
        self._days = sorted({d for known in self._known for d, _ in known})
        self._gains = [k[-1][1] - k[0][1] if k else 0.0 for k in self._known]
        self.collecting = len(self._days) == 1  # 모두 하루뿐이라 그을 선이 없다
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
            _PAD + column * (self.row_w + _GAP),
            _HEAD + row * (self.row_h + _GAP),
        )

    def plot(self, i: int) -> tuple[float, float, float, float]:
        """선이 놓이는 칸 (왼쪽, 위, 오른쪽, 아래)."""
        x, y = self.corner(i)
        if self.halves:
            return x + 104, y + 38, x + self.row_w - 22, y + self.row_h - 8
        return 340, y + 10, 672, y + self.row_h - 10

    def _x(self, i: int, day: date) -> float:
        left, _, right, _ = self.plot(i)
        first, last = self._days[0], self._days[-1]
        return left + (right - left) * (day - first).days / (last - first).days

    def _ticks(self) -> list[date]:
        """날짜를 적을 날. 마지막 날부터 거꾸로, 붙은 날은 건너뛴다."""
        if len(self._days) < 2:
            return []
        gap = (self._days[-1] - self._days[0]).days / (2 if self.halves else 4)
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
        small, large = self._radii()
        apart = small + large + 4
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
                if not kept or math.dist(at, kept[-1]) >= small * 2 + 6:
                    kept.append(at)
        return kept

    def _radii(self) -> tuple[int, int]:
        """(레벨업 점, 끝점)의 반지름."""
        return (3, 5) if self.halves else (4, 7)

    # ── 움직이는 그림 ───────────────────────────────────────────────────────

    def picture(self, *, motion: bool) -> bytes:
        """선이 한 번 그려지고 멈추는 GIF. 오른 사람이 없거나 motion 을 끄면 다 그린 PNG 다."""
        done = self.render()
        if motion and self.rose:
            moving = self._moving(done.image, self.render(faint=True).image)
            if len(moving) <= _MOST_BYTES:
                return moving
        return done.png()

    def _moving(self, done: Image.Image, faint: Image.Image) -> bytes:
        done, faint = same_palette([done, faint])
        circle = round_mask(self._radii()[1] + 2)  # 끝점과 그 테두리
        size = circle.width // 2
        frames = [faint]
        for step in range(1, _STEPS):
            frame = faint.copy()
            part = 1 - (1 - step / _STEPS) ** 1.6  # 빠르게 나아가다 천천히 멈춘다
            for i, line in enumerate(self.lines):
                left, _, right, _ = self.plot(i)
                x = left + (right - left) * part
                if not line or x <= line[0][0]:
                    continue
                end, x = line[-1], min(x, line[-1][0])
                y = self.corner(i)[1]
                box = [round(v * SCALE) for v in (left - 12, y, x, y + self.row_h)]
                frame.paste(done.crop(box), box[:2])
                # 끝점이 선을 끌고 간다
                ex, ey, hx, hy = (round(v * SCALE) for v in (*end, x, _height(line, x)))
                dot = done.crop((ex - size, ey - size, ex + size, ey + size))
                frame.paste(dot, (hx - size, hy - size), circle)
            frames.append(frame)
        return save_once([*frames, done], [_FIRST_MS] + [_STEP_MS] * _STEPS)

    # ── 그리기 ──────────────────────────────────────────────────────────────

    def render(self, *, faint: bool = False) -> Canvas:
        """faint = 선만 흐리게. 글과 얼굴은 늘 같다."""
        c = Canvas(WIDTH, self.height)
        self._draw_title(c)
        for i in range(len(self.entries)):
            self._draw_tile(c, i)
            if self.lines[i]:
                self._draw_line(c, i, faint)
            (self._draw_half if self.halves else self._draw_row)(c, i)
        bottom = self.height - _AXIS + 8
        for i in {self._per_column - 1, len(self.entries) - 1}:  # 칸마다 맨 아래에
            for day in self._ticks():
                label = f"{day.month}/{day.day}"
                c.text(self._x(i, day), bottom, label, SIZE_SMALL, MUTED)
        if self.collecting:
            c.text(WIDTH / 2, bottom - 2, texts.GRAPH_FIRST_DAY, SIZE_BODY, TEXT)
        return c

    def _draw_title(self, c: Canvas) -> None:
        note = "" if self.collecting else texts.GRAPH_DAYS.format(days=self._length())
        title_row(c, texts.GRAPH_TITLE, challengers=self.challengers, note=note)
        right = corner_badge(c, texts.CARD_STALE) - 14 if self.stale else WIDTH - _PAD
        if any(self._level_ups):
            label = texts.GRAPH_LEVEL_UP
            c.text(right, 32, label, SIZE_SMALL, MUTED, anchor="rm")
            c.dot(right - c.width(label, SIZE_SMALL, False) - 12, 32, 4, TEXT)

    def _length(self) -> int:
        """기록이 기간보다 짧으면 실제로 그린 날 수."""
        start = min((d for e in self.entries for d, _ in e.points), default=None)
        if not self._days or self._days[0] == start:
            return self.period
        return min(self.period, (self._days[-1] - self._days[0]).days + 1)

    def _draw_tile(self, c: Canvas, i: int) -> None:
        x, y = self.corner(i)
        c.box(x, y, x + self.row_w, y + self.row_h, PX["radius-md"], TILE)
        top = self.plot(i)[1] - (0 if self.halves else 4)
        for day in self._ticks() if self.lines[i] else ():
            at = self._x(i, day)
            c.box(at - 0.5, top, at + 0.5, y + self.row_h - 6, 0, _mix(LINE, 0.5))

    def _draw_line(self, c: Canvas, i: int, faint: bool) -> None:
        line, width = self.lines[i], 3 if self.halves else 4
        if faint:
            c.curve(line, width, _mix(NEUTRAL, 0.45))
            return
        color = ACCENT if self._first(i) else TEXT
        small, large = self._radii()
        dots = [(x, y, small) for x, y in self._level_ups[i]]
        flat = len({y for _, y in line}) == 1
        c.curve(
            line,
            width,
            color,
            base=None if flat else self.corner(i)[1] + self.row_h - 1,
            shade=_mix(color, 0.18),
            dots=[*dots, (*line[-1], large)],
            rim=TILE,
        )

    def _first(self, i: int) -> bool:
        return self.entries[i].rank == 1 and not self.alone

    def _draw_row(self, c: Canvas, i: int) -> None:
        """한 줄에 한 명 — 순위, 얼굴, 이름과 오른 만큼, 첫날 레벨, (선), 지금 레벨."""
        entry, y = self.entries[i], self.corner(i)[1]
        middle, size = y + self.row_h / 2, min(64, round(self.row_h - 16))
        x = 44
        if not self.alone:
            self._draw_rank(c, i, 45, SIZE_TITLE)
            x = 66
        c.face(load_character(entry.face), x, middle - size / 2, size)
        x += size + 10
        gain = self._gains[i]
        risen = _shown(gain)  # 오르지 않았으면 비워 둔다
        name_y = middle - 13 if risen else middle
        _draw_name(c, entry, x, name_y, 280 - x, (SIZE_TITLE, SIZE_BODY))
        if risen:
            text = texts.GRAPH_GAIN.format(gain=gain)
            c.text(x, middle + 15, text, SIZE_BODY, TEXT, anchor="lm")
        known = self._known[i]
        if len(known) > 1:
            level, percent = _split(known[0][1])
            c.text(324, middle - 11, level, SIZE_BODY, MUTED, bold=True, anchor="rm")
            c.text(324, middle + 13, percent, SIZE_BODY, MUTED, anchor="rm")
        level = str(entry.level)
        c.text(690, middle - 12, level, SIZE_TITLE, NAME, bold=True, anchor="lm")
        if entry.percent is not None:
            percent = f"{entry.percent}%"
            c.text(690, middle + 14, percent, SIZE_BODY, MUTED, anchor="lm")
        self._draw_empty(c, i)

    def _draw_half(self, c: Canvas, i: int) -> None:
        """한 줄에 두 칸 — 윗줄에 이름과 지금 레벨, 그 아래에 선과 오른 만큼. 첫날 레벨은 뺀다."""
        entry, (x, y) = self.entries[i], self.corner(i)
        self._draw_rank(c, i, x + 21, SIZE_BODY)
        c.face(load_character(entry.face), x + 41, y + self.row_h / 2 - 26, 52)
        left, right = x + 103, x + self.row_w - 14
        if entry.percent is not None:
            percent = f"{entry.percent}%"
            c.text(right, y + 20, percent, SIZE_BODY, MUTED, anchor="rm")
            right -= c.width(percent, SIZE_BODY, False) + 4
        level = str(entry.level)
        c.text(right, y + 20, level, SIZE_BODY, NAME, bold=True, anchor="rm")
        right -= c.width(level, SIZE_BODY, True) + 8
        _draw_name(c, entry, left, y + 20, right - left, (SIZE_BODY,))
        if _shown(self._gains[i]):
            text = f"+{self._gains[i]:.2f}"
            at = self._gain_at(i, c.width(text, SIZE_BODY, False))
            c.text(*at, text, SIZE_BODY, TEXT, anchor="la")
        self._draw_empty(c, i)

    def _gain_at(self, i: int, width: float) -> tuple[float, float]:
        """오른 만큼을 적을 자리. 선이 오르니 왼쪽 위가 비지만, 처음에 치솟았으면 오른쪽 아래다."""
        left, top, right, bottom = self.plot(i)
        spots = (left, top - 1), (right - width - 12, bottom - 17)

        def touched(spot: tuple[float, float]) -> int:
            x, y = spot
            return sum(
                x - 4 <= px <= x + width + 4 and y - 2 <= py <= y + 24
                for a, b in pairwise(self.lines[i])
                for k in range(9)
                for px, py in [(p + (q - p) * k / 8 for p, q in zip(a, b, strict=True))]
            )

        return min(spots, key=touched)

    def _draw_rank(self, c: Canvas, i: int, x: float, size: int) -> None:
        """순위. 공동이면 위에 `공동`, 첫날보다 올랐으면 아래에 `▲2`. 내려간 것은 적지 않는다."""
        entry = self.entries[i]
        middle = self.corner(i)[1] + self.row_h / 2
        color = ACCENT if self._first(i) else MUTED
        if entry.tied:
            y = middle - 17
            c.text(x, y, "공동", SIZE_NOTE, color, bold=True, anchor="mm")
            middle += 7
        elif entry.climbed:
            text = f"▲{entry.climbed}"
            c.text(x, middle + 14, text, SIZE_NOTE, TEXT, bold=True, anchor="mm")
            middle -= 11
        c.text(x, middle, str(entry.rank), size, color, bold=True, anchor="mm")

    def _draw_empty(self, c: Canvas, i: int) -> None:
        if not self._known[i]:
            left, top, right, bottom = self.plot(i)
            at = (left + right) / 2, (top + bottom) / 2
            c.text(*at, texts.GRAPH_NO_POINTS, SIZE_BODY, MUTED, anchor="mm")


def _draw_name(
    c: Canvas, entry: ExpEntry, x: float, y: float, room: float, sizes: Sequence[int]
) -> None:
    """이름과 `챌`, `나`. 긴 이름은 작게, 그래도 넘치면 말줄임표."""
    pill = c.pill_width("나", SIZE_NOTE)
    room -= pill + 4 if entry.mine else 0
    mark = c.width("챌", SIZE_NOTE, True) + 5
    room -= mark if entry.challengers else 0
    name = c.printable(entry.name) or c.printable(entry.character)
    size = next((s for s in sizes if c.width(name, s, True) <= room), sizes[-1])
    name = c.fit(name, size, True, int(room))
    c.text(x, y, name, size, NAME, bold=True, anchor="lm")
    x += c.width(name, size, True)
    if entry.challengers:
        c.text(x + 5, y, "챌", SIZE_NOTE, CHALLENGERS, bold=True, anchor="lm")
        x += mark
    if entry.mine:
        top = y - SIZE_NOTE / 2 - PX["space-2"]
        c.pill(x + 4 + pill / 2, top, "나", SIZE_NOTE, DARK, NEUTRAL)


def _shown(gain: float) -> bool:
    """`+0.01` 부터 오른 것으로 본다."""
    return round(gain, 2) > 0


def _split(value: float) -> tuple[str, str]:
    """290.95 → ("290", "95%")."""
    level = math.floor(value + 1e-9)
    return str(level), exp_text(value - level)


def _height(line: Sequence[tuple[float, float]], x: float) -> float:
    """선이 x 를 지나는 y. x 는 선의 처음과 끝 사이다."""
    for (xa, ya), (xb, yb) in pairwise(line):
        if x <= xb:
            return ya + (yb - ya) * (x - xa) / (xb - xa)
    return line[-1][1]


def _mix(color: RGB, alpha: float) -> RGB:
    """`tile` 위에 얹은 옅은 색."""
    return tuple(
        round(a * alpha + b * (1 - alpha)) for a, b in zip(color, TILE, strict=True)
    )
