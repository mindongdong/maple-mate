# ruff: noqa  (시안을 그린 코드 그대로다)
"""비교 화면 시안 부품 (담당: 비교). kit.py 위에 비교 카드만 더한다. 좌표는 논리 px."""

import io, time
from dataclasses import dataclass
from kit import *
from maple_mate.bot.canvas import CHALLENGERS, BADGE_BG

SOFT = (120, 125, 135)
MARK = 20  # 제목 줄 표시(챌린저스, 지금 값이 아니에요)의 글자 크기
STAND_H = {1: 132, 2: 110, 3: 92}  # 단상 높이는 순위로만 정한다. 공동 순위는 같은 높이
STAND_H2 = {1: 92, 2: 70}  # 두 명
PODIUM_FLOOR = 392
PODIUM_W = 228
PODIUM_G = 12
NAME_BLOCK = 88  # 바닥선에서 이름표 끝과 아래 여백까지
CELL_H = 72
GAP = 8
PAD = 24


@dataclass
class P:
    nick: str
    char: str
    value: str
    rank: int
    look: str | None = None
    tied: bool = False
    mine: bool = False
    sub: str = ""
    extra: str = ""
    prog: float = 0.0
    act: str = "walk"


def rank_word(p):
    return f"{'공동 ' if p.tied else ''}{p.rank}위"


def top_row(c, title, note="", *, challengers=False, stale=False, count=""):
    """제목 줄. 왼쪽: 분야, 붙임말, 챌린저스. 오른쪽 끝: 지금 값이 아니에요."""
    x = PAD
    mid = 32
    c.text(x, mid, title, SIZE_TITLE, NAME, bold=True, anchor="lm")
    x += c.width(title, SIZE_TITLE, True) + 10
    if challengers:
        w = c.width("챌린저스", MARK, True) + 20
        c.box(x, mid - 16, x + w, mid + 16, 16, BADGE_BG)
        c.text(x + w / 2, mid, "챌린저스", MARK, CHALLENGERS, bold=True, anchor="mm")
        x += w + 10
    for t in (note, count):
        if t:
            c.text(x, mid + 1, t, SIZE_BODY, MUTED, anchor="lm")
            x += c.width(t, SIZE_BODY, False) + 10
    if stale:
        t = "지금 값이 아니에요"
        w = c.width(t, MARK, True) + 24
        c.box(WIDTH - PAD - w, mid - 16, WIDTH - PAD, mid + 16, 16, BADGE_BG)
        c.text(WIDTH - PAD - w / 2, mid, t, MARK, CHALLENGERS, bold=True, anchor="mm")


def runs(c, cx, base, parts, room=None):
    """크기가 다른 글을 한 줄로 가운데 맞춘다. parts = (글, 크기, 색, 굵게). 기준은 글자 밑선."""
    w = sum(c.width(t, s, b) for t, s, _, b in parts)
    x = cx - w / 2
    for t, s, f, b in parts:
        c.text(x, base, t, s, f, bold=b, anchor="ls")
        x += c.width(t, s, b)


def label(c, cx, y, p, room, *, size=SIZE_NAME, accent=True):
    """이름표: 별명 크게 (나) / 순위 · 캐릭터. y = 별명 글자 위."""
    first = accent and p.rank == 1
    me = " (나)" if p.mine else ""
    n = c.fit(p.nick, size, True, room - int(c.width(me, SIZE_BODY, False)))
    runs(
        c,
        cx,
        y + size - 4,
        [(n, size, ACCENT if first else NAME, True)]
        + ([(me, SIZE_BODY, MUTED, False)] if me else []),
    )
    r = rank_word(p)
    rw = c.width(r + " · ", SIZE_SMALL, True)
    ch = (
        c.fit(p.char, SIZE_SMALL, False, int(room - rw))
        if p.char and p.char != p.nick
        else ""
    )
    parts = [(r, SIZE_SMALL, ACCENT if first else TEXT, True)]
    if ch:
        parts += [(" · " + ch, SIZE_SMALL, MUTED, False)]
    runs(c, cx, y + size + 22, parts)


def same_size(c, texts, room, sizes):
    """한 카드 안의 값은 모두 같은 크기. 하나라도 넘치면 다 같이 줄인다."""
    for s in sizes:
        if all(c.width(t, s, True) <= room for t in texts):
            return s
    return sizes[-1]


def have(look, emo, act):
    """레포에 그 표정의 걷기가 없으면 윙크(E01)로 대신한다. 실제로는 넥슨에서 그 표정을 받는다."""
    return (
        emo
        if (CH / f"{look}_{act}_{emo}.png").exists()
        else "E01"
        if (CH / f"{look}_{act}_E01.png").exists()
        else "E02"
    )


