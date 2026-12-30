# ruff: noqa  (시안을 그린 코드 그대로다)
"""스케줄러 시안: 홈, 상세, 다 끝낸 날. 레포의 Canvas 와 kit 만 쓴다."""

import sys, time, statistics
from dataclasses import dataclass
from datetime import date
from pathlib import Path

sys.path[:0] = ["docs/mockups/visual-refresh/code"]
from kit import *
from maple_mate.bot.scheduler_home_card import render_scheduler_home
from maple_mate.bot.scheduler_detail_card import render_scheduler_detail, Section
from maple_mate.scheduler.service import HomeRow

D = OUT / "스케줄러"
DAY = "12월 28일 월요일"
S2, S3, S4 = 8, 16, 24
LOOKS = ("archer", "warrior", "arc", "pirate")  # 환호 표정(E09)이 있는 그림


@dataclass(frozen=True)
class R:
    name: str
    today: int = 0
    later: int = 0
    done: int = 0
    look: str | None = "archer"

    @property
    def left(s):
        return s.today + s.later

    @property
    def word(s):
        return (
            f"{s.today}개 남음"
            if s.today
            else ("오늘은 끝" if s.later else "다 끝냈어요")
        )

    def pic(s):
        return None if s.look is None else pose(s.look, "E02" if s.today else "E09")


def bar(c, x1, x2, y, r):
    """진행 막대: 지금과 같다. 등록한 것 전체에서 끝낸 몫."""
    c.box(x1, y, x2, y + 10, 5, LINE)
    if r.done:
        c.box(
            x1, y, x1 + max(10, (x2 - x1) * r.done / (r.done + r.left)), y + 10, 5, TEXT
        )


def headline(c, today, later, title="오늘의 스케줄러", day=DAY):
    """머리: 왼쪽 제목과 날짜, 오른쪽 오늘까지 남은 수(카드에서 가장 큰 글자)와 주간·월간."""
    c.text(S4, 22, title, SIZE_TITLE, NAME, bold=True, anchor="la")
    c.text(S4, 56, day, SIZE_BODY, MUTED, anchor="la")
    c.text(
        WIDTH - S4,
        18,
        f"{today}개 남음" if today else "오늘은 끝",
        SIZE_VALUE,
        ACCENT if today else NAME,
        bold=True,
        anchor="ra",
    )
    if later:
        c.text(WIDTH - S4, 64, f"주간·월간 {later}개", SIZE_BODY, MUTED, anchor="ra")


def wide(c, r, y, nw):
    H = 88
    c.box(S4, y, WIDTH - S4, y + H, 12, TILE)
    c.face(r.pic(), S4 + S3, y + 12, 64)
    x, right = S4 + S3 * 2 + 64, WIDTH - S4 - S3
    c.text(
        right,
        y + 12,
        r.word,
        SIZE_NAME,
        NAME if r.today else MUTED,
        bold=True,
        anchor="ra",
    )
    c.text(
        x,
        y + 12,
        c.fit(
            r.name, SIZE_NAME, True, right - x - c.width(r.word, SIZE_NAME, True) - S3
        ),
        SIZE_NAME,
        NAME,
        bold=True,
        anchor="la",
    )
    if nw:
        c.text(right, y + 53, sub(r), SIZE_BODY, MUTED, anchor="ra")
    bar(c, x, right - (nw + S3 if nw else 0), y + 59, r)


def sub(r):
    return f"주간·월간 {r.later}개" if r.later else ""


def half(c, r, x, y, w, nw):
    H = 76
    c.box(x, y, x + w, y + H, 12, TILE)
    c.face(r.pic(), x + S2, y + 10, 56)
    l, right = x + S2 * 2 + 56, x + w - S3 + 4
    c.text(
        right,
        y + 10,
        r.word,
        SIZE_TITLE,
        NAME if r.today else MUTED,
        bold=True,
        anchor="ra",
    )
    c.text(
        l,
        y + 10,
        c.fit(
            r.name, SIZE_TITLE, True, right - l - c.width(r.word, SIZE_TITLE, True) - 12
        ),
        SIZE_TITLE,
        NAME,
        bold=True,
        anchor="la",
    )
    if nw:
        c.text(right, y + 45, sub(r), SIZE_BODY, MUTED, anchor="ra")
    bar(c, l, right - (nw + 12 if nw else 0), y + 51, r)


