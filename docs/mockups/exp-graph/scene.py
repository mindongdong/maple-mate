"""한 사람 한 줄 그래프 (추천안 시안). 순위대로 한 줄씩, 줄마다 자기 레벨 선을 그린다.

render(people, *, period, t=1.0, mine=None, show_gain=True, badge=None) -> RGB 그림
    people  [(이름, 레벨, 퍼센트, [(날짜, 진행도|None)], 얼굴 PNG|None)] 순위순 1~10명
    t       0~1. 선을 왼쪽에서 오른쪽으로 어디까지 그릴지. 글자와 얼굴은 t 와 상관없이 늘 같다
    mine    내 줄 번호(0부터) 또는 이름
여러 장을 그릴 때는 scene = Scene(...); scene.frame(t) 가 빠르다(바탕을 한 번만 그린다).
"""

from __future__ import annotations

import math

from PIL import Image, ImageDraw

from maple_mate.bot import texts
from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_BG,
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
)  # fmt: skip
from maple_mate.bot.tokens import PX

PAD = PX["space-4"]
HEAD, AXIS = 54, 34  # 제목 줄, 날짜 줄
FULL_H = 496  # 데스크톱 첨부(550×350)를 꽉 채우는 높이
ROW_H = {1: 220, 2: 156, 3: 126}  # 네 명부터는 FULL_H 를 사람 수로 나눈다
GAP = PX["space-2"]
LOW = 0.25  # 조금이라도 오른 사람의 언덕이 칸에서 차지하는 최소 높이
AA = 2  # 선만 더 크게 그려 줄인다


def mix(top, bottom, alpha):
    return tuple(round(a * alpha + b * (1 - alpha)) for a, b in zip(top, bottom))


def segments(points):
    """None 에서 끊는다."""
    out = [[]]
    for p in points:
        if p is None:
            out.append([])
        else:
            out[-1].append(p)
    return [s for s in out if s]


def tick_dates(dates, gap):
    """오늘부터 거꾸로, gap 일 이상 떨어진 날짜만."""
    kept = [dates[-1]]
    for d in reversed(dates):
        if (kept[-1] - d).days >= gap:
            kept.append(d)
    return kept


def split_level(value):
    """290.95 → ('290', '95%'). 표시 레벨과 어긋나지 않게 % 는 99 에서 멈춘다."""
    level = math.floor(value + 1e-9)
    return str(level), f"{min(99, round((value - level) * 100))}%"


def rises(people):
    """첫날보다 몇 계단 올랐나. 첫날 기록이 모두 있을 때만 센다(없으면 전원 0)."""
    first = [p[3][0][1] if p[3] else None for p in people]
    if None in first:
        return [0] * len(people)
    return [max(0, sum(v > mine for v in first) - i) for i, mine in enumerate(first)]


def crossings(segment):
    """선이 정수 레벨을 넘은 자리 [(x, y, 레벨)]."""
    out = []
    for (xa, ya, a), (xb, yb, b) in zip(segment, segment[1:]):
        for level in range(math.floor(a) + 1, math.floor(b) + 1):
            f = (level - a) / (b - a)
            out.append((xa + (xb - xa) * f, ya + (yb - ya) * f, level))
    return out


def gain_of(points):
    """첫 기록에서 마지막 기록까지 오른 레벨. 기록이 없으면 None."""
    known = [v for _, v in points if v is not None]
    return known[-1] - known[0] if known else None


def dense(segment):
    """겹침을 볼 때 쓰는, 선 위의 촘촘한 점들."""
    for a, b in zip(segment, segment[1:]):
        for k in range(9):
            yield tuple(p + (q - p) * k / 8 for p, q in zip(a, b))
    if segment:
        yield segment[-1]