def figure(p, emo, act="A02"):
    if p.look is None:
        return [None] * 4
    return (
        walk(p.look, have(p.look, emo, "A02.1"))
        if act == "A02"
        else [pose(p.look, emo)] * 4
    )


def cell(c, p, x, y, w, wide=False):
    """순위 얼굴 칸. 좁은 칸은 별명 위 값 아래, 넓은 칸은 값이 오른쪽 끝."""
    c.box(x, y, x + w, y + CELL_H, 12, TILE)
    col = ACCENT if p.rank == 1 else TEXT
    ry = y + CELL_H / 2
    if p.tied:
        c.text(x + 23, y + 22, "공동", SIZE_NOTE, MUTED, bold=True, anchor="mm")
        ry = y + 45
    c.text(
        x + 23,
        ry,
        str(p.rank),
        SIZE_TITLE if p.rank < 100 else SIZE_SMALL,
        col,
        bold=True,
        anchor="mm",
    )
    fx = x + 46
    c.face(None if p.look is None else pose(p.look), fx, y + 10, 52)
    l = fx + 62
    r = x + w - 10
    if wide:
        vs = SIZE_TITLE if c.width(p.value, SIZE_TITLE, True) <= 130 else SIZE_BODY
        c.text(r - 4, y + CELL_H / 2, p.value, vs, NAME, bold=True, anchor="rm")
        r = r - 4 - c.width(p.value, vs, True) - 12
    cell_name(c, p, l, y + 32, int(r - l))
    if wide:
        c.text(
            l,
            y + 57,
            c.fit(p.char, SIZE_SMALL, False, int(r - l)),
            SIZE_SMALL,
            MUTED,
            anchor="ls",
        )
    else:
        c.text(
            l,
            y + 58,
            p.value,
            same_size(c, [p.value], r - l, (SIZE_BODY, SIZE_SMALL, SIZE_NOTE)),
            TEXT,
            anchor="ls",
        )


def cell_name(c, p, x, base, room):
    """별명 24, 넘치면 20, 그래도 넘치면 말줄임표. 나는 별명 바로 뒤 회색 알약."""
    pw = 32 if p.mine else 0
    room -= pw + 6 if p.mine else 0
    s = same_size(c, [c.printable(p.nick)], room, (SIZE_TITLE, SIZE_BODY))
    n = c.fit(p.nick, s, True, room)
    c.text(x, base, n, s, NAME, bold=True, anchor="ls")
    if p.mine:
        px = x + c.width(n, s, True) + 6
        my = base - 8
        c.box(px, my - 11, px + pw, my + 11, 11, NEUTRAL)
        c.text(px + pw / 2, my, "나", SIZE_NOTE, DARK, bold=True, anchor="mm")


