# ruff: noqa  (시안을 그린 코드 그대로다)
"""시안 공통 부품. 레포의 Canvas·토큰을 읽어 쓰고, 이번 제안의 새 부품만 더한다. 레포는 고치지 않는다."""

import io, sys, time
from pathlib import Path

REPO = Path(".")
sys.path[:0] = [str(REPO)]
from PIL import Image
from maple_mate.bot.canvas import *  # noqa
from maple_mate.bot.canvas import (
    Canvas,
    load_character,
    foot_y,
    SCALE,
    WIDTH,
    ACCENT,
    NEUTRAL,
    NAME,
    TEXT,
    MUTED,
    DARK,
    LINE,
    TILE,
    PANEL,
    SIZE_NOTE,
    SIZE_SMALL,
    SIZE_BODY,
    SIZE_TITLE,
    SIZE_NAME,
    SIZE_HERO,
)
from maple_mate.bot.tokens import COLOR, PX

CH = REPO / "site/scripts/characters"
OUT = Path("docs/mockups/visual-refresh")
# 제안하는 새 크기 (토큰으로 더할 것)
SIZE_VALUE = 36  # 카드의 주인공 숫자
SIZE_MOMENT = 56  # 소식의 한 순간 (22성, Lv.288)
STAND = (78, 82, 91)  # 1위가 아닌 단상. 지금 line(#42454C)보다 밝게
# 순위 순서대로 (별명, 캐릭터, 전투력 글, 억, 레벨 진행도, 그림)
FRIENDS = [
    ("서준", "핑크빈", "4억 8210만", 4.821, 288.54, "archer"),
    ("지우", "돌의정령", "4억 1050만", 4.105, 288.19, "warrior"),
    ("하늘", "주황버섯", "3억 2400만", 3.24, 287.84, "thief"),
    ("도윤", "슬라임", "3억 380만", 3.038, 287.50, "arc"),
    ("서연", "별사탕", "2억 9100만", 2.91, 287.14, "pirate"),
    ("민지", "단풍이", "2억 8700만", 2.87, 286.79, "mage"),
    ("준호", "예티", "2억 4100만", 2.41, 286.44, "warrior"),
]
LONG = "WWMMWWMMWWMM"


def pose(look, emo="E02", act="A00"):
    """act 는 A00(서기) 또는 A02.0~3(걷기). 없는 조합은 있는 그림으로 대신한다."""
    for e in (emo, "E02", "E09", "E01"):
        p = CH / f"{look}_{act}_{e}.png"
        if p.exists():
            return load_character(p.read_bytes())
    return pose(look, emo, "A00")


def walk(look, emo="E02"):
    return [pose(look, emo, f"A02.{i}") for i in range(4)]


def ease(t):
    t = max(0, min(1, t))
    return 1 - (1 - t) ** 3


def hop(t, h=26):
    """0→1 동안 한 번 폴짝. 위로 뜬 높이(px)"""
    return 0 if t <= 0 or t >= 1 else 4 * h * t * (1 - t)


def heading(c, text, note="", right=""):
    """제목 줄: 무엇을 보는 카드인지 왼쪽 위에 한 번. 오른쪽 끝은 보조 글."""
    c.text(24, 20, text, SIZE_TITLE, NAME, bold=True, anchor="la")
    if note:
        c.text(
            24 + c.width(text, SIZE_TITLE, True) + 10,
            25,
            note,
            SIZE_BODY,
            MUTED,
            anchor="la",
        )
    if right:
        c.text(WIDTH - 24, 25, right, SIZE_BODY, MUTED, anchor="ra")


def person(c, cx, y, nick, char, room, *, accent=False, mine=False, size=SIZE_NAME):
    """이름표: 서버 별명을 크게, 그 아래 캐릭터 이름을 작게. 어느 카드에서나 같다."""
    me = " (나)" if mine else ""
    w = int(c.width(me, SIZE_BODY, False))
    n = c.fit(nick, size, True, room - w)
    nw = c.width(n, size, True)
    x = cx - (nw + w) / 2
    c.text(x, y, n, size, ACCENT if accent else NAME, bold=True, anchor="la")
    if me:
        c.text(x + nw, y + size - SIZE_BODY, me, SIZE_BODY, MUTED, anchor="la")
    if char:
        c.text(
            cx, y + size + 8, c.fit(char, SIZE_SMALL, False, room), SIZE_SMALL, MUTED
        )