def done_strip(c, rows, y):
    """다 끝낸 캐릭터: 칸 없이 얼굴 한 줄. 셋까지는 이름도."""
    F = 44
    label = f"다 끝낸 캐릭터 {len(rows)}"
    c.text(S4, y + F / 2, label, SIZE_BODY, MUTED, anchor="lm")
    x = S4 + c.width(label, SIZE_BODY, False) + S3
    end = WIDTH - S4
    if len(rows) <= 3:
        room = (end - x - (len(rows) - 1) * S3) / len(rows) - F - 10
        for r in rows:
            c.face(r.pic(), x, y, F)
            n = c.fit(r.name, SIZE_BODY, False, room)
            c.text(x + F + 10, y + F / 2, n, SIZE_BODY, TEXT, anchor="lm")
            x += F + 10 + c.width(n, SIZE_BODY, False) + S3
        return
    fit = int((end - x + S2) // (F + S2))
    show = rows if len(rows) <= fit else rows[: fit - 1]
    for r in show:
        c.face(r.pic(), x, y, F)
        x += F + S2
    if len(show) < len(rows):
        c.text(
            x + 2, y + F / 2, f"+{len(rows) - len(show)}", SIZE_BODY, MUTED, anchor="lm"
        )


def home(rows, badge=None):
    work = sorted((r for r in rows if r.left), key=lambda r: (-r.today, -r.later))
    done = [r for r in rows if not r.left]
    TOP = 104
    two = len(work) > 4
    H = 76 if two else 88
    lines = -(-len(work) // 2) if two else len(work)
    h = (
        TOP
        + lines * (H + S2)
        - S2
        + (S3 + 44 if done else 0)
        + S4
        - (4 if done else 0)
        + (40 if badge else 0)
    )
    c = Canvas(WIDTH, h)
    headline(c, sum(r.today for r in work), sum(r.later for r in work))
    nw = max(c.width(sub(r), SIZE_BODY, False) for r in work)
    if two:
        w = (WIDTH - S4 * 2 - S2) / 2
        for i, r in enumerate(work):
            half(c, r, S4 + i % 2 * (w + S2), TOP + i // 2 * (H + S2), w, nw)
    else:
        for i, r in enumerate(work):
            wide(c, r, TOP + i * (H + S2), nw)
    if done:
        done_strip(c, done, TOP + lines * (H + S2) - S2 + S3 - 2)
    if badge:
        c.badge(badge)
    return c


# ── 상세 = 1명의 홈 ──
IW = (WIDTH - S4 * 2 - S2) / 2
IH = 48


def item(c, name, extra, when, x, y, strong):
    c.box(x, y, x + IW, y + IH, 12, TILE)
    m = y + IH / 2
    l, r = x + S3, x + IW - S3
    if when:
        c.text(r, m, when, SIZE_BODY, MUTED, anchor="rm")
        r -= c.width(when, SIZE_BODY, False) + 12
    size = SIZE_TITLE if strong else SIZE_BODY
    ew = c.width(" " + extra, SIZE_BODY, False) if extra else 0
    n = c.fit(name, size, strong, r - l - ew)
    c.text(l, m, n, size, NAME if strong else TEXT, bold=strong, anchor="lm")
    if extra:
        c.text(
            l + c.width(n, size, strong) + 7,
            m + (1 if strong else 0),
            extra,
            SIZE_BODY,
            MUTED,
            anchor="lm",
        )


def detail(r, info, today, later, badge=None):
    """today = [(이름, 덧붙는 값)], later = [(이름, 덧붙는 값, 언제까지)]"""
    HEAD = 168
    blk = lambda n: 38 + (-(-n // 2)) * (IH + S2) - S2
    hs = [blk(len(x)) for x in (today, later) if x]
    c = Canvas(
        WIDTH,
        HEAD
        + S4
        + sum(hs)
        + 20 * (len(hs) - 1)
        + (20 + SIZE_BODY if r.done else 0)
        + S4
        + (32 if badge else 0),
    )
    img = r.pic()
    c.character(img, 88, HEAD - 1, zoom=2 if img else 1.6, half=34, height=80)
    c.box(S4, HEAD - 1, WIDTH - S4, HEAD + 2, 1, LINE)
    x, right = 168, WIDTH - S4
    c.text(x, 30, f"오늘의 스케줄러 · {DAY}", SIZE_BODY, MUTED, anchor="la")
    c.text(
        right,
        56,
        r.word,
        SIZE_VALUE,
        ACCENT if r.today else NAME,
        bold=True,
        anchor="ra",
    )
    c.text(
        x,
        61,
        c.fit(
            r.name, SIZE_NAME, True, right - x - c.width(r.word, SIZE_VALUE, True) - S3
        ),
        SIZE_NAME,
        NAME,
        bold=True,
        anchor="la",
    )
    c.text(x, 98, info, SIZE_BODY, MUTED, anchor="la")
    bar(c, x, right, 134, r)
    y = HEAD + S4
    if today:
        c.text(S4, y, "오늘까지", SIZE_TITLE, NAME, bold=True, anchor="la")
        for i, (n, e) in enumerate(today):
            item(c, n, e, "", S4 + i % 2 * (IW + S2), y + 38 + i // 2 * (IH + S2), True)
        y += blk(len(today)) + 20
    if later:
        c.text(S4, y + 3, f"주간·월간 {len(later)}개", SIZE_BODY, MUTED, anchor="la")
        for i, (n, e, w) in enumerate(later):
            item(c, n, e, w, S4 + i % 2 * (IW + S2), y + 38 + i // 2 * (IH + S2), False)
        y += blk(len(later)) + 20
    if r.done:
        c.text(S4, y, f"완료 {r.done}개", SIZE_BODY, MUTED, anchor="la")
    if badge:
        c.badge(badge)
    return c


# ── 다 끝낸 날 ──
def plan(n):
    """인원 → (배율, 줄마다의 수, 줄 높이, 이름)"""
    if n <= 3:
        return 3, [n], 264, True
    if n == 4:
        return 2.5, [4], 224, True
    if n <= 10:
        rows = [n] if n == 5 else [-(-n // 2), n // 2]
        return 2, rows, 168, True
    if n <= 16:
        return 1.5, [-(-n // 2), n // 2], 136, False
    a = -(-n // 3)
    b = -(-(n - a) // 2)
    return 1.5, [a, b, n - a - b], 136, False


def all_done(rows, badge=None):
    """배경 한 장과 캐릭터를 놓을 자리들. 글자는 배경에만 있다."""
    n = len(rows)
    ext = 32 if badge else 0
    total = sum(r.done for r in rows)
    if n == 1:
        r = rows[0]
        c = Canvas(WIDTH, 300 + ext)
        x = 300
        c.text(x, 66, f"오늘의 스케줄러 · {DAY}", SIZE_BODY, MUTED, anchor="la")
        c.text(x, 100, "다 끝냈어요", SIZE_MOMENT, ACCENT, bold=True, anchor="la")
        c.text(
            x,
            180,
            c.fit(r.name, SIZE_NAME, True, WIDTH - x - S4),
            SIZE_NAME,
            NAME,
            bold=True,
            anchor="la",
        )
        c.text(x, 220, f"완료 {r.done}개", SIZE_BODY, MUTED, anchor="la")
        c.box(S4, 276, WIDTH - S4, 279, 1, LINE)
        spots = [(160, 277, 3, 36, 80)]
    else:
        zoom, per, rh, named = plan(n)
        TOP = 108 if n <= 5 else 92
        lab = 0 if not named else (74 if n <= 4 else 36)
        c = Canvas(
            WIDTH,
            TOP
            + len(per) * (rh + lab)
            + (S4 if not named else 4 if n > 5 else 6)
            + ext,
        )
        c.text(S4, 24, "다 끝냈어요", SIZE_MOMENT, ACCENT, bold=True, anchor="la")
        c.text(WIDTH - S4, 30, "오늘의 스케줄러", SIZE_BODY, MUTED, anchor="ra")
        c.text(WIDTH - S4, 58, f"{DAY} · 완료 {total}개", SIZE_BODY, MUTED, anchor="ra")
        spots = []
        w0 = (WIDTH - S4 * 2) / max(per)
        i = 0
        for k, m in enumerate(per):
            floor = TOP + k * (rh + lab) + rh
            c.box(S4, floor - 1, WIDTH - S4, floor + 2, 1, LINE)
            left = (WIDTH - w0 * m) / 2
            for j in range(m):
                r = rows[i]
                cx = left + w0 * (j + 0.5)
                spots.append(
                    (
                        cx,
                        floor,
                        zoom,
                        min(44, int(w0 / 2 / zoom) + (6 if not named else 0)),
                        int((rh - 6) / zoom),
                    )
                )
                if named:
                    big = n <= 4
                    c.text(
                        cx,
                        floor + (12 if big else 9),
                        c.fit(r.name, SIZE_TITLE if big else SIZE_BODY, True, w0 - 10),
                        SIZE_TITLE if big else SIZE_BODY,
                        NAME,
                        bold=True,
                    )
                    if big:
                        c.text(cx, floor + 44, f"완료 {r.done}개", SIZE_BODY, MUTED)
                i += 1
    if badge:
        c.badge(badge)
    imgs = [r.pic() for r in rows]

    def frame(t=None):
        f = Canvas.__new__(Canvas)
        f.image = c.image.copy()
        from PIL import ImageDraw

        f.draw = ImageDraw.Draw(f.image)
        f._fonts = c._fonts
        N = len(spots)
        lag = 0 if N == 1 else 0.5 / (N - 1)
        for i, (cx, y, z, half, hh) in enumerate(spots):
            up = (
                0
                if t is None
                else hop(
                    (t - i * lag) / (0.5 if N > 1 else 1),
                    {3: 20, 2.5: 18, 2: 9, 1.5: 8}[z],
                )
            )
            if imgs[i] is None:
                f._silhouette(cx, y - up, z * 0.8)
            else:
                f.character(imgs[i], cx, y - round(up), zoom=z, half=half, height=hh)
        return f

    return frame


def palette(q):
    """토큰 색 + 그림에서 고른 색. 바탕색과 아주 가까운 색은 뺀다(Pillow 가 바탕을 그 색으로 바꿔 물든다)."""
    p = q.getpalette()[:600]
    tok = list(COLOR.values())
    more = [tuple(p[i : i + 3]) for i in range(0, len(p), 3)]
    more = [
        m
        for m in more
        if all(max(abs(a - b) for a, b in zip(m, t)) > 8 for t in (PANEL, TILE, LINE))
    ]
    pal = Image.new("P", (1, 1))
    pal.putpalette([v for c in tok + more for v in c][:720])
    return pal


def fast_png(image):
    import io

    out = io.BytesIO()
    pal = palette(image.resize((image.width // 2, image.height // 2), 0).quantize(200))
    image.quantize(palette=pal, dither=Image.Dither.NONE).save(
        out, "PNG", compress_level=6
    )
    return out.getvalue()


def once(frames, ms, path):
    """kit.gif_once 와 같은 일. 토큰 색을 먼저 넣어 바탕이 물들지 않고, 안 바뀐 점은 투명으로 남겨 작다."""
    w, h = frames[0].size
    half = Image.new("RGB", (w // 2, h // 2 * 2))
    half.paste(frames[0].resize((w // 2, h // 2), 0))
    half.paste(frames[len(frames) // 2].resize((w // 2, h // 2), 0), (0, h // 2))
    pal = palette(half.quantize(200))
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q[0].save(
        path,
        "GIF",
        save_all=True,
        append_images=q[1:],
        duration=[ms] * (len(q) - 1) + [600000],
        loop=0,
        optimize=True,
    )
    print(
        Path(path).name,
        Path(path).stat().st_size // 1024,
        "KB",
        len(q),
        "장",
        [v // 2 for v in frames[0].size],
        f"움직임 {ms * (len(q) - 1) / 1000:.2f}초",
    )


def done_gif(rows, path, n=None):
    n = n or (9 if len(rows) == 1 else 7 if len(rows) > 10 else 13)
    fr = all_done(rows)
    fs = [fr(i / (n - 1)).image for i in range(n)]
    once(fs, 60 if len(rows) == 1 else 80 if n > 9 else 110, path)
    return fs


def med(f, k=3):
    ts = []
    for _ in range(k):
        t = time.time()
        f()
        ts.append(time.time() - t)
    return statistics.median(ts)


def save(c, name):
    b = fast_png(c.image)
    (D / name).write_bytes(b)
    print(name, len(b) // 1024, "KB", [v // 2 for v in c.image.size])


# ── 지금 코드로 같은 값 ──
def before_home(rows, name, badge=None):
    hr = []
    faces = {}
    for r in rows:
        w = min(r.later, max(1, round(r.later * 0.3))) if r.later else 0
        hr.append(
            HomeRow(
                r.name,
                r.name,
                tuple(
                    (b, v)
                    for b, v in (("일일", r.today), ("주간", w), ("보스", r.later - w))
                    if v
                ),
                r.done,
            )
        )
        faces[r.name] = (
            None
            if r.look is None
            else (CH / f"{r.look}_A00_{'E02' if r.left else 'E09'}.png").read_bytes()
        )
    hr.sort(key=lambda r: -r.count)
    (D / name).write_bytes(
        render_scheduler_home(hr, faces, date(2026, 12, 28), badge=badge)
    )
