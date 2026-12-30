# ruff: noqa  (시안을 그린 코드 그대로다)
"""소식 카드 시안. kit.py 의 부품에 소식에만 쓰는 부품을 더한다.
실행: python news_cards.py [파일 이름 일부 …]"""

import statistics, sys, time

sys.path.insert(0, "docs/mockups/visual-refresh/code")
import kit
from kit import *

GOLD, GREEN, RED = COLOR["starforce"], COLOR["potential"], COLOR["destroy"]
UNIQUE, LEGEND = COLOR["grade-unique"], COLOR["grade-legendary"]
BADGE, BADGE_BG = COLOR["badge"], COLOR["badge-bg"]
OFF = (66, 69, 76)
P = {f[0]: f for f in FRIENDS}
ONLY = sys.argv[1:]


# ── 공통 ─────────────────────────────────────────────────────────────────
def copy(base):
    c = Canvas(1, 1)
    c.image = base.image.copy()
    c.draw = ImageDraw.Draw(c.image)
    c._fonts = base._fonts
    return c


from PIL import ImageDraw


def corner(c, text):
    """오른쪽 위 표시(챌린저스)"""
    if text:
        c.pill(
            WIDTH - 24 - c.pill_width(text, SIZE_BODY) / 2,
            16,
            text,
            SIZE_BODY,
            BADGE,
            BADGE_BG,
        )


def body(c, im, cx, floor, zoom, up=0, foot=None, half=60, room=78):
    top = int((floor - up - 4) / zoom)
    c.character(
        im, cx, floor - up, zoom=zoom, half=half, height=min(room, top), bottom=foot
    )


def feet(ims):
    return max((foot_y(i, 44) for i in ims if i), default=None) if any(ims) else None


FIXED = (
    PANEL,
    LINE,
    NAME,
    TEXT,
    MUTED,
    ACCENT,
    NEUTRAL,
    DARK,
    TILE,
    STAND,
    GOLD,
    GREEN,
    RED,
    UNIQUE,
    OFF,
    BADGE,
    BADGE_BG,
)