class Scene:
    """한 카드. 다섯 명까지는 한 줄에 한 명, 여섯 명부터는 한 줄에 두 칸(왼쪽 칸부터 채운다)."""

    def __init__(self, people, *, period, mine=None, show_gain=True, badge=None,
                 scale="hill", show_rise=True, line=TEXT, first=1, tied=(), chal=()):  # fmt: skip
        self.n = n = len(people)
        self.first, self.tied, self.chal = (
            first,
            tied,
            chal,
        )  # 첫 줄의 순위, 공동 순위인 줄, 챌린저스인 줄
        self.color, self.scale, self.show_gain = line, scale, show_gain
        self.cells = n > 5  # 두 칸 배치
        per_col = self.per_col = -(-n // 2) if self.cells else n
        self.row_h = ROW_H.get(
            n, (FULL_H - HEAD - AXIS - GAP * (per_col - 1)) / per_col
        )
        height = round(HEAD + AXIS + self.row_h * per_col + GAP * (per_col - 1))
        self.width = (WIDTH - PAD * 2 - GAP) / 2 if self.cells else WIDTH - PAD * 2
        c = self.c = Canvas(WIDTH, height)
        c.heading(
            PX["space-3"], "경험치 그래프", f"지난 {self._days(people, period)}일"
        )

        self.dates = [d for d, _ in people[0][3]]
        self.span = max(1, (self.dates[-1] - self.dates[0]).days) if self.dates else 1
        self.rises = rises(people) if show_rise and first == 1 else [0] * n
        self.gains = [gain_of(p[3]) for p in people]
        self.top = max([*(g or 0 for g in self.gains), 1e-9])

        self.rows, self.late = [], []
        for i, person in enumerate(people):
            self.rows.append(self._line(i, person[3]))
            is_mine = mine is not None and mine in (i, person[0])
            (self._static_cell if self.cells else self._static_row)(i, person, is_mine)
        self._corner(badge)
        for i in ([per_col - 1, n - 1] if self.cells else [0]) if self.dates else ():
            for d in self._ticks():  # 날짜는 칸마다 맨 아래에
                c.text(
                    self._x(i, d),
                    height - AXIS + 8,
                    f"{d.month}/{d.day}",
                    SIZE_SMALL,
                    MUTED,
                )

    def _rank(self, i):
        """공동이면 앞 줄과 같은 숫자."""
        while i in self.tied and i - 1 in self.tied:
            i -= 1
        return self.first + i

    def _days(self, people, period):
        """기록이 기간보다 짧은 서버는 실제로 그린 날 수를 적는다."""
        first = [
            min(d for d, v in p[3] if v is not None)
            for p in people
            if any(v is not None for _, v in p[3])
        ]
        days = (people[0][3][-1][0] - min(first)).days + 1 if first else period
        return (
            period if days >= period - 3 else days
        )  # 30일은 3일 간격이라 첫 점이 며칠 늦다

    # ── 자리 ────────────────────────────────────────────────────────────────
    def _at(self, i):
        """줄의 왼쪽 위."""
        col, row = divmod(i, self.per_col)
        return PAD + col * (self.width + GAP), HEAD + row * (self.row_h + GAP)

    def _plot(self, i):
        """선이 놓이는 칸 (왼쪽, 위, 오른쪽, 아래)."""
        x, y = self._at(i)
        if self.cells:
            return x + 102, y + 35, x + self.width - 20, y + self.row_h - 8
        return 340, y + 10, 672, y + self.row_h - 10

    def _x(self, i, day):
        left, _, right, _ = self._plot(i)
        return left + (right - left) * (day - self.dates[0]).days / self.span

    def _ticks(self):
        return tick_dates(self.dates, self.span / (2 if self.cells else 4))

    # ── 움직이지 않는 것 ────────────────────────────────────────────────────
    def _corner(self, badge):
        """제목 줄의 오른쪽: 표시 알약과 레벨업 점의 뜻."""
        c, right = self.c, WIDTH - PAD
        if badge:
            wide = c.pill_width(badge, SIZE_NOTE)
            c.pill(right - wide / 2, 11, badge, SIZE_NOTE, CHALLENGERS, BADGE_BG)
            right -= wide + PX["space-3"]
        if any(crossings(s) for row in self.rows for s in row):
            c.text(right, 18, "레벨업", SIZE_SMALL, MUTED, anchor="ra")
            c.dot(right - c.width("레벨업", SIZE_SMALL, False) - 12, 28, 4, TEXT)

    def _tile(self, i):
        c, (x, y) = self.c, self._at(i)
        c.box(x, y, x + self.width, y + self.row_h, PX["radius-md"], TILE)
        top = self._plot(i)[1] + (1 if self.cells else -4)
        for d in self._ticks() if self.dates else ():
            at = self._x(i, d)
            c.box(at - 0.5, top, at + 0.5, y + self.row_h - 6, 0, mix(LINE, TILE, 0.5))

    def _name(self, x, y, room, name, sizes, is_mine, chal=False):
        """이름과 `나` 알약. 긴 이름은 작게, 그래도 넘치면 말줄임표."""
        c = self.c
        pill = c.pill_width("나", SIZE_NOTE)
        room -= pill + 4 if is_mine else 0
        room -= 22 if chal else 0
        fits = [s for s in sizes if c.width(c.printable(name), s, True) <= room]
        size = fits[0] if fits else sizes[-1]
        text = c.fit(name, size, True, int(room))
        c.text(x, y, text, size, NAME, bold=True, anchor="lm")
        if chal:  # 본서버와 섞어 보는 `내 캐릭터 레벨`에서만
            c.text(
                x + c.width(text, size, True) + 5,
                y,
                "챌",
                SIZE_NOTE,
                CHALLENGERS,
                bold=True,
                anchor="lm",
            )
        if is_mine:
            x += c.width(text, size, True) + 4 + pill / 2
            c.pill(x, y - (SIZE_NOTE + 16) / 2, "나", SIZE_NOTE, DARK, NEUTRAL)

    def _static_row(self, i, person, is_mine):
        name, level, percent, points, face = person
        c, y = self.c, self._at(i)[1]
        mid, size = y + self.row_h / 2, min(64, round(self.row_h - 16))
        self._tile(i)
        x = 44
        if self.n > 1:  # 혼자면 순위도 주황도 없다
            up = 0 if i in self.tied else self.rises[i]
            color = ACCENT if self._rank(i) == 1 else MUTED
            if i in self.tied:
                c.text(44, mid - 18, "공동", SIZE_NOTE, color, bold=True, anchor="mm")
            c.text(
                44,
                mid + 6 if i in self.tied else mid - 11 if up else mid,
                str(self._rank(i)),
                SIZE_TITLE,
                color,
                bold=True,
                anchor="mm",
            )
            if up:  # 순위가 오른 사람만. 내려간 것은 적지 않는다(놀리지 않기)
                c.text(44, mid + 15, f"▲{up}", SIZE_NOTE, TEXT, bold=True, anchor="mm")
            x = 64
        c.face(load_character(face), x, mid - size / 2, size)
        x += size + 10
        gain = self.gains[i] if self.show_gain else None
        name_y = mid if gain is None or round(gain, 2) <= 0 else mid - 13
        self._name(
            x,
            name_y,
            280 - x,
            name,
            (SIZE_TITLE, SIZE_BODY, SIZE_SMALL),
            is_mine,
            i in self.chal,
        )
        if gain is not None:
            flat = round(gain, 2) <= 0
            if not flat:  # 오르지 않았으면 비워 둔다(레벨 카드와 같게)
                c.text(x, mid + 15, f"+{gain:.2f}레벨", SIZE_SMALL, TEXT, anchor="lm")
        c.text(690, mid - 12, str(level), SIZE_TITLE, NAME, bold=True, anchor="lm")
        if percent is not None:
            c.text(690, mid + 14, f"{percent}%", SIZE_SMALL, MUTED, anchor="lm")
        first = next((v for _, v in points if v is not None), None)
        if first is None:
            self._no_points(i)
        else:
            whole, part = split_level(first)
            c.text(324, mid - 11, whole, SIZE_BODY, MUTED, bold=True, anchor="rm")
            c.text(324, mid + 13, part, SIZE_SMALL, MUTED, anchor="rm")

    def _static_cell(self, i, person, is_mine):
        name, level, percent, points, face = person
        c, (x, y) = self.c, self._at(i)
        self._tile(i)
        mid, color = y + self.row_h / 2, ACCENT if self._rank(i) == 1 else MUTED
        up = 0 if i in self.tied else self.rises[i]
        if i in self.tied:
            c.text(x + 20, mid - 16, "공동", SIZE_NOTE, color, bold=True, anchor="mm")
        c.text(
            x + 20,
            mid + 6 if i in self.tied else mid - 10 if up else mid,
            str(self._rank(i)),
            SIZE_BODY,
            color,
            bold=True,
            anchor="mm",
        )
        if up:
            c.text(x + 20, mid + 13, f"▲{up}", SIZE_NOTE, TEXT, bold=True, anchor="mm")
        c.face(load_character(face), x + 38, mid - 26, 52)
        left, right = x + 100, x + self.width - 14
        end = right
        if percent is not None:
            c.text(right, y + 21, f"{percent}%", SIZE_NOTE, MUTED, anchor="rm")
            right -= c.width(f"{percent}%", SIZE_NOTE, False) + 4
        c.text(right, y + 20, str(level), SIZE_BODY, NAME, bold=True, anchor="rm")
        right -= c.width(str(level), SIZE_BODY, True) + 8
        self._name(
            left,
            y + 20,
            right - left,
            name,
            (SIZE_BODY, SIZE_SMALL),
            is_mine,
            i in self.chal,
        )
        first = next((v for _, v in points if v is not None), None)
        if first is None:
            self._no_points(i)
            return
        # 선의 눈금을 알려 주는 한마디: 오른 양, 또는 시작 레벨
        gain = self.gains[i]
        flat = round(gain, 2) <= 0
        note = (
            ("" if flat else f"+{gain:.2f}")
            if self.show_gain
            else " ".join(split_level(first))
        )
        color = TEXT if self.show_gain and not flat else MUTED
        wide, top = c.width(note, SIZE_NOTE, False) + 6, self._plot(i)[1] + 1
        # 선은 내려가지 않으니 왼쪽 위가 비어 있다. 처음부터 치솟았으면 오른쪽 아래에 적는다
        clash = any(
            py < top + 22 and px < left + wide
            for s in self.rows[i]
            for px, py, _ in dense(s)
        )
        if clash:  # 언덕 위에 얹히므로 선을 그린 뒤에 쓴다
            self.late.append((end - 14, y + self.row_h - 8, note, color))
        else:
            c.text(left, top, note, SIZE_NOTE, color, anchor="la")

    def _no_points(self, i):
        left, top, right, bottom = self._plot(i)
        at = (left + right) / 2, (top + bottom) / 2
        self.c.text(*at, texts.ME_LEVEL_NO_POINTS, SIZE_SMALL, MUTED, anchor="mm")

    # ── 선 ─────────────────────────────────────────────────────────────────
    def _line(self, i, points):
        """줄 하나의 점들 (x, y, 진행도).

        줄 안은 고른 눈금이다. 줄끼리는 많이 오른 사람의 언덕이 늘 더 높지만 비례하지는 않는다.
        조금이라도 오르면 칸의 LOW 만큼은 올라간다. 한 사람이 크게 올라도 남의 선이 눕지 않는다.
        """
        _, top, _, floor = self._plot(i)
        known = [v for _, v in points if v is not None]
        if not known:
            return []
        gain, low = max(known) - min(known), min(known)
        part = min(1.0, gain / self.top)
        share = {"hill": LOW + (1 - LOW) * math.sqrt(part), "same": part, "own": 1.0}[
            self.scale
        ]
        per = (floor - top) * share / gain if gain > 1e-9 else 0
        if self.n == 1 and not per:
            floor = (floor + top) / 2  # 혼자이고 그대로면 가운데에
        # 빠진 날은 앞뒤를 잇는다. 쌓이는 값이라 그 사이에 있다
        return [
            [
                (self._x(i, d), floor - (v - low) * per, v)
                for d, v in points
                if v is not None
            ]
        ]

    def moved(self):
        """사람마다 선이 위로 움직인 픽셀(카드 좌표)."""
        return [round(max(ys) - min(ys), 1) if (ys := [p[1] for s in row for p in s]) else 0
                for row in self.rows]  # fmt: skip

    def frame(self, t=1.0, ghost=False):
        """ghost = 아직 그리지 않은 선을 흐리게 미리 깐다(움직임을 끈 사람도 첫 장에서 전체를 본다)."""
        image = self.c.image.copy()
        for i in range(self.n):
            if ghost:
                self._ghost(image, i)
            self._paint(image, i, max(0.0, min(1.0, t)))
        draw = ImageDraw.Draw(image)
        for x, y, note, color in self.late:
            font = self.c.font(SIZE_NOTE, False)
            draw.text((x * SCALE, y * SCALE), note, font=font, fill=color, anchor="rs")
        return image

    def _ghost(self, image, i):
        draw = ImageDraw.Draw(image)
        for segment in self.rows[i]:
            if len(segment) > 1:
                draw.line(
                    [(x * SCALE, y * SCALE) for x, y, _ in segment],
                    fill=mix(NEUTRAL, TILE, 0.45),
                    width=3 * SCALE,
                    joint="curve",
                )

    def _paint(self, image, i, t):
        color = ACCENT if self._rank(i) == 1 and self.n > 1 else self.color
        left, _, right, _ = self._plot(i)
        cut = left + (right - left) * t
        y = self._at(i)[1]
        box = tuple(
            round(v * SCALE) for v in (left - 12, y, right + 12, y + self.row_h)
        )
        k = SCALE * AA
        part = image.crop(box)
        big = part.resize((part.width * AA, part.height * AA), Image.Resampling.NEAREST)
        draw = ImageDraw.Draw(big)
        ox, oy = box[0] / SCALE, box[1] / SCALE

        def at(x, py):
            return (x - ox) * k, (py - oy) * k

        def dot(x, py, r, fill):
            cx, cy = at(x, py)
            draw.ellipse([cx - r * k, cy - r * k, cx + r * k, cy + r * k], fill=fill)

        width, small, large = (3, 3, 5) if self.cells else (4, 4, 7)
        base = y + self.row_h - 1
        paths = []
        for segment in self.rows[i]:
            path = [(x, py) for x, py, _ in segment if x <= cut + 1e-6]
            for a, b in zip(segment, segment[1:]):
                if a[0] < cut < b[0] - 1e-6:
                    path.append(
                        (cut, a[1] + (b[1] - a[1]) * (cut - a[0]) / (b[0] - a[0]))
                    )
            if path:
                paths.append(path)
        if not paths:
            return
        for path in paths:
            if len(path) > 1 and self.gains[i] > 1e-9:  # 그대로면 언덕이 없다
                area = [
                    at(path[0][0], base),
                    *(at(*p) for p in path),
                    at(path[-1][0], base),
                ]
                draw.polygon(area, fill=mix(color, TILE, 0.18))
        for path in paths:
            if len(path) > 1:
                draw.line(
                    [at(*p) for p in path], fill=color, width=width * k, joint="curve"
                )
            for p in (path[0], path[-1]):
                dot(*p, width / 2, color)
        for segment in self.rows[i]:
            for x, py, _ in crossings(segment):
                if x <= cut:
                    dot(x, py, small + 2, TILE)
                    dot(x, py, small, color)
        dot(*paths[-1][-1], large + 2, TILE)
        dot(*paths[-1][-1], large, color)
        image.paste(big.resize(part.size, Image.Resampling.LANCZOS), box[:2])


def render(people, *, period, t=1.0, mine=None, show_gain=True, badge=None):
    return Scene(
        people, period=period, mine=mine, show_gain=show_gain, badge=badge
    ).frame(t)
