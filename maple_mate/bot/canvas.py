"""결과 카드의 공통 도화지 — 어두운 무대, 금속, 빛, 글자 (순수 렌더, `asyncio.to_thread` 호출 전제, ADR-0033).

좌표는 논리 픽셀이고 실제 이미지는 `SCALE` 배다. 캐릭터는 넥슨 이미지(300×300 투명 PNG)에서 몸만
잘라 도트 그대로 키우고, 오른쪽을 보게 뒤집는다. 그림을 못 받은 자리는 실루엣으로 채운다.
"""

from __future__ import annotations

import io
import math
import re
import unicodedata
from collections.abc import Sequence
from functools import lru_cache
from itertools import groupby, pairwise
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageOps

from .tokens import COLOR, PX, RGB

# ── 토큰 (값은 site/app/tokens.css, 쓰는 곳은 DESIGN.md) ─────────────────────
PANEL = COLOR["panel"]  # 바탕의 위쪽
IMG_BG = COLOR["bg"]  # 바탕의 아래쪽
TILE = COLOR["tile"]
TRACK = COLOR["track"]  # 막대의 빈 곳
LINE = COLOR["line"]
NAME = COLOR["name"]
TEXT = COLOR["text"]
MUTED = COLOR["muted"]
_SHADE, _LIGHT = COLOR["shade"], COLOR["light"]
_SILHOUETTE = COLOR["silhouette"]

SIZE_NOTE = PX["size-note"]
SIZE_BODY = PX["size-body"]
SIZE_TITLE = PX["size-title"]
SIZE_NAME = PX["size-name"]
SIZE_VALUE = PX["size-value"]
SIZE_BIG = PX["size-big"]
SIZE_MOMENT = PX["size-moment"]
SIZE_HERO = PX["size-hero"]
WIDTH = PX["width"]
PAD = PX["space-4"]  # 카드 안쪽 여백
LONGEST = 200  # 그릴지 보는 글자 수. 넥슨이 아주 긴 이름을 줘도 카드가 늦어지지 않는다

Tint = tuple[RGB, RGB, RGB]  # 밝은 쪽 → 어두운 쪽


def tint(name: str) -> Tint:
    """토큰 세 단계. 예: `gold` → 밝은 금, 금, 어두운 금."""
    return COLOR[f"{name}-light"], COLOR[name], COLOR[f"{name}-dark"]


ACCENT = tint("accent")  # 그 화면에서 강조할 하나
NEUTRAL = tint("neutral")
GOLD, SILVER, BRONZE = tint("gold"), tint("silver"), tint("bronze")
LEGEND, DESTROY = tint("legend"), tint("destroy")
METAL = {1: GOLD, 2: SILVER, 3: BRONZE}  # 순위 → 금속

# 잠재 등급 → 색
GRADE_COLORS: dict[str, RGB] = {
    "레전드리": COLOR["grade-legendary"],
    "유니크": COLOR["grade-unique"],
    "에픽": COLOR["grade-epic"],
    "레어": COLOR["grade-rare"],
}

_FONTS = Path(__file__).parent / "assets" / "fonts"
# 프리텐다드에 없는 한자를 그리는 글꼴. 없는 컴퓨터에서는 그 글자를 뺀다.
_HANJA = (
    "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",  # debian fonts-nanum
    "/Library/Fonts/NanumGothicBold.ttf",
    "/System/Library/Fonts/AppleSDGothicNeo.ttc",
)

SCALE = 2
_BODY_X = 150  # 원본 300×300 에서 캐릭터 몸 중심
_FACE_Y = 153  # 원본에서 얼굴 중심
_CHIN_Y = 172  # 원본에서 턱
_HOOD_TALL = 68  # 그림이 없는 캐릭터의 키
_UNITS = {SIZE_HERO: SIZE_VALUE, SIZE_MOMENT: SIZE_VALUE, SIZE_BIG: SIZE_NAME}


