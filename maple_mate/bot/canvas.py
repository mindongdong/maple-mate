"""캐릭터가 나오는 결과 카드의 공통 도화지 (순수 렌더, `asyncio.to_thread` 호출 전제, ADR-0033).

좌표는 논리 픽셀이고 실제 이미지는 `SCALE` 배다. 캐릭터는 넥슨 이미지(300×300 투명 PNG)에서 몸만
잘라 정수배로 키우고, 오른쪽을 보게 뒤집는다. 그림을 못 받은 자리는 회색 실루엣으로 채운다.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .tokens import COLOR, PX, RGB

# ── 토큰 (값은 site/app/tokens.css, 쓰는 곳은 DESIGN.md) ─────────────────────
IMG_BG = COLOR["bg"]
PANEL = COLOR["panel"]
TILE = COLOR["tile"]  # 패널 안의 어두운 칸
LINE = COLOR["line"]
STAND = COLOR["stand"]  # 1위가 아닌 단상
NAME = COLOR["name"]
TEXT = COLOR["text"]
MUTED = COLOR["muted"]
DARK = COLOR["on-accent"]  # 밝은 바탕 위 글자
ACCENT = COLOR["accent"]  # 강조할 한 사람 또는 한 격차
NEUTRAL = COLOR["neutral"]  # 강조하지 않는 사람
CHALLENGERS = COLOR["badge"]  # 챌린저스 표시
BADGE_BG = COLOR["badge-bg"]
_SILHOUETTE = COLOR["silhouette"]

SIZE_NOTE = PX["size-note"]
SIZE_SMALL = PX["size-small"]
SIZE_BODY = PX["size-body"]
SIZE_TITLE = PX["size-title"]
SIZE_NAME = PX["size-name"]
SIZE_HERO = PX["size-hero"]
SIZE_VALUE = PX["size-value"]
SIZE_MOMENT = PX["size-moment"]
WIDTH = PX["width"]
LONGEST = 200  # 그릴지 보는 글자 수. 넥슨이 아주 긴 이름을 줘도 카드가 늦어지지 않는다
_PILL_PAD = PX["space-2"]  # 알약 안쪽 위아래
BADGE_ROW = SIZE_NOTE + _PILL_PAD * 2 + PX["space-3"]  # 표시 알약과 그 아래 여백

# 잠재 등급 → 색
GRADE_COLORS: dict[str, RGB] = {
    "레전드리": COLOR["grade-legendary"],
    "유니크": COLOR["grade-unique"],
    "에픽": COLOR["grade-epic"],
    "레어": COLOR["grade-rare"],
}

# (regular 경로, regular index, bold 경로, bold index) — macOS 는 reg/bold 가 같은 파일
# (index 로 구분), Nanum 은 볼드가 별 파일이라 경로를 나눈다. 실패 시 다음 후보.
# 나눔고딕을 먼저 찾는다 — 맥에도 깔려 있으면 운영과 같은 그림이 나온다.
_FONT_CANDIDATES: tuple[tuple[str, int, str, int], ...] = (
    ("/Library/Fonts/NanumGothic.ttf", 0, "/Library/Fonts/NanumGothicBold.ttf", 0),
    # 리눅스(CI 러너·프로덕션 컨테이너): debian fonts-nanum 패키지 경로. 볼드는 별 파일이라
    # NanumGothicBold 를 볼드 후보로 쓴다(같은 index 0 → 볼드가 노멀로 렌더되던 회귀 해소).
    (
        "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
        0,
        "/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
        0,
    ),
    (
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        0,
        "/System/Library/Fonts/AppleSDGothicNeo.ttc",
        6,
    ),
    (
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
        0,
        "/System/Library/Fonts/Supplemental/AppleGothic.ttf",
        0,
    ),
)

SCALE = 2
_BODY_X = 150  # 원본 300×300 에서 캐릭터 몸 중심
_FACE_Y = 154  # 원본에서 얼굴 중심
_CHIN = 171  # 원본에서 턱 바로 아래. 머리에 무엇을 써도 얼굴과 턱의 자리는 같다
_HEAD_HALF = (
    28  # 머리를 재는 좌우 폭(원본 px). 날개와 양옆으로 퍼진 머리카락을 재지 않는다
)
_HEAD_X = 146  # 원본에서 머리 중심. 왼쪽을 보고 있어 몸보다 왼쪽이다
_FACE_HALF = (
    32  # 얼굴 칸에 담는 가장 넓은 폭의 절반(원본 px). 더 담으면 얼굴이 작아진다
)
_HIGH = 121  # 머리끝(원본 y)이 이보다 위면 머리 장식이 큰 것이다. 여느 캐릭터는 123~132


def _load_fonts(size: int) -> tuple[ImageFont.FreeTypeFont, ImageFont.FreeTypeFont]:
    """(본문 Regular, 헤더/강조 Bold) 폰트. 후보를 순회하고 모두 실패하면 기본 폰트."""
    # 기본값은 시스템에 libfribidi 가 있는지에 따라 글자 자리가 달라진다 (#98).
    basic = ImageFont.Layout.BASIC
    for reg_path, reg_idx, bold_path, bold_idx in _FONT_CANDIDATES:
        try:
            regular = ImageFont.truetype(reg_path, size, reg_idx, layout_engine=basic)
            bold = ImageFont.truetype(bold_path, size, bold_idx, layout_engine=basic)
            return regular, bold
        except OSError:
            continue
    fallback = ImageFont.load_default()
    return fallback, fallback


def load_character(png: bytes | None) -> Image.Image | None:
    """캐릭터 PNG → RGBA. 없거나 깨졌거나 비어 있으면 None(실루엣으로 대신한다)."""
    if png is None:
        return None
    try:
        image = Image.open(io.BytesIO(png)).convert("RGBA")
    except Exception:  # Pillow 는 깨진 파일에 SyntaxError·EOFError 도 던진다
        return None
    return image if image.getbbox() else None


def foot_y(image: Image.Image, half: int) -> int:
    """좌우 half 폭 안에서 캐릭터가 끝나는 y(원본 px). 그 폭이 비었으면 0."""
    box = image.crop((_BODY_X - half, 0, _BODY_X + half, image.height)).getbbox()
    return box[3] if box else 0


def _head_top(image: Image.Image) -> int:
    """머리끝의 y(원본 px). 얼굴에서 위로 끊기지 않고 이어진 데까지라 떠 있는 장식은 재지 않는다."""
    box = (_BODY_X - _HEAD_HALF, 0, _BODY_X + _HEAD_HALF, _FACE_Y)
    solid = image.crop(box).getchannel("A").point(lambda v: 255 * (v >= 128))
    rows = solid.resize((1, _FACE_Y), Image.Resampling.BOX).tobytes()
    return rows.rfind(0) + 1


def _shrink(zoom: float, height: int, tall: int) -> tuple[float, int]:
    """머리 장식이 큰 캐릭터의 (배율, 남길 키). 발에서 머리끝까지 tall 이 height 를 넘으면 들어갈 만큼 작게 그린다.

    도트가 고르게 정수배로만 줄이고 2/3 밑으로는 줄이지 않는다. 그래도 넘치면 장식의 위를 자른다.
    """
    full = smaller = round(zoom * SCALE)
    while tall > height * full // smaller and smaller - 1 >= full * 2 / 3:
        smaller -= 1
    return smaller / SCALE, height * full // smaller


def fade_sides(image: Image.Image, half: int) -> Image.Image:
    """좌우 half 폭을 넘는 그림(날개, 긴 머리)의 양 끝 10px(원본)을 점점 투명하게. 자른 자국이 남지 않는다.

    빈 그림은 `load_character` 가 거른다.
    """
    left, _, right, _ = image.getbbox()
    start, end, reach = _BODY_X - half, _BODY_X + half, 10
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


def round_mask(r: float) -> Image.Image:
    """반지름 r(논리 픽셀)의 동그라미만 옮겨 붙이는 마스크. 팔레트 그림에도 쓰게 가장자리가 칼같다."""
    side = round(r * SCALE) * 2
    mask = Image.new("L", (side, side))
    ImageDraw.Draw(mask).ellipse((0, 0, side - 1, side - 1), fill=255)
    return mask


class Canvas:
    def __init__(self, width: int, height: int, background: RGB = PANEL) -> None:
        self.image = Image.new("RGB", (width * SCALE, height * SCALE), background)
        self.draw = ImageDraw.Draw(self.image)
        self._fonts: dict[int, tuple] = {}

    def font(self, size: int, bold: bool):
        if size not in self._fonts:
            self._fonts[size] = _load_fonts(size * SCALE)
        return self._fonts[size][bold]

    def box(self, x1, y1, x2, y2, radius, fill, *, outline=None, corners=None) -> None:
        self.draw.rounded_rectangle(
            [v * SCALE for v in (x1, y1, x2, y2)],
            radius * SCALE,
            fill=fill,
            outline=outline,
            width=2 * SCALE,
            corners=corners,
        )

    def dot(self, x, y, r, fill) -> None:
        self.draw.ellipse([v * SCALE for v in (x - r, y - r, x + r, y + r)], fill=fill)

    def star(self, cx, cy, r, fill) -> None:
        """다섯 갈래 별. 꺼진 별은 `LINE` 으로 그린다."""
        self.draw.polygon(
            [
                (
                    (cx + reach * math.sin(i * math.pi / 5)) * SCALE,
                    (cy - reach * math.cos(i * math.pi / 5)) * SCALE,
                )
                for i, reach in enumerate((r, r * 0.45) * 5)
            ],
            fill=fill,
        )

    def arrow_down(self, cx, y, fill) -> None:
        """아래로 향한 작은 세모. 폭 22, 높이 12."""
        points = ((cx - 11, y), (cx + 11, y), (cx, y + 12))
        self.draw.polygon([(px * SCALE, py * SCALE) for px, py in points], fill=fill)

    def curve(
        self, points, width, fill, *, base=None, shade=None, dots=(), rim=PANEL
    ) -> None:
        """계단 없이 매끈한 꺾은선. base 를 주면 선에서 base 까지 shade 로 채운다.

        dots 는 선 위의 점 (x, y, 반지름). 두께 2의 rim 색 테두리를 두른다.
        """
        fine = 2  # 이만큼 더 크게 그려 줄인다
        reach = max([width, *(r + 2 for *_, r in dots)]) + 1
        xs = [x for x, *_ in (*points, *dots)]
        ys = [y for _, y, *_ in (*points, *dots)] + ([base] if base else [])
        box = (
            max(0, math.floor((min(xs) - reach) * SCALE)),
            max(0, math.floor((min(ys) - reach) * SCALE)),
            min(self.image.width, math.ceil((max(xs) + reach) * SCALE)),
            min(self.image.height, math.ceil((max(ys) + reach) * SCALE)),
        )
        part = self.image.crop(box)
        part = part.resize(
            (part.width * fine, part.height * fine), Image.Resampling.NEAREST
        )
        draw = ImageDraw.Draw(part)

        def at(x, y):
            return (x * SCALE - box[0]) * fine, (y * SCALE - box[1]) * fine

        def dot(x, y, r, color):
            (cx, cy), r = at(x, y), r * SCALE * fine
            draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)

        line = [at(*point) for point in points]
        if len(line) > 1:
            if base:
                ends = at(points[-1][0], base), at(points[0][0], base)
                draw.polygon([*line, *ends], fill=shade)
            draw.line(line, fill=fill, width=width * SCALE * fine, joint="curve")
        for point in (points[0], points[-1]):
            dot(*point, width / 2, fill)
        for x, y, r in dots:
            dot(x, y, r + 2, rim)
            dot(x, y, r, fill)
        self.image.paste(part.reduce(fine), box[:2])

    def width(self, text: str, size: int, bold: bool) -> float:
        return self.draw.textlength(text, font=self.font(size, bold)) / SCALE

    def text(self, x, y, text, size, fill, *, bold=False, anchor="ma") -> None:
        self.draw.text(
            (x * SCALE, y * SCALE),
            text,
            font=self.font(size, bold),
            fill=fill,
            anchor=anchor,
        )

    def outlined(self, x, y, text, size, fill, *, anchor="ma") -> None:
        """카드 바탕색 테두리를 두른 굵은 글. 캐릭터가 뒤로 지나가도 읽힌다."""
        self.draw.text(
            (x * SCALE, y * SCALE),
            text,
            font=self.font(size, True),
            fill=PANEL,
            anchor=anchor,
            stroke_width=3 * SCALE,
            stroke_fill=PANEL,
        )
        self.text(x, y, text, size, fill, bold=True, anchor=anchor)

    def printable(self, text: str) -> str:
        """글꼴에 없는 글자(이모지·장식 문자)를 뺀다. 그대로 그리면 깨진 네모가 된다.

        글꼴에 있어도 그려지는 것이 없는 글자는 빈칸으로 본다. LONGEST 자까지만 본다.
        """
        font = self.font(SIZE_NAME, True)
        missing = bytes(font.getmask("\U0010ffff"))
        kept = ""
        for letter in text[:LONGEST]:
            mask = font.getmask(letter)
            if mask.getbbox() is None:
                kept += " "
            elif bytes(mask) != missing:
                kept += letter
        return " ".join(kept.split())

    def fit(self, text: str, size: int, bold: bool, limit: int) -> str:
        """그릴 수 있는 글자만 남기고, 폭을 넘으면 말줄임표로 줄인다."""
        text = self.printable(text)
        if self.width(text, size, bold) <= limit:
            return text
        while text and self.width(text + "…", size, bold) > limit:
            text = text[:-1]
        return text + "…"

    def pill_width(self, text: str, size: int) -> float:
        return self.width(text, size, True) + 24

    def pill(self, cx, y, text, size, fg, bg) -> None:
        half = self.pill_width(text, size) / 2
        height = size + _PILL_PAD * 2
        self.box(cx - half, y, cx + half, y + height, height / 2, bg)
        self.text(cx, y + height / 2, text, size, fg, bold=True, anchor="mm")

    def badge(self, text: str) -> None:
        """표시 알약(`챌린저스`, `지금 값이 아니에요`)을 카드 맨 아래 가운데에 붙인다."""
        y = self.image.height / SCALE - BADGE_ROW
        self.pill(WIDTH / 2, y, text, SIZE_NOTE, CHALLENGERS, BADGE_BG)

    def heading(self, y, text: str, note: str) -> None:
        """제목 줄 — 왼쪽에 제목, 그 옆에 작은 글씨."""
        x = PX["space-4"]
        self.text(x, y, text, SIZE_TITLE, NAME, bold=True, anchor="la")
        x += self.width(text, SIZE_TITLE, True) + 10
        self.text(x, y + 6, note, SIZE_SMALL, MUTED, anchor="la")

    def character(
        self,
        image: Image.Image | None,
        cx: float,
        base_y: float,
        *,
        zoom: float,
        half: int,
        height: int,
        bottom: int | None = None,
        among: Sequence[Image.Image | None] = (),
    ) -> None:
        """캐릭터를 발이 base_y 에 닿게 세운다. half·height 는 남길 좌우 폭·키(원본 px).

        머리 장식이 커서 height 를 넘으면 전신을 작게 그린다(`_shrink`). bottom 은 발 위치(원본 y)를 고정할 때
        넘긴다 — 동작 프레임마다 위아래로 흔들리지 않게. among 은 같은 사람의 다른 장이다. 함께 재서 장마다
        크기가 같다.
        """
        if image is None:
            self._silhouette(cx, base_y, zoom)
            return
        body = image.crop((_BODY_X - half, 0, _BODY_X + half, image.height))
        box = body.getbbox()
        if box is None:  # 몸 중심에서 벗어난 그림
            self._silhouette(cx, base_y, zoom)
            return
        foot = box[3] if bottom is None else bottom
        top = min(_head_top(each) for each in (image, *among) if each is not None)
        if top < _HIGH:
            zoom, height = _shrink(zoom, height, foot - top)
        body = body.crop((0, max(box[1], foot - height), body.width, foot))
        self._paste(body, cx, base_y, zoom)

    def face(
        self, image: Image.Image | None, x, y, size: int, *, radius=PX["radius-md"]
    ) -> None:
        """얼굴만 둥근 칸에 담는다. (x, y) 는 왼쪽 위.

        머리 장식이 크면 턱에서 장식 끝까지 담는다. 탈을 쓴 캐릭터는 얼굴 자리만 담으면 무엇인지 알 수 없다.
        """
        tile = Canvas(size, size, IMG_BG)
        half = 16  # 얼굴 32×32 를 칸에 꽉 채운다
        box = (_BODY_X - half, _FACE_Y - half, _BODY_X + half, _FACE_Y + half)
        if image is not None and (top := _head_top(image)) < _HIGH:
            half = min((_CHIN - top + 3) // 2, _FACE_HALF)
            box = (_HEAD_X - half, _CHIN - half * 2, _HEAD_X + half, _CHIN)
        crop = image.crop(box) if image is not None else None
        if crop is None or crop.getbbox() is None:
            tile._silhouette(size / 2, size * 1.35, size / 52)
        else:
            tile._paste(crop, size / 2, size, size / (half * 2))
        mask = Image.new("L", tile.image.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle(
            (0, 0, *(v - 1 for v in mask.size)), radius * SCALE, fill=255
        )
        self.image.paste(tile.image, (round(x * SCALE), round(y * SCALE)), mask)

    def _paste(self, body: Image.Image, cx, base_y, zoom: float) -> None:
        body = body.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        factor = zoom * SCALE
        size = (round(body.width * factor), round(body.height * factor))
        body = body.resize(size, Image.Resampling.NEAREST)
        at = (round(cx * SCALE - size[0] / 2), round(base_y * SCALE) - size[1])
        self.image.paste(body, at, body)

    def _silhouette(self, cx, base_y, zoom: float) -> None:
        self.box(
            cx - 22 * zoom,
            base_y - 32 * zoom,
            cx + 22 * zoom,
            base_y,
            14 * zoom,
            _SILHOUETTE,
            corners=(True, True, False, False),
        )
        self.dot(cx, base_y - 46 * zoom, 19 * zoom, _SILHOUETTE)

    def png(self) -> bytes:
        out = io.BytesIO()
        self.image.quantize(200).save(out, "PNG", optimize=True)
        return out.getvalue()