def cells(c, ps, y):
    w = (WIDTH - PAD * 2 - GAP * 2) / 3
    for i in range(0, len(ps), 3):
        row = ps[i : i + 3]
        x = (WIDTH - len(row) * w - (len(row) - 1) * GAP) / 2
        for j, p in enumerate(row):
            cell(c, p, x + j * (w + GAP), y + i // 3 * (CELL_H + GAP), w)


def podium(
    stands,
    below=(),
    *,
    title="전투력",
    note="",
    count="",
    challengers=False,
    stale=False,
    frame=0,
):
    """stands = 왼쪽부터 (2위, 1위, 3위)."""
    extra = any(p.extra for p in stands)
    block = NAME_BLOCK + (24 if extra else 0)
    h = (
        PODIUM_FLOOR
        + block
        + (
            len(range(0, len(below), 3)) * (CELL_H + GAP) - GAP + PAD - 4
            if below
            else 0
        )
    )
    c = Canvas(WIDTH, h)
    floor = PODIUM_FLOOR
    left = (WIDTH - 3 * PODIUM_W - 2 * PODIUM_G) / 2
    size = same_size(
        c, [p.value for p in stands], PODIUM_W - 16, (SIZE_VALUE, SIZE_NAME)
    )
    for i in sorted(range(3), key=lambda i: (-stands[i].rank, -i)):
        p = stands[i]
        x = left + i * (PODIUM_W + PODIUM_G)
        cx = x + PODIUM_W / 2
        top = floor - STAND_H[p.rank]
        fr = figure(p, {1: "E09", 2: "E01", 3: "E02"}[p.rank])
        foot = max((foot_y(a, 44) for a in fr if a), default=0)
        c.character(
            fr[frame],
            cx,
            top + 3,
            zoom=3,
            half=44,
            height=int((top - 6) / 3),
            bottom=foot or None,
        )
        first = p.rank == 1
        c.box(
            x,
            top,
            x + PODIUM_W,
            floor,
            8,
            ACCENT if first else STAND,
            corners=(True, True, False, False),
        )
        mid = (top + floor) / 2 + 1  # 값(과 그 아래 한 줄)은 단상 가운데
        c.text(
            cx,
            mid - (14 if p.sub else 0),
            p.value,
            size,
            DARK if first else NAME,
            bold=True,
            anchor="mm",
        )
        if p.sub:
            c.text(
                cx,
                mid + 20,
                p.sub,
                same_size(c, [p.sub], PODIUM_W - 12, (SIZE_BODY, SIZE_SMALL)),
                DARK if first else TEXT,
                anchor="mm",
            )
    c.box(PAD, floor, WIDTH - PAD, floor + 3, 1, LINE)
    for i, p in enumerate(stands):
        cx = left + i * (PODIUM_W + PODIUM_G) + PODIUM_W / 2
        label(c, cx, floor + 14, p, PODIUM_W)
        if p.extra:
            c.text(cx, floor + 73, p.extra, SIZE_BODY, TEXT)
    if below:
        cells(c, below, floor + block - 4)
    top_row(c, title, note, challengers=challengers, stale=stale, count=count)
    return c


def podium_two(
    back,
    front,
    gap,
    *,
    title="전투력",
    note="",
    challengers=False,
    stale=False,
    frame=0,
):
    """두 명. 오른쪽이 앞선 사람. 가운데 바닥에 차이 알약."""
    floor = 412
    W = 250
    cxs = (170, 610)
    c = Canvas(WIDTH, floor + NAME_BLOCK)
    best = min(back.rank, front.rank)
    size = same_size(c, [back.value, front.value], W - 16, (SIZE_VALUE, SIZE_NAME))
    for p, cx in ((back, cxs[0]), (front, cxs[1])):
        lead = p.rank == best
        top = floor - STAND_H2[1 if lead else 2]
        fr = figure(p, "E09" if lead else "E02")
        foot = max((foot_y(a, 48) for a in fr if a), default=0)
        c.character(
            fr[frame],
            cx,
            top + 3,
            zoom=3.5,
            half=48,
            height=int((top - 6) / 3.5),
            bottom=foot or None,
        )
        first = p.rank == 1
        c.box(
            cx - W / 2,
            top,
            cx + W / 2,
            floor,
            8,
            ACCENT if first else STAND,
            corners=(True, True, False, False),
        )
        c.text(
            cx,
            (top + floor) / 2 + 1,
            p.value,
            size,
            DARK if first else NAME,
            bold=True,
            anchor="mm",
        )
        label(c, cx, floor + 14, p, W + 40)
    c.box(PAD, floor, WIDTH - PAD, floor + 3, 1, LINE)
    if gap:
        s = next(
            (s for s in (SIZE_TITLE, SIZE_BODY) if c.pill_width(gap, s) <= 166),
            SIZE_SMALL,
        )
        c.pill(WIDTH / 2, floor - 36 - (s + 16) / 2, gap, s, DARK, ACCENT)
    top_row(c, title, note, challengers=challengers, stale=stale)
    return c


def level(ps, gaps, *, caption="", challengers=False, stale=False, zoom=None):
    """레벨. ps 뒤→앞. gaps = (글, 주황)."""
    n = len(ps)
    z = 3.5 if n == 2 else 3
    floor = 322 if n == 2 else 296
    cxs = (196, 584) if n == 2 else (142, 390, 638)
    W = 320 if n == 2 else 236
    bw = 232 if n == 2 else 184
    c = Canvas(WIDTH, floor + (174 if n == 3 else 170) + (36 if caption else 0))
    c.box(PAD, floor - 1, WIDTH - PAD, floor + 2, 1, LINE)
    for p, cx in zip(ps, cxs):
        emo, act = {
            "me": ("E02", "A00"),
            "ahead": ("E01", "A02.1"),
            "behind": ("E02", "A02.1"),
        }[p.act]
        im = None if p.look is None else pose(p.look, have(p.look, emo, act), act)
        c.character(
            im,
            cx,
            floor,
            zoom=z,
            half=44 if n == 3 else 56,
            height=int((floor - 50) / z),
        )
        y = floor + (22 if n == 3 else 18)
        label(c, cx, y, p, W)
        lv, pct = f"Lv.{int(p.prog)}", f"{min(int(p.prog % 1 * 100 + 1e-6), 99)}%"
        runs(
            c,
            cx,
            y + 100,
            [(lv, SIZE_VALUE, NAME, True), ("  " + pct, SIZE_BODY, TEXT, False)],
        )
        exp_bar(
            c,
            cx - bw / 2,
            cx + bw / 2,
            y + 116,
            p.prog % 1,
            ACCENT if p.rank == 1 else TEXT,
        )
    for i, (t, hot) in enumerate(gaps):
        s = SIZE_TITLE if n == 2 else SIZE_BODY
        h = s + 14
        w = c.width(t, s, True) + 24
        cx = (cxs[i] + cxs[i + 1]) / 2
        c.box(
            cx - w / 2 - 4,
            floor - h / 2 - 4,
            cx + w / 2 + 4,
            floor + h / 2 + 4,
            h / 2 + 4,
            PANEL,
        )
        c.box(
            cx - w / 2,
            floor - h / 2,
            cx + w / 2,
            floor + h / 2,
            h / 2,
            ACCENT if hot else NEUTRAL,
        )
        c.text(cx, floor, t, s, DARK, bold=True, anchor="mm")
    if caption:
        who, rest = caption
        c.text(
            WIDTH / 2,
            floor + 164,
            c.fit(
                who, SIZE_BODY, False, int(WIDTH - 60 - c.width(rest, SIZE_BODY, False))
            )
            + rest,
            SIZE_BODY,
            TEXT,
        )
    top_row(c, "레벨", challengers=challengers, stale=stale)
    return c


def solo(
    p,
    detail,
    *,
    bar=None,
    title="전투력",
    note="",
    caption="",
    extra="",
    challengers=False,
    stale=False,
):
    floor = 316
    c = Canvas(WIDTH, floor + (64 if caption else 24))
    X = 400
    room = WIDTH - X - PAD
    c.character(
        None if p.look is None else pose(p.look),
        206,
        floor,
        zoom=3.5,
        half=44,
        height=76,
    )
    c.box(58, floor, 354, floor + 3, 1, LINE)
    y = 124 if not (extra or bar is not None) else 112
    c.text(
        X,
        y + 24,
        c.fit(p.nick, SIZE_NAME, True, room),
        SIZE_NAME,
        NAME,
        bold=True,
        anchor="ls",
    )
    c.text(
        X, y + 52, c.fit(detail, SIZE_BODY, False, room), SIZE_BODY, MUTED, anchor="ls"
    )
    s = same_size(c, [p.value], room, (SIZE_MOMENT, SIZE_VALUE))
    c.text(X, y + 124, p.value, s, NAME, bold=True, anchor="ls")
    if bar is not None:
        c.text(
            X + c.width(p.value, s, True) + 12,
            y + 124,
            f"{int(bar * 100)}%",
            SIZE_TITLE,
            TEXT,
            anchor="ls",
        )
        exp_bar(c, X, X + 300, y + 148, bar)
    if extra:
        c.text(X, y + 160, extra, SIZE_BODY, TEXT, anchor="ls")
    if caption:
        c.text(WIDTH / 2, floor + 24, caption, SIZE_BODY, TEXT)
    top_row(c, title, note, challengers=challengers, stale=stale)
    return c


def rank_page(ps, title, count, *, challengers=False, stale=False):
    per = -(-len(ps) // 2)
    c = Canvas(WIDTH, 60 + per * (CELL_H + GAP) - GAP + 20)
    w = (WIDTH - PAD * 2 - GAP) / 2
    for i, p in enumerate(ps):
        k, r = divmod(i, per)
        cell(c, p, PAD + k * (w + GAP), 60 + r * (CELL_H + GAP), w, wide=True)
    top_row(c, title, count=f"{count}명", challengers=challengers, stale=stale)
    return c


def gif4(draw):
    """걷는 4장 → GIF 바이트. 지금 코드처럼 팔레트 하나."""
    fr = [draw(i).image for i in range(4)]
    w, h = fr[0].size
    st = Image.new("RGB", (w, h * 4))
    for i, f in enumerate(fr):
        st.paste(f, (0, i * h))
    keep = [
        PANEL,
        STAND,
        ACCENT,
        TILE,
        LINE,
        NAME,
        TEXT,
        DARK,
        NEUTRAL,
        BADGE_BG,
        CHALLENGERS,
    ]  # 큰 면의 색이 틀어지지 않게 토큰은 그대로 남긴다
    pal = st.quantize(255 - len(keep), dither=Image.Dither.NONE)
    raw = (pal.getpalette() + [0] * 768)[: (255 - len(keep)) * 3]
    colors = []
    for i in range(
        0, len(raw), 3
    ):  # 토큰과 8 안쪽인 색은 토큰으로 바꾼다. Pillow는 가까운 색을 어림해서 고른다
        v = raw[i : i + 3]
        colors += next(
            (k for k in keep if max(abs(x - y) for x, y in zip(v, k)) <= 8), v
        )
    colors += [v for k in keep for v in k]
    pal = Image.new("P", (1, 1))
    pal.putpalette(colors)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in fr]
    o = io.BytesIO()
    q[0].save(o, "GIF", save_all=True, append_images=q[1:], duration=180, loop=0)
    return o.getvalue()
