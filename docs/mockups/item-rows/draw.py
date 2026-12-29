"""아이템 줄 화면 시안. 이름과 수치는 모두 지어낸 값이다.

레포 맨 위에서 실행한다: PYTHONPATH=. python3 docs/mockups/item-rows/draw.py [이름 ...]
그림은 이 폴더에 저장한다.
"""

import importlib.util
import io
import os
import sys
import time
from dataclasses import dataclass, replace
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
OUT = Path(__file__).resolve().parent
os.chdir(REPO)  # 레포 시안이 그림을 레포 기준 경로로 연다

from PIL import Image, ImageChops, ImageDraw  # noqa: E402

from maple_mate.bot import item_compare_card as before  # noqa: E402
from maple_mate.bot.canvas import (  # noqa: E402
    BADGE_ROW,
    DARK,
    GRADE_COLORS,
    IMG_BG,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import PX  # noqa: E402


def module(name: str, path: str):
    spec = importlib.util.spec_from_file_location(name, REPO / path)
    made = importlib.util.module_from_spec(spec)
    sys.modules[name] = made
    spec.loader.exec_module(made)
    return made


base = module("draw", "docs/mockups/card-variants/draw.py")
news = module("news_mock", "docs/mockups/instant-enhance/draw.py")

S1, S2, S3, S4 = (PX[f"space-{i}"] for i in (1, 2, 3, 4))
ICONS = REPO / "docs/mockups/item/icons"
L, U, E, R = "레전드리", "유니크", "에픽", "레어"


# ── 장비 그림 ────────────────────────────────────────────────────────────────
# 레포에 없는 부위는 28×28 도트로 직접 그린 대역이다. 게임 그림을 옮긴 것이 아니다.

INK = (24, 20, 28)
GOLD, GOLD_D, GOLD_L = (240, 180, 52), (186, 124, 30), (255, 226, 130)
CYAN, CYAN_L = (76, 190, 240), (200, 244, 255)
STEEL, STEEL_D = (190, 200, 216), (120, 132, 156)
RED, RED_D = (206, 62, 72), (138, 34, 52)
CREAM, CREAM_D = (244, 236, 214), (206, 190, 156)
BLUE, BLUE_D = (74, 104, 196), (46, 66, 140)
VIOLET, VIOLET_D = (128, 92, 200), (84, 56, 146)


def dots(paint) -> Image.Image:
    """그림을 그린 뒤 둘레 한 칸을 어두운 색으로 두른다."""
    body = Image.new("RGBA", (30, 30), (0, 0, 0, 0))
    paint(ImageDraw.Draw(body))
    solid = body.getchannel("A")
    edge = Image.new("L", body.size, 0)
    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        edge.paste(255, (dx, dy), solid)
    made = Image.new("RGBA", body.size, (0, 0, 0, 0))
    made.paste(INK, (0, 0), edge)
    made.paste(body, (0, 0), solid)
    return made.crop(made.getbbox())


def _glove(main, dark, trim):
    def paint(d):
        d.polygon([(9, 3), (12, 2), (13, 11), (10, 12)], main)
        d.polygon([(13, 1), (17, 1), (17, 11), (13, 11)], main)
        d.polygon([(18, 2), (21, 3), (21, 12), (17, 11)], main)
        d.rectangle((8, 11, 22, 20), main)
        d.polygon([(22, 13), (26, 9), (27, 12), (22, 19)], main)
        d.rectangle((8, 17, 22, 20), dark)
        d.line([(12, 4), (12, 10)], dark)
        d.line([(17, 3), (17, 10)], dark)
        d.rectangle((6, 21, 24, 27), trim)
        d.rectangle((6, 25, 24, 27), dark)
        d.rectangle((13, 13, 17, 16), GOLD_L)
        d.rectangle((14, 22, 16, 24), CYAN)

    return dots(paint)


def _ring(band, light, gem, gem_l):
    def paint(d):
        d.ellipse((5, 9, 24, 28), band)
        d.arc((6, 10, 23, 27), 150, 280, light, 1)
        d.ellipse((9, 13, 20, 24), (0, 0, 0, 0))
        d.polygon([(14, 1), (21, 6), (14, 12), (8, 6)], gem)
        d.polygon([(14, 2), (17, 5), (14, 7), (11, 5)], gem_l)

    return dots(paint)


def _energy(d):
    d.polygon([(26, 2), (27, 5), (13, 19), (10, 16), (24, 2)], CYAN)
    d.line([(25, 3), (12, 16)], CYAN_L, 1)
    d.polygon([(7, 15), (14, 22), (12, 24), (5, 17)], STEEL)
    d.polygon([(8, 19), (10, 21), (4, 27), (2, 25)], STEEL_D)


def _blood(d):
    d.polygon([(27, 1), (27, 7), (15, 20), (9, 14), (21, 2)], RED_D)
    d.polygon([(26, 2), (25, 6), (14, 17), (12, 14)], RED)
    d.line([(24, 3), (13, 14)], (244, 140, 140), 1)
    d.polygon([(6, 12), (17, 23), (14, 25), (4, 15)], GOLD)
    d.polygon([(8, 19), (10, 21), (4, 27), (2, 25)], STEEL_D)


def _mage_hat(d):
    d.polygon([(17, 1), (21, 4), (18, 7), (23, 20), (7, 20), (12, 7)], VIOLET)
    d.polygon([(17, 1), (12, 7), (7, 20), (11, 20), (15, 8)], VIOLET_D)
    d.rectangle((7, 17, 23, 20), GOLD)
    d.ellipse((1, 19, 28, 26), VIOLET)
    d.arc((1, 19, 28, 26), 10, 170, VIOLET_D, 2)
    d.rectangle((14, 16, 17, 21), CYAN_L)


def _helm(d):
    d.pieslice((3, 3, 26, 30), 180, 360, STEEL)
    d.polygon([(3, 16), (26, 16), (26, 24), (20, 27), (18, 20), (11, 20), (9, 27), (3, 24)], STEEL)
    d.polygon([(3, 16), (8, 16), (9, 26), (3, 24)], STEEL_D)
    d.rectangle((3, 13, 26, 16), GOLD)
    d.polygon([(14, 1), (17, 5), (16, 16), (13, 16), (12, 5)], RED)


DRAWN = {
    "glove_gold": lambda: _glove(CREAM, CREAM_D, GOLD),
    "glove_blue": lambda: _glove(BLUE, BLUE_D, STEEL),
    "ring_gold": lambda: _ring(GOLD, GOLD_L, RED, (250, 150, 150)),
    "ring_silver": lambda: _ring(STEEL, (240, 244, 250), VIOLET, (200, 176, 250)),
    "ring_seed": lambda: _ring(GOLD_D, GOLD, (84, 190, 110), (190, 246, 200)),
    "energy": lambda: dots(_energy),
    "blood": lambda: dots(_blood),
    "hat_mage": lambda: dots(_mage_hat),
    "helm": lambda: dots(_helm),
}


def icon_image(name: str | None) -> Image.Image | None:
    if name is None:
        return None
    if name in DRAWN:
        return DRAWN[name]()
    return Image.open(ICONS / f"{name}.png").convert("RGBA")


def icon_png(name: str | None) -> bytes | None:
    image = icon_image(name)
    if image is None:
        return None
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


# ── 값 ───────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Item:
    """장비 한 개의 요약. big 은 잠재 합, small 은 추옵과 작. 앞에 있을수록 중요하다."""

    name: str
    icon: str | None
    star: int = 0
    potential: str | None = None
    additional: str | None = None
    big: tuple[str, ...] = ()  # "보뎀58%", "공42%"
    small: tuple[str, ...] = ()  # "1추 보뎀20%", "주흔15%"
    level: int = 0  # 특수 반지


@dataclass(frozen=True)
class Person:
    name: str  # 서버 별명
    character: str  # 캐릭터 이름. 자세히에만 적는다
    look: str | None
    item: Item | None = None
    me: bool = False


# ── 고른 배치: 사람마다 한 줄, 글 세 줄 ──────────────────────────────────────

ROW, GAP, TOP = 98, S2, 60
BODY_CX, BODY_ZOOM, BODY_HALF = 80, 1.5, 42  # 몸 중심, 배율, 좌우 폭(원본 px)
FADE = 10  # 그 폭을 넘는 그림(날개, 긴 머리)은 끝 10px 을 흐리게 지운다
NAME_X, NAME_W = 148, 164
BOX_X, BOX = 320, 72
TEXT_X, TEXT_R = 404, WIDTH - S3 - S2
TEXT_W = TEXT_R - TEXT_X
STAR_W = 64  # 별 칸. 등급이 줄마다 같은 자리에서 시작한다
GRADE_W = 108  # `레전드리` 와 사이
TALL = {"head": 22.5, "big": 29.5, "small": 22.5}  # 글자가 실제로 차지하는 높이
ME = "(나)"


def put_icon(c: Canvas, item: Item, x, y, size) -> None:
    edge = GRADE_COLORS.get(item.potential, LINE)
    c.box(x, y, x + size, y + size, PX["radius-sm"], PANEL, outline=edge)
    icon = icon_image(item.icon)
    if icon is None:
        return
    zoom = max(1, (size - S1) * SCALE // max(icon.size))
    icon = icon.resize([v * zoom for v in icon.size], Image.Resampling.NEAREST)
    at = (
        round((x + size / 2) * SCALE - icon.width / 2),
        round((y + size / 2) * SCALE - icon.height / 2),
    )
    c.image.paste(icon, at, icon)


def short_item(c: Canvas, name: str, limit: int) -> str:
    """앞 낱말부터 들어가는 만큼. 낱말을 뺐으면 끝에 말줄임표."""
    words = c.printable(name).split()
    for count in range(len(words), 0, -1):
        kept = words[:count]
        while len(kept) > 1 and not kept[-1].strip(":·-"):
            kept.pop()
        text = " ".join(kept) + ("…" if count < len(words) else "")
        if c.width(text, SIZE_TITLE, False) <= limit:
            return text
    return c.fit(words[0], SIZE_TITLE, False, limit)


def big_line(c: Canvas, parts, limit: int) -> tuple[str, int]:
    """잠재 합: 32 로 안 들어가면 28, 그래도 안 들어가면 뒤 묶음부터 뺀다."""
    text = " ".join(parts)
    if c.width(text, SIZE_HERO, True) <= limit:
        return text, SIZE_HERO
    return join_fit(c, parts, " ", SIZE_NAME, True, limit), SIZE_NAME


def name_line(c: Canvas, name: str, limit: float) -> tuple[str, int]:
    """이름: 28 로 안 들어가면 24, 그래도 안 들어가면 말줄임표."""
    text = c.printable(name)
    size = SIZE_NAME if c.width(text, SIZE_NAME, True) <= limit else SIZE_TITLE
    return c.fit(text, size, True, limit), size


def put_name(c: Canvas, p: Person, x, y, limit) -> None:
    """서버 별명. 나는 옆에 회색으로 `(나)`."""
    room = c.width(ME, SIZE_BODY, False) + 6 if p.me else 0
    name, size = name_line(c, p.name, limit - room)
    c.text(x, y, name, size, NAME, bold=True, anchor="lm")
    if p.me:
        c.text(x + c.width(name, size, True) + 6, y + 2, ME, SIZE_BODY, MUTED, anchor="lm")


def join_fit(c: Canvas, parts, sep: str, size: int, bold: bool, limit: int) -> str:
    """뒤 묶음부터 통째로 뺀다."""
    parts = list(parts)
    while len(parts) > 1 and c.width(sep.join(parts), size, bold) > limit:
        parts.pop()
    return sep.join(parts)


def soften(image: Image.Image) -> Image.Image:
    """칸보다 넓은 그림의 끝을 흐리게 지운다. 수직으로 잘린 자국이 남지 않는다."""
    left, _, right, _ = image.getbbox()
    alpha = Image.new("L", (image.width, 1), 255)
    for i in range(FADE):
        level = 255 * i // FADE
        if left < 150 - BODY_HALF:
            alpha.putpixel((150 - BODY_HALF + i, 0), level)
        if right > 150 + BODY_HALF:
            alpha.putpixel((149 + BODY_HALF - i, 0), level)
    made = image.copy()
    made.putalpha(ImageChops.multiply(image.getchannel("A"), alpha.resize(image.size)))
    return made


def bust(c: Canvas, look: str | None, cx, y, height) -> None:
    """줄 바닥에 닿는 몸. 줄 밖으로 나가는 발끝은 자른다."""
    image = base.picture(look, "A00_E02")
    if image is None:
        layer = Canvas(72, height, IMG_BG)
        layer._silhouette(36, height, 1.4)
        c.image.paste(layer.image, (round((cx - 36) * SCALE), round(y * SCALE)))
        return
    rows = int((height - S1) / BODY_ZOOM)
    image = soften(image)
    body = image.crop((150 - BODY_HALF, 0, 150 + BODY_HALF, image.height))
    top = body.getbbox()[1]
    c.character(image, cx, y + height, zoom=BODY_ZOOM, half=BODY_HALF, height=rows, bottom=top + rows)


def item_text(c: Canvas, item: Item, x, y, height, limit, *, stars=True) -> None:
    """별과 등급 / 잠재 합 / 추옵과 작. 없는 줄은 빼고 가운데로 모은다."""
    lines, big_size = [], SIZE_HERO
    if item.level:
        lines.append(("big", f"특수 반지 {item.level}레벨"))
    else:
        if item.star or item.potential or stars:
            lines.append(("head", ""))
        big, big_size = big_line(c, item.big, limit)
        small = join_fit(c, item.small, " · ", SIZE_TITLE, False, limit)
        if big:
            lines.append(("big", big))
        if small:
            lines.append(("small", small))
    ink = sum(TALL[k] for k, _ in lines)
    between = 7 if len(lines) == 3 else 10
    at = y + (height - ink - between * (len(lines) - 1)) / 2
    for kind, text in lines:
        middle = at + TALL[kind] / 2
        if kind == "big":
            c.text(x, middle, text, big_size, NAME, bold=True, anchor="lm")
        elif kind == "small":
            c.text(x, middle, text, SIZE_TITLE, TEXT, anchor="lm")
        else:
            if item.star:
                c.text(x, middle, f"{item.star}성", SIZE_TITLE, NAME, bold=True, anchor="lm")
            grade_x = x + (STAR_W if stars else 0)
            if item.potential is None and item.additional is None:
                c.text(grade_x, middle, "잠재 없음", SIZE_TITLE, MUTED, anchor="lm")
            else:
                for i, grade in enumerate((item.potential, item.additional)):
                    color = GRADE_COLORS.get(grade, MUTED)
                    c.text(grade_x + i * GRADE_W, middle, grade or "-", SIZE_TITLE, color, bold=True, anchor="lm")
        at += TALL[kind] + between


def render_rows(slot: str, people: list[Person], *, badge: str | None = None) -> Canvas:
    bottom = TOP + len(people) * (ROW + GAP) - GAP
    c = Canvas(WIDTH, bottom + (S3 + BADGE_ROW if badge else S3))
    c.text(S4, TOP / 2, slot, SIZE_NAME, NAME, bold=True, anchor="lm")
    items = [p.item for p in people if p.item]
    stars = any(item.star for item in items)
    if any(item.potential or item.additional for item in items):
        x = TEXT_X + (STAR_W if stars else 0)
        c.text(x, TOP / 2, "잠재", SIZE_TITLE, MUTED, anchor="lm")
        c.text(x + GRADE_W, TOP / 2, "에디셔널", SIZE_TITLE, MUTED, anchor="lm")
    for i, p in enumerate(people):
        y = TOP + i * (ROW + GAP)
        middle = y + ROW / 2
        c.box(S3, y, WIDTH - S3, y + ROW, PX["radius-md"], IMG_BG)
        bust(c, p.look, BODY_CX, y, ROW)
        if p.item is None:
            put_name(c, p, NAME_X, middle, NAME_W)
            c.box(BOX_X, middle - BOX / 2, BOX_X + BOX, middle + BOX / 2, PX["radius-sm"], IMG_BG, outline=LINE)
            c.text(TEXT_X, middle, "끼지 않았어요", SIZE_TITLE, MUTED, anchor="lm")
            continue
        put_name(c, p, NAME_X, middle - 17, NAME_W)
        c.text(NAME_X, middle + 18, short_item(c, p.item.name, NAME_W), SIZE_TITLE, MUTED, anchor="lm")
        put_icon(c, p.item, BOX_X, middle - BOX / 2, BOX)
        item_text(c, p.item, TEXT_X, y, ROW, TEXT_W, stars=stars)
    if badge:
        c.badge(badge)
    return c


# ── 견준 배치 둘 ─────────────────────────────────────────────────────────────


def render_columns(slot: str, people: list[Person]) -> Canvas:
    """숫자 칸 맞춤: 별 / 잠재 합 / 추옵·작을 칸으로 나눠 위아래로 견준다."""
    row, top = 88, 60
    c = Canvas(WIDTH, top + len(people) * (row + S2) - S2 + S4)
    c.text(S4, top / 2, slot, SIZE_NAME, NAME, bold=True, anchor="lm")
    cols = (340, 444, 588)
    for x, text in zip(cols, ("별·등급", "잠재 합", "추옵·작"), strict=True):
        c.text(x, top / 2, text, SIZE_TITLE, MUTED, anchor="lm")
    for i, p in enumerate(people):
        y, it = top + i * (row + S2), p.item
        c.box(S4, y, WIDTH - S4, y + row, PX["radius-md"], IMG_BG)
        c.face(base.picture(p.look, "A00_E02"), S4 + 10, y + 18, 52)
        put_name(c, p, 100, y + row / 2, 164)
        put_icon(c, it, 262, y + 12, 64)
        c.text(cols[0], y + 28, f"{it.star}성", SIZE_NAME, NAME, bold=True, anchor="lm")
        for n, grade in enumerate((it.potential, it.additional)):
            letter = {L: "레", U: "유", E: "에", R: "레"}[grade]
            c.box(cols[0] + n * 40, y + 46, cols[0] + n * 40 + 34, y + 78, 8, GRADE_COLORS[grade])
            c.text(cols[0] + n * 40 + 17, y + 62, letter, SIZE_BODY, DARK, bold=True, anchor="mm")
        for n, text in enumerate(it.big[:2]):
            c.text(cols[1], y + 28 + n * 34, text, SIZE_NAME, NAME, bold=True, anchor="lm")
        for n, text in enumerate(it.small[:2]):
            c.text(cols[2], y + 28 + n * 34, text, SIZE_TITLE, TEXT, anchor="lm")
    return c


def render_grid(slot: str, people: list[Person]) -> Canvas:
    """둘씩 두 줄: 전신이 서고 옆에 장비와 글."""
    w, h, top = (WIDTH - S4 * 2 - S2) / 2, 232, 60
    rows = -(-len(people) // 2)
    c = Canvas(WIDTH, top + rows * (h + S2) - S2 + S4)
    c.text(S4, top / 2, slot, SIZE_NAME, NAME, bold=True, anchor="lm")
    for i, p in enumerate(people):
        x, y, it = S4 + (i % 2) * (w + S2), top + i // 2 * (h + S2), p.item
        c.box(x, y, x + w, y + h, PX["radius-md"], IMG_BG)
        c.character(base.picture(p.look, "A00_E02"), x + 68, y + 172, zoom=2, half=30, height=78)
        wide = c.width(p.name, SIZE_NAME, True) + (c.width(ME, SIZE_BODY, False) + 6 if p.me else 0)
        put_name(c, p, x + 68 - wide / 2, y + 200, 130)
        tx = x + 142
        put_icon(c, it, tx, y + 14, 64)
        c.text(tx + 76, y + 46, f"{it.star}성", SIZE_HERO, NAME, bold=True, anchor="lm")
        gx = tx
        for grade in (it.potential, it.additional):
            c.text(gx, y + 102, grade, SIZE_TITLE, GRADE_COLORS[grade], bold=True, anchor="lm")
            gx += c.width(grade, SIZE_TITLE, True) + 12
        c.text(tx, y + 140, join_fit(c, it.big, " ", SIZE_NAME, True, w - 142 - 8), SIZE_NAME, NAME, bold=True, anchor="lm")
        c.text(tx, y + 184, join_fit(c, it.small, " · ", SIZE_TITLE, False, w - 142 - 8), SIZE_TITLE, TEXT, anchor="lm")
    return c


# ── 예시 값 ──────────────────────────────────────────────────────────────────
# 차례는 전투력이 앞선 순서. 같은 사람은 모든 그림에서 캐릭터, 직업, 장비가 같다
#   지우 돌의정령(히어로) · 도윤 예티(데몬어벤져) · 하늘 주황버섯(제논) · 민지 단풍이(비숍, 나)
#   서준 핑크빈(직업 표에 없는 직업)

JIWOO = Person("지우", "돌의정령", "warrior")
DOYUN = Person("도윤", "예티", "arc")
HANEUL = Person("하늘", "주황버섯", "thief")
MINJI = Person("민지", "단풍이", "mage", me=True)
SEOJUN = Person("서준", "핑크빈", "archer")
FOUR = (JIWOO, DOYUN, HANEUL, MINJI)


def wearing(*items: Item | None, people=FOUR) -> list[Person]:
    return [replace(p, item=item) for p, item in zip(people, items, strict=True)]


WEAPON = wearing(
    # 잠재 보공40 공12 공9, 에디 공12 공9 보공18 / 추옵 보공14 데6
    Item("제네시스 투핸드소드", "sword", 22, L, L, ("보뎀58%", "공42%"), ("1추 보뎀20%", "주흔15%")),
    # 잠재 보공40 공9 공9, 에디 보공18 공9 공9 / 추옵 보공14 / 작 9번에 공 92
    Item("아케인셰이드 데스페라도", "blood", 22, L, L, ("보뎀58%", "공36%"), ("1추 보뎀14%", "공10.2작")),
    # 잠재 보공40 공9 올6, 에디 공9 공6 공6 / 공 추옵 없음, 보공10
    Item("아케인셰이드 에너지체인", "energy", 21, L, U, ("보뎀40%", "공30%", "올6%"), ("보뎀10%", "7/9작")),
    # 잠재 보공30 마9 마6, 에디 마6 마3 / 추옵 보공6 데4
    Item("아케인셰이드 스태프", "staff", 17, U, E, ("보뎀30%", "마24%"), ("2추 보뎀10%", "주흔30%")),
)

# 지우 STR 84 + 올6(60) + 공5(20) = 164급, 작 공72 STR32 / 12 = 6, 2.7
# 하늘 DEX 77 + STR 30 + LUK 30 + 올7(140) + 공5(30) = 307급
# 민지 INT 32 + 올4(40) + 마5(20) = 92급
HAT = wearing(
    Item("에테르넬 나이트헬름", "hat_warrior", 22, L, L, ("쿨감 4초", "STR 19%"), ("164급", "공6 STR2.7작")),
    Item("아케인셰이드 나이트햇", "helm", 21, L, U, ("HP 21%",), ("HP+4,200 공+7", "주흔15%")),
    Item("아케인셰이드 시프햇", "hat_thief", 17, U, E, ("올12%",), ("제논 307급", "9/12작")),
    Item("하이네스 던위치햇", "hat_mage", 18, U, R, ("INT 15%",), ("92급", "주흔30%")),
)

# STR 84 + 올5 + 공5 = 154급 / INT 54 + 올5 + 마4 = 120급
GLOVES = wearing(
    Item("에테르넬 나이트글러브", "glove_gold", 22, L, L, ("크뎀 16%", "STR 20%"), ("154급", "주흔15%")),
    Item("앱솔랩스 메이지글러브", "glove_blue", 17, L, E, ("크뎀 8%", "INT 15%"), ("120급", "5/8작")),
    people=(JIWOO, MINJI),
)

EMBLEM = wearing(
    Item("미트라의 분노 : 전사", "emblem_gold", 0, L, L, ("공42%", "STR 9%")),
    Item("골드 데몬 엠블렘", "emblem_gold", 0, L, U, ("공39%",)),
    Item("실버 메이플리프 엠블렘", "emblem_silver", 0, U, U, ("공24%", "올6%")),
    Item("실버 메이플리프 엠블렘", "emblem_silver", 0, E, None, ("마9%",)),
)

RING = wearing(
    Item("리스트레인트 링", "ring_seed", level=4),
    None,
    Item("실버블라썸 링", "ring_silver", 15, None, None, (), ("주흔30%",)),
    # 직업 표에 없는 직업이라 무엇이 유효한지 몰라 합을 적지 않는다
    Item("마이스터링", "ring_gold", 17, U, E, (), ("주흔30%",)),
    people=(JIWOO, DOYUN, MINJI, SEOJUN),
)
NO_JOB = "서준 님의 직업을 아직 몰라서 잠재 합을 뺐어요"

SUB = wearing(
    Item("메달", "medal", 0, L, L), Item("포스실드", "shield", 0, L, L),
    Item("제어장치", "quiver", 0, U, E), Item("책", "book", 0, E, R),
)

# 긴 이름, 없는 그림, 끼지 않음, 다섯 줄. 값은 모두 여섯 줄 잠재와 추옵 네 줄로 나올 수 있는 조합이다
LONG = "주말에는메이플만하는우리서버길드마스터"
WIDE = "WWMMWWMMWWMM"  # 가장 넓은 영문
YUNA = Person("유나", "와일드보어", "pirate")
EDGE_HAT = [
    # 잠재 쿨감2 쿨감2 DEX12, 에디 DEX7 셋 / DEX 84 + STR·DEX 49 + 올7 + 공7 = 231급 / 12번에 공 76, DEX 32
    Person(LONG, "", None, Item("에테르넬 아처햇", "hat_archer", 21, L, L, ("쿨감 4초", "DEX 33%"), ("231급", "공6.3 DEX2.7작"))),
    HAT[1],
    replace(HAT[2], item=replace(HAT[2].item, icon=None)),
    YUNA,
    HAT[3],
]
EDGE_WEAPON = [
    # 잠재 보공40 공12 공9, 에디 보공18 공9 STR9 / 추옵 보공14 데6 / 9번에 공 93, STR 29
    Person(WIDE, "", None, Item("아케인셰이드 투핸드소드", None, 23, L, L, ("보뎀58%", "공30%", "STR 9%"), ("1추 보뎀20%", "공10.3 STR3.2작"))),
    # 별 0, 작 0 은 적지 않는다. 식에 맞지 않는 추옵은 숫자 그대로
    replace(YUNA, item=Item("라즐리 9형", "sword", 0, U, E, ("보뎀30%", "공24%"), ("공+150 보뎀20%",))),
]


# ── 자세히 ───────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Detail:
    """장비 하나의 옵션. 줄은 짧게 옮긴 넥슨의 옵션이고, 추옵과 작은 (이름, 재료) 다."""

    potential: tuple[str, ...] = ()
    additional: tuple[str, ...] = ()
    flame: tuple[str, str] = ("", "")
    scroll: tuple[str, str] = ("", "")


DETAILS = {
    "제네시스 투핸드소드": Detail(
        ("보공 40%", "공격력 12%", "공격력 9%"), ("공격력 12%", "공격력 9%", "보공 18%"),
        ("1추", "공 182 · 보공 14% · 데미지 6% · 올스탯 6%"), ("9작", "모두 주흔 15%")),
    "아케인셰이드 스태프": Detail(
        ("보공 30%", "마력 9%", "마력 6%"), ("마력 6%", "마력 3%", "최대 MP 5%"),
        ("2추", "마 167 · 보공 6% · 데미지 4%"), ("9작", "모두 주흔 30%")),
    "에테르넬 나이트헬름": Detail(
        ("쿨감 2초", "STR 12%", "쿨감 2초"), ("STR 7%", "공격력 12", "DEX 5%"),
        ("164급", "STR 84 · 올스탯 6% · 공 5"), ("12작", "공 72 · STR 32")),
    "아케인셰이드 나이트햇": Detail(
        ("최대 HP 12%", "최대 HP 9%", "방어력 9%"), ("공격력 12", "DEX 5%", "최대 MP 5%"),
        ("HP 4,200", "공 7"), ("12작", "모두 주흔 15%")),
    "아케인셰이드 시프햇": Detail(
        ("올스탯 6%", "STR 9%", "LUK 9%"), ("공격력 10", "INT 4%", "최대 HP 3%"),
        ("제논 307급", "DEX 77 · STR 30 · LUK 30 · 올스탯 7% · 공 5"), ("9/12작", "모두 주흔 30%")),
    "하이네스 던위치햇": Detail(
        ("INT 9%", "INT 6%", "최대 MP 6%"), ("마력 6", "DEX 2%", "이동속도 4"),
        ("92급", "INT 32 · 올스탯 4% · 마 5"), ("12작", "모두 주흔 30%")),
    "실버블라썸 링": Detail(scroll=("3작", "모두 주흔 30%")),
    "마이스터링": Detail(
        ("DEX 9%", "올스탯 6%", "피격 시 5% 확률로 2초간 무적"), ("9레벨당 DEX 1", "공격력 10", "DEX 4%"),
        scroll=("2작", "모두 주흔 30%")),
}
D_TOP, D_ROW = 56, 208
D_NAME_X, D_NAME_W = 32, 200
D_POT, D_ADD, D_W = 248, 510, 238
D_STEP = 30


def two_lines(c: Canvas, name: str, limit: int) -> list[str]:
    """아이템의 전체 이름을 두 줄까지. 넘치면 둘째 줄 끝에 말줄임표."""
    words, first = c.printable(name).split(), ""
    while words and c.width(f"{first} {words[0]}".strip(), SIZE_TITLE, False) <= limit:
        first = f"{first} {words.pop(0)}".strip()
    if not first:
        return [c.fit(name, SIZE_TITLE, False, limit)]
    return [first, c.fit(" ".join(words), SIZE_TITLE, False, limit)] if words else [first]


def detail_line(c: Canvas, x, y, label, head, rest, right) -> None:
    c.text(x, y, label, SIZE_BODY, MUTED, anchor="lm")
    x += 48
    c.text(x, y, head, SIZE_TITLE, NAME, bold=True, anchor="lm")
    x += c.width(head, SIZE_TITLE, True) + 12
    size = SIZE_TITLE if c.width(rest, SIZE_TITLE, False) <= right - x else SIZE_BODY
    if c.width(rest, size, False) > right - x:
        rest = rest.replace("올스탯", "올").replace(" · ", " ")
    c.text(x, y, c.fit(rest, size, False, right - x), size, TEXT, anchor="lm")


def options(c: Canvas, x, y, grade, lines, width) -> None:
    if grade is None:
        c.text(x, y, "없음", SIZE_TITLE, MUTED, anchor="lm")
        return
    c.text(x, y, grade, SIZE_TITLE, GRADE_COLORS[grade], bold=True, anchor="lm")
    for i, line in enumerate(lines, 1):
        c.text(x, y + D_STEP * i, c.fit(line, SIZE_TITLE, False, width), SIZE_TITLE, TEXT, anchor="lm")


def render_detail(slot: str, people: list[Person]) -> Canvas:
    """사람마다 한 칸. 왼쪽에 누구의 무엇인지, 오른쪽에 잠재 세 줄, 에디셔널 세 줄, 추옵, 작."""
    c = Canvas(WIDTH, D_TOP + len(people) * (D_ROW + S2) - S2 + S3)
    c.text(S4, D_TOP / 2, slot, SIZE_NAME, NAME, bold=True, anchor="lm")
    if any(p.item and not p.item.level for p in people):
        c.text(D_POT, D_TOP / 2, "잠재", SIZE_TITLE, MUTED, anchor="lm")
        c.text(D_ADD, D_TOP / 2, "에디셔널", SIZE_TITLE, MUTED, anchor="lm")
    for i, p in enumerate(people):
        y, right = D_TOP + i * (D_ROW + S2), WIDTH - S3 - S2
        c.box(S3, y, WIDTH - S3, y + D_ROW, PX["radius-md"], IMG_BG)
        put_name(c, p, D_NAME_X, y + 28, D_NAME_W)
        if p.item is None:
            c.text(D_POT, y + D_ROW / 2, "끼지 않았어요", SIZE_TITLE, MUTED, anchor="lm")
            continue
        it, more = p.item, DETAILS.get(p.item.name, Detail())
        put_icon(c, it, D_NAME_X, y + 54, 72)
        if it.star:
            c.text(D_NAME_X + 86, y + 90, f"{it.star}성", SIZE_NAME, NAME, bold=True, anchor="lm")
        for n, line in enumerate(two_lines(c, it.name, D_NAME_W)):
            c.text(D_NAME_X, y + 150 + n * 30, line, SIZE_TITLE, MUTED, anchor="lm")
        if it.level:
            c.text(D_POT, y + D_ROW / 2, f"특수 반지 {it.level}레벨", SIZE_HERO, NAME, bold=True, anchor="lm")
            continue
        options(c, D_POT, y + 26, it.potential, more.potential, D_W)
        options(c, D_ADD, y + 26, it.additional, more.additional, D_W)
        c.box(D_POT, y + 134, right, y + 135, 0, LINE)
        rows = [(name, *line) for name, line in (("추옵", more.flame), ("작", more.scroll)) if line[0]]
        for n, row in enumerate(rows):
            detail_line(c, D_POT, y + 156 + n * 30, *row, right)
    return c


def render_detail_beside(slot: str, people: list[Person]) -> Canvas:
    """견준 배치: 두 사람을 왼쪽과 오른쪽에."""
    w, h = (WIDTH - S3 * 2 - S2) / 2, 500
    c = Canvas(WIDTH, D_TOP + h + S3)
    c.text(S4, D_TOP / 2, slot, SIZE_NAME, NAME, bold=True, anchor="lm")
    for i, p in enumerate(people):
        x, y, it, more = S3 + i * (w + S2), D_TOP, p.item, DETAILS[p.item.name]
        c.box(x, y, x + w, y + h, PX["radius-md"], IMG_BG)
        put_icon(c, it, x + 14, y + 14, 72)
        put_name(c, p, x + 98, y + 34, w - 180)
        c.text(x + w - 14, y + 34, f"{it.star}성", SIZE_TITLE, NAME, bold=True, anchor="rm")
        c.text(x + 98, y + 68, c.fit(it.name, SIZE_TITLE, False, w - 112), SIZE_TITLE, MUTED, anchor="lm")
        for n, (label, grade, lines) in enumerate((("잠재", it.potential, more.potential), ("에디셔널", it.additional, more.additional))):
            top = y + 118 + n * 134
            c.text(x + w - 14, top, label, SIZE_BODY, MUTED, anchor="rm")
            options(c, x + 14, top, grade, lines, w - 28)
        for n, (head, rest) in enumerate((more.flame, more.scroll)):
            c.text(x + 14, y + 390 + n * 60, head, SIZE_TITLE, NAME, bold=True, anchor="lm")
            c.text(x + 14, y + 418 + n * 60, c.fit(rest, SIZE_BODY, False, w - 28), SIZE_BODY, TEXT, anchor="lm")
    return c


def detail_alternatives() -> Image.Image:
    """휴대폰은 폭 340, PC 는 550×350 안에 들어가게 줄인 크기."""
    cards = (
        ("둘씩 위아래 (고름)", render_detail("모자", [HAT[0], HAT[3]]).image),
        ("둘씩 나란히", render_detail_beside("모자", [HAT[0], HAT[3]]).image),
        ("네 명 한 장", render_detail("모자", HAT).image),
    )
    c = Canvas(24 * 4 + 550 * 3, 930, CHAT)
    for i, (title, card) in enumerate(cards):
        x = 24 + i * 574
        c.text(x, 16, title, 22, WHITE, bold=True, anchor="la")
        c.text(x, 50, "PC", 16, MUTED, anchor="la")
        base.paste(c, card, x, 76, min(550, 350 * card.width / card.height))
        c.text(x, 448, "휴대폰 폭 340", 16, MUTED, anchor="la")
        base.paste(c, card, x, 474, 340)
    return c.image


# ── 자랑 카드 ────────────────────────────────────────────────────────────────

BRAG_X, BRAG_H = 290, 276
BRAG_TILE, BRAG_ICON, BRAG_TEXT = 128, 104, 424


def render_brag(person: Person) -> Canvas:
    """왼쪽 전신, 오른쪽 290 부터 별명, 아이템 전체 이름, 줄 화면의 글 세 줄."""
    item = person.item
    c = Canvas(WIDTH, BRAG_H)
    pose = "A06_E09" if person.look == "archer" else "A00_E09"
    c.character(base.picture(person.look, pose), 150, BRAG_H - S4, zoom=3, half=44, height=78)
    room = WIDTH - S4 - BRAG_X
    c.text(BRAG_X, 26, c.fit(person.name, SIZE_NAME, True, room), SIZE_NAME, NAME, bold=True, anchor="la")
    c.text(BRAG_X, 70, c.fit(item.name, SIZE_TITLE, False, room), SIZE_TITLE, TEXT, anchor="la")
    y = BRAG_H - S4 - BRAG_TILE
    c.box(BRAG_X, y, WIDTH - S3, y + BRAG_TILE, PX["radius-md"], IMG_BG)
    middle = y + BRAG_TILE / 2
    put_icon(c, item, BRAG_X + 12, middle - BRAG_ICON / 2, BRAG_ICON)
    item_text(c, item, BRAG_TEXT, y, BRAG_TILE, WIDTH - S3 - S2 - BRAG_TEXT, stars=item.star > 0)
    return c


def with_note(card: Canvas, *lines: str) -> Image.Image:
    """카드와 그 밑의 디스코드 글."""
    size, step = 24, 38
    c = Canvas(WIDTH, round(card.image.height / SCALE) + 32 + step * len(lines) + 22, CHAT)
    c.image.paste(card.image, (0, 0))
    y = card.image.height / SCALE + 16
    wide = max(c.width(line, size, False) for line in lines) + 56
    c.box(0, y, wide, y + step * len(lines) + 22, 8, NEUTRAL)
    c.box(8, y, wide, y + step * len(lines) + 22, 8, EMBED, corners=(False, True, True, False))
    for i, line in enumerate(lines):
        c.text(32, y + 11 + step * i + step / 2, line, size, TEXT, anchor="lm")
    return c.image


# ── 디스코드 화면 흉내 ───────────────────────────────────────────────────────

PHONE = 422  # 카드가 340 으로 보이는 폭
CHAT, EMBED, WHITE, BLURPLE = base.CHAT, base.EMBED, base.WHITE, base.BLURPLE
FOOTER = "09:40 기준 · NEXON Open API"
BUTTONS = ["이전", "*다음", "자세히", "돌아가기"]
SHEET = (36, 37, 41)


def phone(paint, w=PHONE, height=2600) -> Canvas:
    """위에 채널 이름, 아래로 메시지. paint(c, y) 는 끝난 y 를 돌려준다."""
    c = Canvas(w, height, CHAT)
    c.box(0, 0, w, 48, 0, SHEET)
    c.text(18, 24, "#", 20, MUTED, bold=True, anchor="lm")
    c.text(38, 24, "메이플-친구들", 16, WHITE, bold=True, anchor="lm")
    bottom = paint(c, 56)
    c.image = c.image.crop((0, 0, w * SCALE, round((bottom + 10) * SCALE)))
    c.draw = ImageDraw.Draw(c.image)
    return c


def put(c: Canvas, image, x, y, w=None) -> float:
    return y + base.paste(c, image, x, y, w or image.width / SCALE)


def select(c: Canvas, x, y, right, text) -> float:
    c.box(x, y, right, y + 40, 8, IMG_BG)
    c.text(x + 12, y + 20, text, 15, TEXT, anchor="lm")
    ax, ay = (right - 20) * SCALE, (y + 20) * SCALE
    c.draw.line([(ax - 10, ay - 5), (ax, ay + 5), (ax + 10, ay - 5)], TEXT, 4)
    return y + 48


def compare_message(c: Canvas, y, card: Canvas, slot: str | None, buttons=BUTTONS, note=FOOTER) -> float:
    y = put(c, base.message(PHONE, card=card.image, embed=(NEUTRAL, note, None)), 0, y) - 6
    if slot:
        y = select(c, 68, y, PHONE - 14, slot)
    return base.button_rows(c, [buttons], 68, y, PHONE - 82)


def phone_compare() -> Canvas:
    return phone(lambda c, y: compare_message(c, y, render_rows("무기", WEAPON), "무기"))


MENU = ("무기", "보조무기", "엠블렘", "모자", "상의", "하의", "신발", "장갑", "망토", "어깨장식", "얼굴장식", "눈장식")


def phone_menu() -> Canvas:
    """디스코드 휴대폰 앱처럼 메뉴가 아래에서 올라온다."""
    c = phone_compare()
    w, h, row = PHONE, 860, 48
    screen = Canvas(w, h, CHAT)
    screen.image.paste(c.image, (0, 0))
    screen.image = Image.blend(screen.image, Image.new("RGB", screen.image.size, (0, 0, 0)), 0.55)
    screen.draw = ImageDraw.Draw(screen.image)
    top = 268
    screen.box(0, top, w, h + 20, 16, SHEET)
    screen.box(w / 2 - 18, top + 8, w / 2 + 18, top + 12, 2, LINE)
    screen.text(w / 2, top + 36, "부위 고르기", 16, WHITE, bold=True, anchor="mm")
    y = top + 60
    screen.box(14, y, w - 14, h + 20, 12, EMBED)
    for i, slot in enumerate(MENU):
        screen.text(30, y + row / 2, slot, 16, WHITE, bold=True, anchor="lm")
        cx, cy = w - 40, y + row / 2
        screen.dot(cx, cy, 10, BLURPLE if i == 0 else MUTED)
        screen.dot(cx, cy, 4 if i == 0 else 8, WHITE if i == 0 else EMBED)
        screen.box(30, y + row - 1, w - 30, y + row, 0, LINE)
        y += row
    return screen


def app_head(c: Canvas, y, name="메이트") -> float:
    mascot = Image.open("site/public/mascot.png").convert("RGBA")
    base.paste(c, mascot, 14, y + 14, 40)
    c.text(68, y + 14, name, 16, WHITE, bold=True, anchor="la")
    c.box(122, y + 15, 150, y + 32, 4, BLURPLE)
    c.text(136, y + 23.5, "앱", 11, WHITE, bold=True, anchor="mm")
    return y + 42


def phone_detail() -> Canvas:
    """`자세히` 를 누른 민지에게만 보이는 그림. 친구 하나와 나."""

    def paint(c, y):
        buttons = ["이전 친구", "다음 친구", "*내 모자 자랑하기"]
        y = compare_message(c, y, render_detail("모자", [HAT[0], HAT[3]]), None, buttons)
        c.text(68, y + 2, "나만 볼 수 있어요 · 메시지 닫기", 13, MUTED, anchor="la")
        return y + 20

    return phone(paint)


# 지우의 모자 하나로 소식 → 내 것과 비교 → 자랑이 이어진다

STAR_NEWS = news.Feat("star", JIWOO.name, JIWOO.character, JIWOO.look, HAT[0].item.name, HAT[0].item.star)
ONLY = "참여한 친구 5명이 낀 모자 중 22성 이상은 이것뿐이에요"


def phone_news() -> Canvas:
    embeds = [(STAR_NEWS.title, f"{STAR_NEWS.item}\n{ONLY}", news.card(STAR_NEWS))]

    def paint(c, y):
        return put(c, news.message(PHONE, embeds, ["*내 것과 비교", "비교하기", "내 설정"]), 0, y)

    return phone(paint)


class Rolled(news.Feat):
    """몇 번 만에 띄웠는지 아는 레전드리."""

    @property
    def first(self) -> str:
        return "43번 만에 레전드리!"


def phone_legend() -> Canvas:
    feat = Rolled("legend", HANEUL.name, HANEUL.character, HANEUL.look, "아케인셰이드 완드")
    embeds = [(feat.title, f"{feat.item}{feat.tail}\n유니크에서 43번 만에 올렸어요", news.card(feat))]

    def paint(c, y):
        return put(c, news.message(PHONE, embeds, ["*내 것과 비교", "비교하기", "내 설정"]), 0, y)

    return phone(paint)


def luck(tierups: int) -> Image.Image:
    """강화 운 시상대. tierups = 0 이면 별명만 남는다."""
    mock = module("luck_mock", "docs/mockups/luck/draw.py")
    return mock.podium(
        mock.stand("돌의정령", 2, 21),
        mock.stand("주황버섯", 1, 8, 2 * tierups),
        mock.stand("단풍이", 3, 91, tierups, me=True),
    )


def phone_mine() -> Canvas:
    """소식의 `내 것과 비교` 를 누른 민지에게만 보이는 답. 첫 줄 주인공, 둘째 줄 나."""
    note = "지우 님이 22성에 성공한 모자예요\n21:06 기준 · NEXON Open API"

    def paint(c, y):
        y = compare_message(c, y, render_rows("모자", [HAT[0], HAT[3]]), "모자", ["이전", "*다음", "자세히", "비교하기"], note)
        c.text(68, y + 2, "나만 볼 수 있어요 · 메시지 닫기", 13, MUTED, anchor="la")
        return y + 20

    return phone(paint)


def reaction(kind: str) -> Image.Image:
    """직접 그린 단순한 반응 그림 (디스코드 이모지가 아니다)."""
    big = Image.new("RGBA", (160, 160), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    if kind == "heart":
        d.ellipse((12, 24, 84, 96), RED)
        d.ellipse((76, 24, 148, 96), RED)
        d.polygon([(19, 78), (141, 78), (80, 146)], RED)
    elif kind == "star":
        from math import cos, pi, sin

        at = [(80 + r * sin(k * pi / 5), 84 - r * cos(k * pi / 5)) for k in range(10) for r in [74 if k % 2 == 0 else 32]]
        d.polygon(at, GOLD)
    else:
        d.ellipse((8, 8, 152, 152), GOLD)
        d.ellipse((46, 52, 64, 78), INK)
        d.ellipse((96, 52, 114, 78), INK)
        d.chord((42, 60, 118, 128), 0, 180, INK)
    return big.resize((40, 40), Image.Resampling.LANCZOS)


def friend(c: Canvas, y, name, look, text, at) -> float:
    c.face(base.picture(look, "A00_E09"), 14, y + 10, 40, radius=20)
    c.text(68, y + 10, name, 16, WHITE, bold=True, anchor="la")
    c.text(68 + c.width(name, 16, True) + 8, y + 14, at, 12, MUTED, anchor="la")
    c.text(68, y + 33, text, 15, TEXT, anchor="la")
    return y + 60


def phone_brag() -> Canvas:
    """임베드 없이 본문과 첨부 카드. 휴대폰에서 카드가 폭을 다 쓴다."""

    def paint(c, y):
        y = app_head(c, y)
        c.text(68, y, f"{JIWOO.name} 님이 모자를 자랑해요", 16, WHITE, bold=True, anchor="la")
        c.text(68, y + 23, "21:12 기준 · NEXON Open API", 13, MUTED, anchor="la")
        y += 46
        y += base.paste(c, render_brag(HAT[0]).image, 68, y, PHONE - 82) + 8
        y = base.button_rows(c, [["*내 것과 비교"]], 68, y, PHONE - 82)
        x = 68
        for kind, count, mine in (("heart", 3, True), ("star", 2, False), ("smile", 1, False)):
            c.box(x, y, x + 54, y + 30, 8, (55, 58, 90) if mine else EMBED, outline=BLURPLE if mine else None)
            put(c, reaction(kind), x + 9, y + 5, 20)
            c.text(x + 40, y + 15, str(count), 14, WHITE if mine else TEXT, bold=True, anchor="mm")
            x += 62
        y = friend(c, y + 34, HANEUL.name, HANEUL.look, "쿨감 두 줄 부럽다 축하해!", "21:13")
        return friend(c, y, SEOJUN.name, SEOJUN.look, "나도 이번 주에 모자 해야지", "21:14")

    return phone(paint)


# ── 저장, 재기 ───────────────────────────────────────────────────────────────


def before_card() -> bytes:
    """지금 카드: 레포의 render_items 를 그대로 부른다."""
    def look(p):
        path = REPO / f"site/scripts/characters/{p.look}_A00_E02.png"
        return path.read_bytes()

    def gear(item):
        return before.Gear(icon_png(item.icon), item.star, item.potential, item.additional)

    people = [
        before.Wearer(w.character, look(w), [gear(p.item) for p in (w, s, e)], w.me)
        for w, s, e in zip(WEAPON, SUB, EMBLEM, strict=True)
    ]
    return before.render_items(("무기", "보조무기", "엠블렘"), people)


def save(name: str, card) -> None:
    started = time.perf_counter()
    made = card() if callable(card) else card
    data = made if isinstance(made, bytes) else None
    path = OUT / f"{name}.png"
    if isinstance(made, Canvas):
        data = made.png()
    if data:
        path.write_bytes(data)
    else:
        made.save(path, optimize=True)
    spent = time.perf_counter() - started
    size = Image.open(path).size
    print(f"{path.name:20} {size[0]}x{size[1]} {path.stat().st_size / 1024:4.0f}KB {spent:.2f}초")


def full(card: Canvas) -> Image.Image:
    return card.image  # 디스코드 색은 200색으로 줄이면 섞인다


def stack(*cards: Canvas) -> Image.Image:
    gap = 32
    made = Image.new("RGB", (cards[0].image.width, sum(c.image.height for c in cards) + gap * (len(cards) - 1)), CHAT)
    y = 0
    for c in cards:
        made.paste(c.image, (0, y))
        y += c.image.height + gap
    return made


def alternatives() -> Image.Image:
    cards = [render(slot, people).image for render in (render_rows, render_columns, render_grid) for slot, people in [("무기", WEAPON)]]
    c = Canvas(24 * 4 + 340 * 3, 580, CHAT)
    for i, (title, card) in enumerate(zip(("사람마다 글 세 줄 (고름)", "숫자 칸 맞춤", "둘씩 두 줄"), cards, strict=True)):
        x = 24 + i * 364
        c.text(x, 16, title, 18, WHITE, bold=True, anchor="la")
        c.text(x, 42, "휴대폰 폭 340", 13, MUTED, anchor="la")
        y = 64 + base.paste(c, card, x, 64, 340)
        c.text(x, y + 14, "휴대폰 폭 310", 13, MUTED, anchor="la")
        base.paste(c, card, x, y + 36, 310)
    return c.image


def measure() -> None:
    c = Canvas(10, 10)
    print("글 칸", TEXT_W, "/ 이름 칸", NAME_W, "/ 자랑 칸", WIDTH - S3 - S2 - BRAG_TEXT)
    for text in ("보뎀58% 공42%", "보뎀40% 공30% 올6%", "보뎀58% 공30% STR 9%", "쿨감 4초 STR 19%",
                 "쿨감 4초 DEX 33%", "크뎀 16% STR 20%", "HP 21%", "올12%", "특수 반지 4레벨"):
        print(f"  잠재 합 32 굵게  {text:24} {c.width(text, SIZE_HERO, True):4.0f}  28 굵게 {c.width(text, SIZE_NAME, True):4.0f}")
    for text in ("1추 보뎀20% · 주흔15%", "1추 보뎀20% · 공10.3 STR3.2작", "공+150 보뎀20% · 주흔15%", "공+150 보뎀20% · 공10.3 STR3.2작",
                 "보뎀10% · 7/9작", "164급 · 공6 STR2.7작", "231급 · 공6.3 DEX2.7작", "제논 307급 · 9/12작",
                 "HP+4,200 공+7 · 주흔15%", "HP+4,200 공+7 · 공6.3 HP170.5작"):
        print(f"  추옵 · 작 24    {text:24} {c.width(text, SIZE_TITLE, False):4.0f}")
    print(f"  별 24 굵게 30성 {c.width('30성', SIZE_TITLE, True):.0f}, 등급 24 굵게 레전드리 {c.width('레전드리', SIZE_TITLE, True):.0f}")
    print(f"  (나) 20 {c.width(ME, SIZE_BODY, False):.0f}")
    for text in ("가나다라마바", WIDE, LONG, "지우", "mapleknight7"):
        print(f"  이름 28 굵게    {text:24} {c.width(text, SIZE_NAME, True):4.0f} → {name_line(c, text, NAME_W)}")
    for text in ("아케인셰이드 투핸드소드", "에테르넬 나이트헬름", "루즈 컨트롤 머신 마크", "미트라의 분노 : 전사", "거대한 공포",
                 "골드 메이플리프 엠블렘", "제네시스 투핸드소드", "커맨더 포스 이어링", "도미네이터 펜던트", "고귀한 이피아의 반지", "창세의 뱃지", "리스트레인트 링"):
        print(f"  아이템 24       {text:24} {c.width(text, SIZE_TITLE, False):4.0f} → {short_item(c, text, NAME_W)}")


SHOTS = {
    "alternatives": alternatives,
    "before-4": before_card,
    "weapon-4": lambda: render_rows("무기", WEAPON),
    "hat-4": lambda: render_rows("모자", HAT),
    "gloves-2": lambda: render_rows("장갑", GLOVES),
    "emblem-4": lambda: render_rows("엠블렘", EMBLEM),
    "ring-4": lambda: with_note(render_rows("반지1", RING), NO_JOB, FOOTER),
    "edge": lambda: stack(render_rows("모자", EDGE_HAT), render_rows("무기", EDGE_WEAPON, badge="챌린저스")),
    "brag": lambda: stack(render_brag(WEAPON[0]), render_brag(HAT[1])),
    "detail-2": lambda: render_detail("모자", [HAT[0], HAT[3]]),
    "detail-weapon": lambda: render_detail("무기", [WEAPON[0], WEAPON[3]]),
    "detail-edge": lambda: stack(render_detail("모자", [HAT[2], HAT[1]]), render_detail("반지1", [RING[0], RING[2]]), render_detail("반지2", [RING[3], RING[1]])),
    "detail-alternatives": detail_alternatives,
    "phone-compare": lambda: full(phone_compare()),
    "phone-menu": lambda: full(phone_menu()),
    "phone-detail": lambda: full(phone_detail()),
    "phone-news": lambda: full(phone_news()),
    "phone-legend": lambda: full(phone_legend()),
    "luck-now": lambda: luck(1),
    "luck-after": lambda: luck(0),
    "phone-mine": lambda: full(phone_mine()),
    "phone-brag": lambda: full(phone_brag()),
}


if __name__ == "__main__":
    picked = sys.argv[1:] or [*SHOTS, "measure"]
    for key in picked:
        measure() if key == "measure" else save(key, SHOTS[key])