def exp_bar(c, x1, x2, y, ratio, color=TEXT, h=10):
    """경험치 막대: 왼쪽 끝 0%, 오른쪽 끝 100%. 자가 늘 같다."""
    c.box(x1, y, x2, y + h, h / 2, LINE)
    if ratio > 0:
        c.box(x1, y, max(x1 + h, x1 + (x2 - x1) * ratio), y + h, h / 2, color)


def star(c, cx, cy, r, fill):
    import math

    p = []
    for i in range(10):
        a = -math.pi / 2 + i * math.pi / 5
        k = r if i % 2 == 0 else r * 0.45
        p.append(((cx + k * math.cos(a)) * SCALE, (cy + k * math.sin(a)) * SCALE))
    c.draw.polygon(p, fill=fill)


def star_row(
    c,
    x,
    y,
    lit,
    total,
    *,
    r=9,
    step=20,
    gap=10,
    color=COLOR["starforce"],
    off=(66, 69, 76),
    per=15,
    last=1.0,
):
    """게임처럼 다섯 개씩 묶은 별 줄. lit = 켜진 별, last = 마지막 별의 크기 배율(0이면 꺼짐)"""
    for i in range(total):
        row, k = divmod(i, per)
        cx = x + k * step + (k // 5) * gap + r
        cy = y + row * (r * 2 + 8) + r
        star(c, cx, cy, r, off)
        if i < lit - 1 or (i == lit - 1 and last >= 1):
            star(c, cx, cy, r, color)
        if i == lit - 1 and last > 0 and last != 1:
            star(c, cx, cy, r * last, color)


def gif_once(frames, ms, path, hold=600000):
    """한 번 움직이고 멈추는 GIF: 마지막 장을 10분 붙든다. frames = PIL RGB 들(같은 크기). ms = 장마다 시간(마지막 제외)"""
    t = time.time()
    w, h = frames[0].size
    strip = Image.new("RGB", (w, h * len(frames)))
    for i, f in enumerate(frames):
        strip.paste(f, (0, i * h))
    pal = strip.resize((w // 2, strip.height // 2), Image.NEAREST).quantize(
        255, dither=Image.Dither.NONE
    )
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    ms = [ms] * (len(frames) - 1) if isinstance(ms, int) else list(ms)
    q[0].save(
        path,
        "GIF",
        save_all=True,
        append_images=q[1:],
        duration=ms + [hold],
        loop=0,
        optimize=False,
    )
    print(
        Path(path).name,
        f"{Path(path).stat().st_size // 1024}KB",
        f"{len(frames)}장",
        f"압축 {time.time() - t:.2f}초",
        f"움직임 {sum(ms) / 1000:.1f}초",
    )


def gif_loop(frames, ms, path):
    w, h = frames[0].size
    strip = Image.new("RGB", (w, h * len(frames)))
    for i, f in enumerate(frames):
        strip.paste(f, (0, i * h))
    pal = strip.quantize(255, dither=Image.Dither.NONE)
    q = [f.quantize(palette=pal, dither=Image.Dither.NONE) for f in frames]
    q[0].save(path, "GIF", save_all=True, append_images=q[1:], duration=ms, loop=0)
    print(Path(path).name, Path(path).stat().st_size // 1024, "KB")


def png(c, path):
    Path(path).write_bytes(c.png())
    print(Path(path).name, Path(path).stat().st_size // 1024, "KB", c.image.size)


def shown(path, out, box="phone"):
    """실제로 보이는 크기 흉내. phone = 폭 310pt(2배로 봄 620px), desktop = 550×350 안(2배)"""
    im = Image.open(path)
    im.seek(getattr(im, "n_frames", 1) - 1)
    im = im.convert("RGB")
    k = 620 / im.width if box == "phone" else min(1100 / im.width, 700 / im.height)
    im.resize((round(im.width * k), round(im.height * k)), Image.LANCZOS).save(out)