# ── 글꼴 ────────────────────────────────────────────────────────────────────


@lru_cache(maxsize=None)
def _load_font(size: int, weight: str) -> ImageFont.FreeTypeFont:
    # 기본값은 시스템에 libfribidi 가 있는지에 따라 글자 자리가 달라진다 (#98).
    basic = ImageFont.Layout.BASIC
    if weight != "Hanja":
        path = _FONTS / f"Pretendard-{weight}.otf"
        return ImageFont.truetype(str(path), size, layout_engine=basic)
    for path in _HANJA:
        try:
            return ImageFont.truetype(path, size, layout_engine=basic)
        except OSError:
            continue
    return _load_font(size, "Bold")


@lru_cache(maxsize=4096)
def _drawn_by(letter: str) -> str | None:
    """이 글자를 그릴 글꼴. 프리텐다드면 빈 글, 한자 글꼴이면 `Hanja`, 둘 다 없으면 None."""
    for weight in ("Bold", "Hanja"):
        font = _load_font(20, weight)
        if bytes(font.getmask(letter)) != bytes(font.getmask("\U0010ffff")):
            return "" if weight == "Bold" else weight
    return None


def _runs(text: str, size: int, bold: bool) -> list[tuple]:
    """[(글, 글꼴)]. 큰 글은 굵게, 나머지는 보통이나 조금 굵게."""
    weight = "Bold" if bold and size >= SIZE_BIG else "SemiBold" if bold else "Medium"
    return [
        ("".join(letters), _load_font(size * SCALE, other or weight))
        for other, letters in groupby(text, lambda letter: _drawn_by(letter) or "")
    ]


# ── 색 ──────────────────────────────────────────────────────────────────────


def mix(a: RGB, b: RGB, part: float) -> RGB:
    return tuple(round(x + (y - x) * part) for x, y in zip(a, b, strict=True))


def ramp(colors: Sequence[RGB], width: int, height: int, angle: int = 90) -> Image:
    """색을 고르게 잇는 그라데이션. angle 90 은 위 → 아래, 0 은 왼쪽 → 오른쪽."""
    steps, last = 256, len(colors) - 1
    strip = Image.new("RGB", (1, steps))
    for i in range(steps):
        t = i / (steps - 1) * last
        j = min(int(t), last - 1)
        strip.putpixel((0, i), mix(colors[j], colors[j + 1], t - j))
    size = max(1, width), max(1, height)
    if angle == 90:
        return strip.resize(size, Image.Resampling.BICUBIC)
    if angle == 0:
        turned = strip.transpose(Image.Transpose.ROTATE_90)
        return turned.resize(size, Image.Resampling.BICUBIC)
    side = math.ceil(math.hypot(*size))
    turned = strip.resize((side, side), Image.Resampling.BICUBIC)
    turned = turned.rotate(90 - angle, Image.Resampling.BICUBIC)
    left, top = (side - size[0]) // 2, (side - size[1]) // 2
    return turned.crop((left, top, left + size[0], top + size[1]))


@lru_cache(maxsize=1)
def _halo() -> Image.Image:
    """가운데에서 바깥으로 옅어지는 빛 (512×512)."""
    light = Image.radial_gradient("L").resize((512, 512), Image.Resampling.BICUBIC)
    return light.point(lambda v: round(max(0, 1 - v / 181) ** 2 * 255))


@lru_cache(maxsize=32)
def _mask(width: int, height: int, radius: int, corners: tuple) -> Image.Image:
    """모서리가 매끈한 둥근 네모."""
    fine = 3
    mask = Image.new("L", (width * fine, height * fine))
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, mask.width - 1, mask.height - 1), radius * fine, 255, corners=corners
    )
    return mask.resize((width, height), Image.Resampling.LANCZOS)


# ── 캐릭터 그림 ─────────────────────────────────────────────────────────────