def gif_exact(frames, ms, path, hold=600000):
    """kit.gif_once 와 같되 카드의 색(바탕, 글자, 주황)을 팔레트에 그대로 넣는다. kit 것은 바탕이 보랏빛으로 밀린다."""
    w, h = frames[0].size
    strip = Image.new("RGB", (w // 3, h // 3 * len(frames)))
    for i, f in enumerate(frames):
        strip.paste(f.resize((w // 3, h // 3), Image.NEAREST), (0, i * (h // 3)))
    colors = strip.quantize(255 - len(FIXED), dither=Image.Dither.NONE).getpalette()[
        : 3 * (255 - len(FIXED))
    ]
    # 고정색과 아주 가까운 색은 고정색으로 바꿔 자리를 뺏기지 않게 한다
    near = lambda t: next(
        (f for f in FIXED if max(abs(a - b) for a, b in zip(t, f)) <= 4), t
    )
    colors = [
        v for i in range(0, len(colors), 3) for v in near(tuple(colors[i : i + 3]))
    ]
    pal = Image.new("P", (1, 1))
    flat = [v for f in FIXED for v in f] + colors
    pal.putpalette(flat + [0] * (768 - len(flat)))
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q[0].save(
        path,
        "GIF",
        save_all=True,
        append_images=q[1:],
        duration=list(ms) + [hold],
        loop=0,
        optimize=False,
    )


def save(name, frames, ms=None):
    """frames 를 만드는 함수를 세 번 재고 저장한다. ms 가 있으면 GIF, 없으면 PNG"""
    if ONLY and not any(o in name for o in ONLY):
        return
    p = OUT / name
    T = []
    for _ in range(3):
        t = time.time()
        f = frames()
        if ms is None:
            p.write_bytes(f.png())
        else:
            assert len(ms) == len(f) - 1, (len(ms), len(f))
            gif_exact(f, ms, p)
        T.append(time.time() - t)
    n = 1 if ms is None else len(f)
    w = (f.image if ms is None else f[0]).size
    move = "" if ms is None else f" 움직임 {sum(ms) / 1000:.2f}초"
    print(
        f"{name} | {w[0] // 2}×{w[1] // 2} | {p.stat().st_size // 1024}KB | {n}장 | {statistics.median(T):.2f}초{move}",
        flush=True,
    )


# ── 두 사람 소식 ──────────────────────────────────────────────────────────
BX, AX = 170, 610  # 뒤처진 사람, 앞선 사람
FLOOR = 284
ROOM = 300
BAR = 240


def percent(a, b):
    """둘의 % 가 같으면 소수 둘째 자리까지"""
    pa, pb = ((v - int(v)) * 100 for v in (a, b))
    if int(a) == int(b) and int(pa) == int(pb):
        return f"{pa:.2f}%", f"{pb:.2f}%"
    return f"{int(pa + 1e-6)}%", f"{int(pb + 1e-6)}%"


def race_base(behind, ahead, kind, badge=None, note=""):
    """behind, ahead = dict(nick,char,rank,level 또는 power). kind = 레벨 | 전투력"""
    H = FLOOR + (162 if kind == "레벨" else 138)
    c = Canvas(WIDTH, H)
    heading(c, f"{kind} · {note}" if note else kind)
    corner(c, badge)
    c.box(24, FLOOR - 1, WIDTH - 24, FLOOR + 2, 1, LINE)
    pc = percent(behind["level"], ahead["level"]) if kind == "레벨" else None
    for i, (p, x) in enumerate(((behind, BX), (ahead, AX))):
        win = i == 1
        person(
            c,
            x,
            FLOOR + 14,
            p["nick"],
            f"{p['rank']}위 · {p['char']}",
            ROOM,
            accent=win,
        )
        y = FLOOR + 80
        if kind == "레벨":
            v = p["level"]
            l = x - BAR / 2
            r = x + BAR / 2
            c.text(l, y, f"Lv.{int(v)}", SIZE_VALUE, NAME, bold=True, anchor="la")
            c.text(
                r,
                y + SIZE_VALUE - SIZE_TITLE - 1,
                pc[i],
                SIZE_TITLE,
                TEXT,
                bold=True,
                anchor="ra",
            )
            exp_bar(c, l, r, y + 48, v - int(v), ACCENT if win else NEUTRAL)
        else:
            c.text(x, y, p["power"], SIZE_VALUE, NAME, bold=True)
    return c


def halo(c, x, y, text, size, fill):
    """카드 바탕색 테두리(3px)를 두른 글. 캐릭터가 뒤로 지나가는 동안에도 읽힌다. 멈춘 뒤에는 보이지 않는다"""
    c.draw.text(
        (x * SCALE, y * SCALE),
        text,
        font=c.font(size, True),
        fill=fill,
        anchor="ma",
        stroke_width=3 * SCALE,
        stroke_fill=PANEL,
    )


def moment(c, big, above="", below="", color=ACCENT):
    """두 사람 사이의 큰 글"""
    cx = (BX + AX) / 2
    y = 118
    if above:
        halo(c, cx, y - 38, above, SIZE_NAME, color)
    halo(c, cx, y, big, SIZE_MOMENT, color)
    if below:
        halo(c, cx, y + 74, below, SIZE_TITLE, TEXT)


def runner(nick, rank, kind_value, look=None, char=None, **k):
    f = P.get(nick)
    d = dict(
        nick=nick, char=char or f[1], rank=rank, look=look if look is not None else f[5]
    )
    d.update(kind_value)
    return d


N_RUN = 8
HOP = (16, 26, 16, 0)


def overtake(behind, ahead, kind, above="", below="", badge=None):
    def make():
        base = race_base(behind, ahead, kind, badge)
        b = pose(behind["look"], "E02") if behind["look"] else None
        w = walk(ahead["look"], "E09") if ahead["look"] else [None] * 4
        jump = (
            pose(ahead["look"], "E09", "A06")
            if ahead["look"] == "archer"
            else (pose(ahead["look"], "E09") if ahead["look"] else None)
        )
        stand = pose(ahead["look"], "E09") if ahead["look"] else None
        foot = feet(w)
        out = []

        def frame(x, im, up, foot, front):
            c = copy(base)
            if not front:
                body(c, im, x, FLOOR, 3, up, foot)
            body(c, b, BX, FLOOR, 3)
            if front:
                body(c, im, x, FLOOR, 3, up, foot)
            moment(c, "역전!", above, below)
            return c.image

        x0 = 0
        for i in range(N_RUN):
            t = i / N_RUN
            x = x0 + (AX - x0) * (t * (2 - t) * 0.55 + t * 0.45)
            out.append(frame(x, w[i % 4], 0, foot, True))
        for h in HOP:
            out.append(
                frame(
                    AX,
                    jump if h else stand,
                    h,
                    None if h else foot_y(stand, 44) if stand else None,
                    True,
                )
            )
        return out

    return make


RACE_MS = [260] + [95] * (N_RUN - 1) + [80] * (len(HOP) - 1)


def arrow_down(c, cx, y, color):
    c.draw.polygon(
        [
            ((cx - 11) * SCALE, y * SCALE),
            ((cx + 11) * SCALE, y * SCALE),
            (cx * SCALE, (y + 12) * SCALE),
        ],
        fill=color,
    )


def gap_card(
    behind, ahead, was, now, note="추격", kind="레벨", badge=None, color=ACCENT
):
    def make():
        c = race_base(behind, ahead, kind, badge, note)
        for p, x in ((behind, BX), (ahead, AX)):
            fr = walk(p["look"], "E01") if p["look"] else [None] * 4
            body(c, fr[1], x, FLOOR, 3)
        cx = (BX + AX) / 2
        c.text(cx, 82, was, SIZE_TITLE, MUTED, bold=True)
        arrow_down(c, cx, 120, MUTED)
        if now[0].isdigit():
            n = now.replace("레벨 차", "").strip()
            c.text(cx, 142, n, SIZE_MOMENT, color, bold=True)
            c.text(cx, 206, "레벨 차", SIZE_TITLE, TEXT, bold=True)
        else:
            c.text(cx, 150, now, SIZE_VALUE, color, bold=True)
        return c

    return make


# ── 한 사람의 순간 ────────────────────────────────────────────────────────
SH, SF, SX, CX1 = 316, 296, 300, 150  # 높이, 바닥, 글 시작, 캐릭터 가운데
SROOM = WIDTH - SX - 24


def who(c, y, nick, char, room=SROOM):
    """별명 크게, 캐릭터 이름은 같은 줄에 작게"""
    n = c.fit(nick, SIZE_NAME, True, int(room))
    w = c.width(n, SIZE_NAME, True)
    c.text(SX, y, n, SIZE_NAME, NAME, bold=True, anchor="la")
    if char and char != nick and room - w - 12 >= 100:
        c.text(
            SX + w + 12,
            y + SIZE_NAME - SIZE_BODY - 1,
            c.fit(char, SIZE_BODY, False, int(room - w - 12)),
            SIZE_BODY,
            MUTED,
            anchor="la",
        )


def one_base(nick, char, badge=None, h=SH):
    c = Canvas(WIDTH, h)
    corner(c, badge)
    who(
        c, 42, nick, char, SROOM - (c.pill_width(badge, SIZE_BODY) + 12 if badge else 0)
    )
    return c


def stars15(c, x, y, n, last=1.0, color=GOLD, r=12, step=26, gap=14):
    """켜진 별만, 다섯 개씩 묶어 한 줄에 열다섯"""
    for i in range(n):
        row, k = divmod(i, 15)
        cx = x + r + k * step + (k // 5) * gap
        cy = y + r + row * (2 * r + 8)
        if i < n - 1:
            star(c, cx, cy, r, color)
        else:
            if last < 1:
                star(c, cx, cy, r, OFF)
            if last > 0:
                star(c, cx, cy, r * last, color)


def item_line(c, y, item, tail=""):
    room = SROOM - c.width(tail, SIZE_TITLE, True)
    c.text(
        SX,
        y,
        c.fit(item, SIZE_TITLE, True, int(room)) + tail,
        SIZE_TITLE,
        TEXT,
        bold=True,
        anchor="la",
    )


UPS = (0, 0, 0, 0, 10, 17, 20, 17, 10, 0)  # 캐릭터가 뜬 높이
LAST = (0, 0, 0.6, 1.35, 1.55, 1.3, 1.1, 1, 1, 1)  # 마지막 별의 크기
ONE_MS = [300, 110, 70, 70, 80, 80, 90, 80, 80]


def solo_frames(base, look, draw, steps, zoom=3.5, first="E02"):
    emo = "E09"
    a = pose(look, first) if look else None
    j = (
        (pose(look, "E09", "A06") if look == "archer" else pose(look, emo))
        if look
        else None
    )
    z = pose(look, emo) if look else None
    out = []
    for i, (up, s) in enumerate(steps):
        c = copy(base)
        im = j if up else (z if i else a)
        body(c, im, CX1, SF, zoom, up, half=44)
        draw(c, s)
        out.append(c.image)
    return out


def success(nick, n, item, badge=None, look=None, char=None):
    f = P.get(nick)
    look = look if look is not None else f[5]
    char = char or f[1]

    def make():
        b = one_base(nick, char, badge)
        b.text(SX - 2, 82, f"★ {n}성", SIZE_MOMENT, GOLD, bold=True, anchor="la")
        item_line(b, 244, item)
        return solo_frames(
            b, look, lambda c, s: stars15(c, SX, 164, n, s), list(zip(UPS, LAST))
        )

    return make


def grade(c, y, t):
    """유니크 칸 → 레전드리 칸. t = 채워진 정도 0~1"""
    w1, w2, h = 92, 116, 38
    x = SX
    c.box(x, y, x + w1, y + h, 8, UNIQUE)
    c.text(x + w1 / 2, y + h / 2, "유니크", SIZE_BODY, DARK, bold=True, anchor="mm")
    ax = x + w1 + 12
    c.draw.polygon(
        [
            (ax * SCALE, (y + h / 2 - 9) * SCALE),
            ((ax + 11) * SCALE, (y + h / 2) * SCALE),
            (ax * SCALE, (y + h / 2 + 9) * SCALE),
        ],
        fill=MUTED,
    )
    x2 = ax + 23
    c.box(x2, y, x2 + w2, y + h, 8, PANEL if t < 1 else LEGEND, outline=LEGEND)
    if 0 < t < 1:
        c.box(x2, y, x2 + max(18, w2 * t), y + h, 8, LEGEND)
    c.text(
        x2 + w2 / 2,
        y + h / 2,
        "레전드리",
        SIZE_BODY,
        DARK if t >= 0.5 else LEGEND,
        bold=True,
        anchor="mm",
    )


def legendary(
    nick, item, tail=" · 잠재", tries="14번 만에", badge=None, look=None, char=None
):
    f = P.get(nick)
    look = look if look is not None else f[5]
    char = char or f[1]

    def make():
        b = one_base(nick, char, badge)
        b.text(SX - 2, 82, "레전드리!", SIZE_MOMENT, GREEN, bold=True, anchor="la")
        b.text(560, 177, tries, SIZE_TITLE, TEXT, bold=True, anchor="la")
        item_line(b, 236, item, tail)
        T = (0, 0.15, 0.4, 0.7, 1, 1, 1, 1, 1, 1)
        return solo_frames(b, look, lambda c, s: grade(c, 170, s), list(zip(UPS, T)))

    return make


def destroyed(nick, n, item, badge=None, look=None, char=None):
    f = P.get(nick)
    look = look if look is not None else f[5]
    char = char or f[1]

    def make():
        c = one_base(nick, char, badge)
        c.text(SX - 2, 82, f"{n}성에서 파괴", SIZE_MOMENT, RED, bold=True, anchor="la")
        item_line(c, 244, item)
        stars15(c, SX, 164, n, color=STAND)
        body(c, pose(look, "E02") if look else None, CX1, SF, 3.5, half=44)
        return c

    return make


def achieved(c, y, text):
    size = SIZE_MOMENT if c.width(text, SIZE_MOMENT, True) + 78 <= SROOM else 44
    c.text(SX - 2, y, text, size, ACCENT, bold=True, anchor="la")
    w = c.width(text, size, True)
    c.text(
        SX + w + 10,
        y + size - SIZE_NAME - 1,
        "달성!",
        SIZE_NAME,
        ACCENT,
        bold=True,
        anchor="la",
    )


def daily_one(nick, feats, badge=None, look=None, char=None):
    f = P.get(nick)
    look = look if look is not None else f[5]
    char = char or f[1]
    level = len(feats) == 1 and feats[0].startswith("Lv.")

    def make():
        b = one_base(nick, char, badge) if level else Canvas(WIDTH, SH)
        if level:
            b = Canvas(WIDTH, SH)
            corner(b, badge)
            who(b, 64, nick, char, SROOM - (110 if badge else 0))
            achieved(b, 104, feats[0])
            v = int(feats[0][3:])
            b.text(SX, 218, f"Lv.{v - 1}", SIZE_BODY, MUTED, anchor="la")
            b.text(WIDTH - 48, 218, f"Lv.{v}", SIZE_BODY, MUTED, anchor="ra")
        else:
            corner(b, badge)
            y = (SH - (28 + 14 + (56 if len(feats) == 1 else 46 * len(feats)))) / 2 - 6
            who(b, y, nick, char, SROOM - (110 if badge else 0))
            if len(feats) == 1:
                achieved(b, y + 42, feats[0])
            else:
                for i, t in enumerate(feats):
                    b.text(
                        SX,
                        y + 46 + i * 46,
                        t,
                        SIZE_VALUE,
                        ACCENT if i == 0 else NAME,
                        bold=True,
                        anchor="la",
                    )
        draw = (
            (lambda c, s: exp_bar(c, SX, WIDTH - 48, 194, s, ACCENT, 14))
            if level
            else (lambda c, s: None)
        )
        T = (0.55, 0.68, 0.84, 1, 1, 1, 1, 1, 1, 1)
        return solo_frames(b, look, draw, list(zip(UPS, T)), first="E09")

    return make


# ── 일일 소식 두세 명, 열 명 ───────────────────────────────────────────────
def together(people, badge=None):
    """people = (별명, 캐릭터, 그림, [한 일])"""
    n = len(people)
    centers = {2: (210, 570), 3: (140, 390, 640)}[n]
    zoom = {2: 3.5, 3: 3}[n]
    room = {2: 330, 3: 236}[n]
    lines = max(len(p[3]) for p in people)
    floor = {2: 326, 3: 290}[n]
    H = floor + 14 + 56 + 10 + 36 + (lines - 1) * 32 + 22

    def make():
        b = Canvas(WIDTH, H)
        heading(b, "오늘의 소식")
        corner(b, badge)
        b.box(24, floor - 1, WIDTH - 24, floor + 2, 1, LINE)
        for (nick, char, look, feats), x in zip(people, centers):
            person(b, x, floor + 14, nick, char, room)
            s = SIZE_VALUE if b.width(feats[0], SIZE_VALUE, True) <= room else SIZE_NAME
            b.text(x, floor + 76 + (SIZE_VALUE - s) / 2, feats[0], s, NAME, bold=True)
            for i, t in enumerate(feats[1:]):
                b.text(x, floor + 122 + i * 32, t, SIZE_TITLE, TEXT, bold=True)
        ims = [
            (
                pose(p[2], "E09"),
                pose(p[2], "E09", "A06") if p[2] == "archer" else pose(p[2], "E09"),
            )
            if p[2]
            else (None, None)
            for p in people
        ]
        out = []
        N = 4 * n + 1 if n == 3 else 4 * n + 2
        for k in range(N):
            c = copy(b)
            for i, x in enumerate(centers):
                j = k - 1 - i * 4
                up = (12, 24, 12)[j] if 0 <= j < 3 else 0
                body(c, ims[i][1] if up else ims[i][0], x, floor, zoom, up, half=42)
            out.append(c.image)
        return out

    return make


def together_ms(n):
    return [300] + [90] * ((4 * n if n == 3 else 4 * n + 1) - 1)


def rows(people, badge=None, two=False):
    """정지 목록. two = 한 줄에 두 명"""
    n = len(people)
    rh = 76 if two else 72
    per = (n + 1) // 2 if two else n
    top = 64
    H = top + per * (rh + 8) - 8 + 24

    def make():
        c = Canvas(WIDTH, H)
        heading(c, "오늘의 소식", f"{n}명")
        corner(c, badge)
        w = (WIDTH - 48 - 8) / 2 if two else WIDTH - 48
        for i, (nick, char, look, feats) in enumerate(people):
            col, r = divmod(i, per)
            x = 24 + col * (w + 8)
            y = top + r * (rh + 8)
            c.box(x, y, x + w, y + rh, 12, TILE)
            c.face(pose(look, "E09") if look else None, x + 10, y + (rh - 56) / 2, 56)
            tx = x + 78
            if two:
                room = int(w - 78 - 12)
                c.text(
                    tx,
                    y + 8,
                    c.fit(nick, SIZE_NAME, True, room),
                    SIZE_NAME,
                    NAME,
                    bold=True,
                    anchor="la",
                )
                t = feats[0]
                k = 1
                while k < len(feats):
                    more = t + " · " + feats[k]
                    rest = f" 외 {len(feats) - k - 1}건" if len(feats) - k - 1 else ""
                    if c.width(more + rest, SIZE_BODY, True) > room:
                        break
                    t = more
                    k += 1
                if k < len(feats):
                    t += f" 외 {len(feats) - k}건"
                c.text(tx, y + 45, t, SIZE_BODY, TEXT, bold=True, anchor="la")
            else:
                t = " · ".join(feats)
                m = y + rh / 2
                right = x + w - 16
                t = c.fit(
                    t,
                    SIZE_TITLE,
                    True,
                    int(right - tx - 16 - min(150, c.width(nick, SIZE_NAME, True))),
                )
                c.text(right, m, t, SIZE_TITLE, TEXT, bold=True, anchor="rm")
                c.text(
                    tx,
                    m,
                    c.fit(
                        nick,
                        SIZE_NAME,
                        True,
                        int(right - tx - 16 - c.width(t, SIZE_TITLE, True)),
                    ),
                    SIZE_NAME,
                    NAME,
                    bold=True,
                    anchor="lm",
                )
        return c

    return make


# ── 새 친구 ───────────────────────────────────────────────────────────────
def welcome(nick, char, level, look):
    def make():
        b = Canvas(WIDTH, SH)
        y = 82
        b.text(SX, y, "새 친구", SIZE_TITLE, ACCENT, bold=True, anchor="la")
        b.text(
            SX - 2,
            y + 34,
            b.fit(nick, SIZE_MOMENT, True, SROOM),
            SIZE_MOMENT,
            NAME,
            bold=True,
            anchor="la",
        )
        b.text(
            SX,
            y + 108,
            b.fit(char, SIZE_TITLE, False, SROOM - 90) + f" · Lv.{level}",
            SIZE_TITLE,
            TEXT,
            anchor="la",
        )
        w = (
            walk(look, "E01" if look in ("warrior", "thief") else "E02")
            if look
            else [None] * 4
        )
        z = pose(look, "E02") if look else None
        foot = feet(w)
        out = []
        for i in range(8):
            c = copy(b)
            body(c, w[i % 4], 30 + (CX1 - 30) * i / 8, SF, 3.5, 0, foot, half=44)
            out.append(c.image)
        for h in (0, 16, 24, 16, 0):
            c = copy(b)
            body(c, z, CX1, SF, 3.5, h, half=44)
            out.append(c.image)
        return out

    return make


WEL_MS = [200] + [120] * 7 + [160, 80, 90, 80]
L = LONG
lv = lambda v: {"level": v}
if __name__ == "__main__":
    seo = lambda **k: runner("서준", 1, k)
    jiu = lambda **k: runner("지우", 2, k)
    A, B = jiu(level=288.19), seo(level=288.54)
    PA, PB = jiu(power="4억 8160만"), seo(power="4억 8210만")
    C, D = runner("도윤", 4, lv(287.50)), runner("하늘", 3, lv(287.84))
    X = "챌린저스"
    LA, LB = (
        runner(L * 2, r, lv(v), look="", char=L)
        for r, v in ((19, 298.98), (18, 299.03))
    )
    save("역전/후-레벨 역전.gif", overtake(A, B, "레벨", below="67일 만에"), RACE_MS)
    save(
        "역전/후-레벨 역전, 밝은 머리가 지나감.gif",
        overtake(
            runner("도윤", 4, lv(287.84)),
            runner("지우", 3, lv(288.02)),
            "레벨",
            below="이제 3위",
        ),
        RACE_MS,
    )
    save(
        "역전/후-레벨 역전, 퍼센트가 같음.gif",
        overtake(jiu(level=288.5409), seo(level=288.5482), "레벨", below="이제 1위"),
        RACE_MS,
    )
    save(
        "역전/후-전투력 역전.gif", overtake(PA, PB, "전투력", below="이제 1위"), RACE_MS
    )
    save(
        "역전/후-다시 역전.gif",
        overtake(A, B, "레벨", above="다시", below="사흘 만에"),
        RACE_MS,
    )
    save(
        "역전/후-다시 역전, 챌린저스 긴 이름과 그림 없음.gif",
        overtake(LA, LB, "레벨", above="다시", below="365일 만에", badge=X),
        RACE_MS,
    )
    save("역전/후-추격.png", gap_card(C, D, "0.8레벨 차", "0.3레벨 차"))
    save(
        "역전/후-추격, 거의 동률.png",
        gap_card(C, runner("하늘", 3, lv(287.503)), "0.2레벨 차", "거의 동률"),
    )
    save("역전/후-벌리기.png", gap_card(C, D, "0.1레벨 차", "0.3레벨 차", "벌리기"))
    save(
        "역전/후-벌리기, 챌린저스 긴 이름과 그림 없음.png",
        gap_card(LA, LB, "98.5레벨 차", "100.5레벨 차", "벌리기", badge=X),
    )
    save("강화/후-22성 성공.gif", success("민지", 22, "앱솔랩스 케이프"), ONE_MS)
    save("강화/후-20성 성공.gif", success("민지", 20, "앱솔랩스 케이프"), ONE_MS)
    save("강화/후-25성 성공.gif", success("하늘", 25, "앱솔랩스 케이프"), ONE_MS)
    save(
        "강화/후-30성 성공, 챌린저스 긴 이름과 그림 없음.gif",
        success(
            L * 2,
            30,
            "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비",
            X,
            "",
            L,
        ),
        ONE_MS,
    )
    save("강화/후-레전드리.gif", legendary("지우", "아케인셰이드 완드"), ONE_MS)
    save(
        "강화/후-레전드리, 챌린저스 긴 이름과 그림 없음.gif",
        legendary(
            L * 2,
            "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비",
            " · 에디셔널",
            "128번 만에",
            X,
            "",
            L,
        ),
        ONE_MS,
    )
    save("강화/후-파괴.png", destroyed("도윤", 21, "파프니르 해머"))
    save(
        "강화/후-파괴, 챌린저스 긴 이름과 그림 없음.png",
        destroyed(
            L * 2,
            29,
            "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비",
            X,
            "",
            L,
        ),
    )
    save("일일소식/후-한 명.gif", daily_one("서준", ["Lv.288"]), ONE_MS)
    save("일일소식/후-한 명, 전투력.gif", daily_one("서준", ["전투력 5억"]), ONE_MS)
    save(
        "일일소식/후-한 명, 여러 건.gif",
        daily_one("서준", ["Lv.280", "전투력 5억", "유니온 9,000"]),
        ONE_MS,
    )
    save(
        "일일소식/후-한 명, 챌린저스 긴 이름과 그림 없음.gif",
        daily_one(L * 2, ["유니온 12,000"], X, "", L),
        ONE_MS,
    )
    F3 = ["Lv.280", "전투력 5억", "유니온 9,000"]
    T = [
        ("서준", "핑크빈", "archer", ["Lv.288"]),
        ("지우", "돌의정령", "warrior", ["Lv.286", "전투력 5억"]),
        ("하늘", "주황버섯", "thief", F3),
    ]
    save(
        "일일소식/후-두 명, 챌린저스.gif",
        together(
            [
                ("서준", "핑크빈", "archer", ["Lv.281"]),
                ("지우", "돌의정령", "warrior", ["Lv.280"]),
            ],
            X,
        ),
        together_ms(2),
    )
    save("일일소식/후-세 명.gif", together(T), together_ms(3))
    save(
        "일일소식/후-세 명, 긴 이름과 그림 없음.gif",
        together([(L * 2, L, "", ["Lv.300", "전투력 10억", "유니온 12,000"])] * 3, X),
        together_ms(3),
    )
    TEN = T + [
        ("도윤", "슬라임", "arc", ["Lv.270"]),
        ("서연", "별사탕", "pirate", ["Lv.260", "유니온 8,000"]),
        ("민지", "단풍이", "mage", ["전투력 3억"]),
        ("준호", "예티", "warrior", ["유니온 10,000"]),
        ("초록달팽이", "", "thief", ["유니온 9,000"]),
        ("와일드보어", "", "archer", ["유니온 8,000"]),
        ("루팡", "", "arc", ["유니온 8,000"]),
    ]
    save("일일소식/후-열 명.png", rows(TEN, two=True))
    save("일일소식/후-열 명, 한 줄에 한 명.png", rows(TEN))
    save("일일소식/후-다섯 명.png", rows(TEN[:5]))
    save("일일소식/후-여섯 명.png", rows(TEN[:6], two=True))
    save(
        "일일소식/후-열 명, 긴 이름과 그림 없음.png",
        rows(
            [(L * 2, L, "", ["Lv.300", "전투력 10억", "유니온 12,000"])] * 10, X, True
        ),
    )
    save("환영/후-새 친구.gif", welcome("지우", "돌의정령", 288, "warrior"), WEL_MS)
    save("환영/후-새 친구, 긴 이름과 그림 없음.gif", welcome(L * 2, L, 288, ""), WEL_MS)