def load_character(png: bytes | None) -> Image.Image | None:
    """캐릭터 PNG → RGBA. 없거나 깨졌거나 비어 있으면 None(실루엣으로 대신한다)."""
    if png is None:
        return None
    try:
        image = Image.open(io.BytesIO(png)).convert("RGBA")
    except Exception:  # Pillow 는 깨진 파일에 SyntaxError·EOFError 도 던진다
        return None
    return image if image.getbbox() else None


def span(images: Sequence[Image.Image], half: int) -> tuple[int, int] | None:
    """여러 장에서 좌우 half 폭 안의 (머리 끝, 발) y(원본 px). 그 폭이 모두 비었으면 None."""
    boxes = [
        image.crop((_BODY_X - half, 0, _BODY_X + half, image.height)).getbbox()
        for image in images
    ]
    found = [box for box in boxes if box]
    if not found:
        return None
    return min(box[1] for box in found), max(box[3] for box in found)


def fade_sides(image: Image.Image, half: int) -> Image.Image:
    """좌우 half 폭을 넘는 그림(날개, 긴 머리)의 양 끝 10px(원본)을 점점 투명하게. 자른 자국이 남지 않는다.

    빈 그림은 `load_character` 가 거른다.
    """
    left, _, right, _ = image.getbbox()
    start, end, reach = _BODY_X - half, _BODY_X + half, 10
    if left >= start and right <= end:
        return image
    alpha = Image.new("L", (image.width, 1), 255)
    draw = ImageDraw.Draw(alpha)
    for i in range(reach):
        if left < start:
            draw.point((start + i, 0), 255 * i // reach)
        if right > end:
            draw.point((end - 1 - i, 0), 255 * i // reach)
    faded = image.copy()
    alpha = alpha.resize(image.size)
    faded.putalpha(ImageChops.multiply(image.getchannel("A"), alpha))
    return faded


class Canvas:
    """무대 한 장. lights 는 바탕에 번지는 빛 (x, y, 반지름, 세기)."""

    def __init__(
        self,
        width: int,
        height: int,
        lights: Sequence[tuple[float, float, float, float]] = ((390, 40, 420, 0.1),),
    ) -> None:
        size = round(width * SCALE), round(height * SCALE)
        self.image = ramp((PANEL, IMG_BG), *size)
        self.draw = ImageDraw.Draw(self.image)
        for x, y, radius, power in lights:
            self.glow(x, y, radius, _LIGHT, power)

    def copy(self) -> Canvas:
        """같은 그림 위에 이어 그릴 새 도화지."""
        other = Canvas.__new__(Canvas)
        other.image = self.image.copy()
        other.draw = ImageDraw.Draw(other.image)
        return other

    @property
    def height(self) -> int:
        return self.image.height // SCALE

    # ── 빛과 도형 ───────────────────────────────────────────────────────────

    def glow(self, x, y, radius, color: RGB, power: float, high=None) -> None:
        """번지는 빛이나 그림자. high 를 주면 세로 반지름이 다르다."""
        size = round(radius * 2 * SCALE), round((high or radius) * 2 * SCALE)
        light = _halo().resize(size, Image.Resampling.BICUBIC)
        light = light.point(lambda v: round(v * power))
        at = round((x - radius) * SCALE), round((y - (high or radius)) * SCALE)
        self.image.paste(color, (*at, at[0] + size[0], at[1] + size[1]), light)

    def box(
        self, x1, y1, x2, y2, radius, fill, *, corners=(True,) * 4, angle=90
    ) -> None:
        """모서리가 둥근 네모. fill 은 색 하나, 이어 칠할 색들, 그림 가운데 하나다."""
        x1, y1, x2, y2 = (round(v * SCALE) for v in (x1, y1, x2, y2))
        size = max(1, x2 - x1), max(1, y2 - y1)
        if not isinstance(fill, Image.Image):
            solid = isinstance(fill[0], int)
            fill = Image.new("RGB", size, fill) if solid else ramp(fill, *size, angle)
        mask = _mask(*size, round(radius * SCALE), corners)
        self.image.paste(fill, (x1, y1), mask)

    def hair(self, x1, x2, y, power: float = 0.6) -> None:
        """덩어리를 나누는 가는 선."""
        x1, x2, y = (round(v * SCALE) for v in (x1, x2, y))
        mask = Image.new("L", (x2 - x1, 2), round(255 * power))
        self.image.paste(LINE, (x1, y, x2, y + 2), mask)

    def dot(self, x, y, radius, fill) -> None:
        self.box(x - radius, y - radius, x + radius, y + radius, radius, fill)

    def ring(self, x, y, radius, fill, *, width: float = 2) -> None:
        self.dot(x, y, radius, fill)
        self.dot(x, y, radius - width, IMG_BG)

    def star(self, cx, cy, r, fill: RGB) -> None:
        """다섯 갈래 별."""
        fine = 4
        side = round(r * 2 * SCALE) * fine
        mask = Image.new("L", (side, side))
        points = [
            (
                side / 2 * (1 + reach * math.sin(i * math.pi / 5)),
                side / 2 * (1 - reach * math.cos(i * math.pi / 5)),
            )
            for i, reach in enumerate((1, 0.44) * 5)
        ]
        ImageDraw.Draw(mask).polygon(points, fill=255)
        side //= fine
        mask = mask.resize((side, side), Image.Resampling.LANCZOS)
        at = round(cx * SCALE - side / 2), round(cy * SCALE - side / 2)
        self.image.paste(fill, (*at, at[0] + side, at[1] + side), mask)

    def medal(self, x, y, radius, rank: int) -> None:
        """순위 1·2·3 의 메달. 광택면과 무광면이 비스듬히 만난다."""
        self.glow(x, y + radius * 0.5, radius * 1.5, _SHADE, 0.5)
        medal = _medal(radius, rank)
        at = round(x * SCALE - medal.width / 2), round(y * SCALE - medal.height / 2)
        self.image.paste(medal, at, medal)

    def stage(self, cx, width, top, floor, metal: Tint, power: float) -> None:
        """유리 단상 — 위는 금속빛, 아래로 갈수록 어둠에 잠긴다. power 는 금속빛의 세기."""
        light, middle, dark = metal
        left, right = cx - width / 2, cx + width / 2
        size = (
            round(right * SCALE) - round(left * SCALE),
            round(floor * SCALE) - round(top * SCALE),
        )
        deep = mix(PANEL, TRACK, 0.3)
        dim = (
            mix(TRACK, middle, power),
            mix(PANEL, middle, power * 0.35),
            deep,
        )
        lit = (
            mix(TILE, light, power),
            mix(TRACK, middle, power * 0.4),
            deep,
        )
        glass = ramp(dim, *size)
        seam = Image.new("L", size)
        points = [(0, 0), (size[0] * 0.62, 0), (size[0] * 0.38, size[1]), (0, size[1])]
        ImageDraw.Draw(seam).polygon(points, fill=150)
        glass.paste(ramp(lit, *size), (0, 0), seam)
        corners = (True, True, False, False)
        self.box(left, top, right, floor, 10, glass, corners=corners)
        self.glow(cx, top + 2, width * 0.62, middle, 0.3, 26)
        cap = (dark, middle, light, middle, dark)
        self.box(left + 1, top, right - 1, top + 4, 2, cap, angle=0)

    def curve(self, points, metal: Tint, base, *, dots=(), flat=False) -> None:
        """부드러운 선과 그 아래로 옅어지는 면. dots 는 선 위의 작은 점, 끝에는 빛나는 점이 있다."""
        light, middle, dark = metal
        line, fine = smooth(points), 3
        left, top = line[0][0] - 4, min(y for _, y in line) - 4
        size = (
            round((line[-1][0] + 4 - left) * SCALE),
            round((base - top) * SCALE),
        )
        corner = round(left * SCALE), round(top * SCALE)

        def at(x, y):
            return (x - left) * SCALE * fine, (y - top) * SCALE * fine

        def drawn(draw) -> Image.Image:
            mask = Image.new("L", (size[0] * fine, size[1] * fine))
            draw(ImageDraw.Draw(mask))
            return mask.resize(size, Image.Resampling.LANCZOS)

        path = [at(*point) for point in line]
        if not flat:
            ends = at(line[-1][0], base), at(line[0][0], base)
            area = drawn(lambda d: d.polygon([*path, *ends], fill=255))
            fade = Image.linear_gradient("L").resize(size)
            fade = fade.point(lambda v: round((255 - v) ** 1.6 / 255**1.6 * 92))
            box = (*corner, corner[0] + size[0], corner[1] + size[1])
            self.image.paste(middle, box, ImageChops.multiply(area, fade))
        wide = round(2.6 * SCALE * fine)
        stroke = drawn(lambda d: d.line(path, fill=255, width=wide, joint="curve"))
        self.image.paste(ramp((dark, middle, light), *size, 0), corner, stroke)
        for x, y in dots:
            self.dot(x, y, 4, IMG_BG)
            self.dot(x, y, 2.8, light)
        self.tip(*line[-1], metal)

    def tip(self, x, y, metal: Tint) -> None:
        """선 끝의 빛나는 점."""
        self.glow(x, y, 20, metal[1], 0.55)
        self.dot(x, y, 5, metal[0])

    # ── 글 ──────────────────────────────────────────────────────────────────

    def width(self, text: str, size: int, bold: bool) -> float:
        return sum(font.getlength(run) for run, font in _runs(text, size, bold)) / SCALE

    def text(self, x, y, text, size, fill, *, bold=False, anchor="ls") -> None:
        """anchor 는 Pillow 와 같다. fill 에 색을 여럿 주면 위에서 아래로 이어 칠한다."""
        runs = _runs(text, size, bold)
        if not runs:
            return
        x, y = x * SCALE, y * SCALE
        wide = sum(font.getlength(run) for run, font in runs)
        x -= {"l": 0, "m": wide / 2, "r": wide}[anchor[0]]
        above, below = runs[0][1].getmetrics()
        y += {"s": 0, "a": above, "m": (above - below) / 2}[anchor[1]]
        if isinstance(fill[0], int):
            self._write(self.draw, x, y, runs, fill)
            return
        mask = Image.new("L", self.image.size)
        self._write(ImageDraw.Draw(mask), x, y, runs, 255)
        if box := mask.getbbox():
            colors = ramp(fill, box[2] - box[0], box[3] - box[1])
            self.image.paste(colors, box, mask.crop(box))

    @staticmethod
    def _write(draw, x, y, runs, fill) -> None:
        for run, font in runs:
            draw.text((x, y), run, font=font, fill=fill, anchor="ls")
            x += font.getlength(run)

    def number(self, x, y, text, size, fill, *, unit=MUTED, anchor="ls") -> None:
        """숫자는 크게, `억` 이나 `레벨` 같은 단위는 작게. 숫자가 없으면 모두 같은 크기다."""
        x -= {"l": 0, "m": 0.5, "r": 1}[anchor[0]] * self.number_width(text, size)
        for part, part_size, big in _parts(text, size):
            self.text(x, y, part, part_size, fill if big else unit, bold=True)
            x += self.width(part, part_size, True)

    def number_width(self, text: str, size: int) -> float:
        return sum(self.width(part, big, True) for part, big, _ in _parts(text, size))

    def printable(self, text: str) -> str:
        """그릴 수 없는 글자(이모지·장식 문자)를 뺀다. 그대로 그리면 깨진 네모가 된다.

        글꼴에 있어도 그려지는 것이 없는 글자는 빈칸으로 본다. 겹쳐 쌓는 부호는 줄 밖으로 나가 뺀다.
        LONGEST 자까지만 본다.
        """
        kept = ""
        for letter in text[:LONGEST]:
            weight = _drawn_by(letter)
            if weight is None or unicodedata.combining(letter):
                continue
            empty = _load_font(20, weight or "Bold").getmask(letter).getbbox() is None
            kept += " " if empty else letter
        return " ".join(kept.split())

    def fit(self, text: str, size: int, bold: bool, limit: float) -> str:
        """그릴 수 있는 글자만 남기고, 폭을 넘으면 말줄임표로 줄인다."""
        text = self.printable(text)
        if self.width(text, size, bold) <= limit:
            return text
        while text and self.width(text + "…", size, bold) > limit:
            text = text[:-1]
        return text + "…"

    # ── 캐릭터 ──────────────────────────────────────────────────────────────

    def character(
        self,
        image: Image.Image | None,
        cx: float,
        floor: float,
        *,
        zoom: float,
        room: float,
        half: int = 44,
        reach: tuple[int, int] | None = None,
        up: float = 0,
        shadow: bool = True,
    ) -> None:
        """캐릭터를 발이 floor 에 닿게 세운다. 큰 모자가 room 높이를 넘으면 자르지 않고 줄인다.

        half 는 남길 좌우 폭(원본 px), reach 는 `span` 이 준 (머리 끝, 발)이다. 동작의 장마다 크기와 자리가
        흔들리지 않게 넘긴다. up 만큼 뜨고, 그림자는 바닥에 남는다.
        """
        reach = reach or (span([image], half) if image else None)
        top, foot = reach or (0, _HOOD_TALL)
        zoom = min(zoom, room / (foot - top))
        if shadow:
            self.glow(cx, floor - 1, 15 * zoom, _SHADE, 0.75, 3.2 * zoom)
        if reach is None:
            self._silhouette(cx, floor, zoom)
            return
        body = fade_sides(image, half)
        body = body.crop((_BODY_X - half, max(0, top), _BODY_X + half, foot))
        self._paste(body, cx, floor - up, zoom)

    def seat(self, cx, floor, *, zoom: float) -> None:
        """빈자리. 두건을 쓴 캐릭터의 테두리만 점선으로."""
        dashes = _dashes()
        size = round(dashes.width * zoom * SCALE), round(dashes.height * zoom * SCALE)
        dashes = dashes.resize(size, Image.Resampling.NEAREST)
        at = round(cx * SCALE - size[0] / 2), round(floor * SCALE) - size[1]
        self.image.paste(mix(LINE, MUTED, 0.35), at, dashes)

    def face(self, image: Image.Image | None, cx, cy, radius, ring=None) -> None:
        """동그란 얼굴. 머리보다 큰 모자는 끝까지 담는다. ring 은 둘레의 금속."""
        if ring:
            self.box(
                cx - radius - 2.5,
                cy - radius - 2.5,
                cx + radius + 2.5,
                cy + radius + 2.5,
                radius + 2.5,
                ring,
                angle=60,
            )
            self.dot(cx, cy, radius + 1, IMG_BG)
        side = round(radius * 2 * SCALE)
        tile = ramp((mix(TILE, NAME, 0.1), mix(TRACK, NAME, 0.03)), side, side)
        reach = span([image], 22) if image else None
        if reach:
            tall = _CHIN_Y - reach[0]
            wide = 34 if tall <= 52 else min(tall + 2, 90)
            middle = _FACE_Y if tall <= 52 else _CHIN_Y - wide / 2 + 1
            box = [round(v) for v in (_BODY_X - wide / 2, middle - wide / 2)]
            head = image.crop((*box, box[0] + round(wide), box[1] + round(wide)))
            head = head.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
            head = head.resize((side, side), Image.Resampling.NEAREST)
            tile.paste(head, (0, 0), head)
        else:
            draw = ImageDraw.Draw(tile)
            middle, r = side / 2, side * 0.19
            color = mix(TILE, NAME, 0.24)
            draw.ellipse(
                (middle - r, side * 0.2, middle + r, side * 0.2 + r * 2), color
            )
            draw.ellipse((side * 0.18, side * 0.64, side * 0.82, side * 1.3), color)
        self.box(cx - radius, cy - radius, cx + radius, cy + radius, radius, tile)

    def _paste(self, body: Image.Image, cx, floor, zoom: float) -> None:
        body = body.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        factor = zoom * SCALE
        size = (round(body.width * factor), round(body.height * factor))
        body = body.resize(size, Image.Resampling.NEAREST)
        at = (round(cx * SCALE - size[0] / 2), round(floor * SCALE) - size[1])
        self.image.paste(body, at, body)

    def _silhouette(self, cx, floor, zoom: float) -> None:
        body, factor = _hood(), zoom * SCALE
        size = round(body.width * factor), round(body.height * factor)
        body = body.resize(size, Image.Resampling.NEAREST)
        at = round(cx * SCALE - size[0] / 2), round(floor * SCALE) - size[1]
        self.image.paste(body, at, body)

    # ── 파일 ────────────────────────────────────────────────────────────────

    def still(self, *, png: bool = False) -> bytes:
        """움직이지 않는 카드. png = 밖으로 나가는 그림. 카카오톡은 WebP 를 받지 않는다."""
        out = io.BytesIO()
        if png:
            self.image.save(out, "PNG")
        else:
            self.image.save(out, "WEBP", quality=86, method=4)
        return out.getvalue()


# 숫자, 부호, 그 사이의 글. 레벨 뒤의 ` 33%` 는 레벨과 붙어 읽히지 않게 글로 본다.
_PARTS = re.compile(
    r"(?P<unit>(?<=\d) \d+%)|(?P<big>\d[\d.,]*|[+−](?=\d))|(?:(?![+−]?\d).)+"
)


def _parts(text: str, size: int) -> list[tuple[str, int, bool]]:
    """[(글, 크기, 숫자인지)]. `3억 8210만` 처럼 다음 숫자 앞의 빈칸은 좁게 쓴다."""
    if not any(letter.isdigit() for letter in text):
        return [(text, size, True)] if text else []
    unit = _UNITS.get(size, SIZE_BODY if size == SIZE_VALUE else SIZE_NOTE)
    found = list(_PARTS.finditer(text))
    parts = []
    for i, part in enumerate(found):
        if part["big"]:
            parts.append((part[0], size, True))
            continue
        word = part[0]
        if word.endswith(" ") and i + 1 < len(found):
            word = word[:-1] + "\u2009"
        parts.append((word, unit, False))
    return parts


@lru_cache(maxsize=1)
def _hood() -> Image.Image:
    """두건을 쓴 회색 캐릭터 (46×68). 도트라 캐릭터 그림처럼 그대로 키운다."""
    hair, edge = COLOR["line"], COLOR["neutral-dark"]
    mask = Image.new("L", (46, _HOOD_TALL))
    d = ImageDraw.Draw(mask)
    d.ellipse([(5, 1), (41, 38)], 255)
    d.polygon([(7, 14), (3, 5), (4, 2), (9, 1), (22, 1)], 255)
    d.rounded_rectangle([(6, 18), (40, 39)], 8, 255)
    d.polygon([(16, 38), (29, 38), (34, 55), (11, 55)], 255)
    for x in (16, 25):
        d.rectangle((x, 55, x + 4, 64), 255)
        d.rectangle((x, 64, x + 6, 67), 255)
    body = Image.new("RGBA", mask.size)
    for y in range(mask.height):
        for x in range(mask.width):
            if not mask.getpixel((x, y)):
                continue
            color = mix(hair, _SILHOUETTE, y / mask.height)
            lit = not mask.getpixel((x, y - 1)) if y else True
            if lit or (y < 32 and not mask.getpixel((x - 1, y))):
                color = edge
            if y >= 56:
                color = TILE if y < 64 else _SILHOUETTE
            body.putpixel((x, y), (*color, 255))
    d = ImageDraw.Draw(body)
    d.rounded_rectangle([(13, 17), (39, 35)], 8, (*mix(hair, edge, 0.7), 255))
    for x in (21, 31):
        d.rectangle((x, 24, x + 1, 28), (*PANEL, 255))
    d.line([(16, 39), (29, 39)], (*TILE, 255))
    return body


@lru_cache(maxsize=1)
def _dashes() -> Image.Image:
    """`_hood` 의 테두리를 따라가는 점선."""
    body = _hood().getchannel("A")
    ImageDraw.Draw(body).rectangle([(16, 55), (31, 67)], 255)  # 두 발 사이는 메운다
    around = ImageOps.expand(body, 1)
    dashes = Image.new("L", body.size)
    for y in range(body.height):
        for x in range(body.width):
            sides = (x, y + 1), (x + 2, y + 1), (x + 1, y), (x + 1, y + 2)
            edge = body.getpixel((x, y)) and not all(map(around.getpixel, sides))
            if edge and (x + y) // 3 % 2 == 0:
                dashes.putpixel((x, y), 255)
    return dashes


@lru_cache(maxsize=16)
def _medal(radius: float, rank: int) -> Image.Image:
    light, middle, dark = METAL[rank]
    fine = 4
    side = round(radius * 2 * SCALE) * fine

    def disc(inset: float) -> Image.Image:
        mask = Image.new("L", (side, side))
        ImageDraw.Draw(mask).ellipse((inset, inset, side - inset, side - inset), 255)
        return mask

    medal = ramp((light, middle, dark, middle), side, side, 62)
    inner = disc(side * 0.1)
    matte = mix(middle, dark, 0.15), mix(middle, dark, 0.55)
    medal.paste(ramp(matte, side, side), (0, 0), inner)
    half = Image.new("L", (side, side))
    points = [(0, 0), (side * 0.66, 0), (side * 0.34, side), (0, side)]
    ImageDraw.Draw(half).polygon(points, fill=255)
    gloss = mix(light, middle, 0.15), middle, mix(middle, dark, 0.25)
    both = ImageChops.multiply(inner, half)
    medal.paste(ramp(gloss, side, side, 50), (0, 0), both)
    medal.putalpha(disc(0))
    side //= fine
    medal = medal.resize((side, side), Image.Resampling.LANCZOS)
    font = _load_font(round(radius * 1.12) * SCALE, "Bold")
    at, ink = (side / 2, side / 2), mix(dark, _SHADE, 0.62)
    ImageDraw.Draw(medal).text(at, str(rank), font=font, fill=ink, anchor="mm")
    return medal


def smooth(points: Sequence[tuple[float, float]]) -> list[tuple[float, float]]:
    """점을 지나는 부드러운 선. 값이 오르내리지 않는 곳에서는 선도 그렇다(단조 3차 보간)."""
    if len(points) < 3:
        return list(points)
    gaps = [b[0] - a[0] for a, b in pairwise(points)]
    slopes = [
        (b[1] - a[1]) / gap for (a, b), gap in zip(pairwise(points), gaps, strict=True)
    ]
    bends = [
        slopes[0],
        *(0 if a * b <= 0 else 2 * a * b / (a + b) for a, b in pairwise(slopes)),
        slopes[-1],
    ]
    line, steps = [], 8
    for i, gap in enumerate(gaps):
        (x, y0), (_, y1) = points[i], points[i + 1]
        for t in (j / steps for j in range(steps)):
            y = (2 * t**3 - 3 * t**2 + 1) * y0 + (3 * t**2 - 2 * t**3) * y1
            y += gap * ((t**3 - 2 * t**2 + t) * bends[i] + (t**3 - t**2) * bends[i + 1])
            line.append((x + gap * t, y))
    return [*line, points[-1]]
