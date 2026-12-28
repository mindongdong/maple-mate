"""캐릭터가 나오는 결과 카드의 공통 도화지 (순수 렌더, `asyncio.to_thread` 호출 전제, ADR-0033).

좌표는 논리 픽셀이고 실제 이미지는 `SCALE` 배다. 캐릭터는 넥슨 이미지(300×300 투명 PNG)에서 몸만
잘라 정수배로 키우고, 오른쪽을 보게 뒤집는다. 그림을 못 받은 자리는 회색 실루엣으로 채운다.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from .table_image import _load_fonts

RGB = tuple[int, int, int]

# ── 팔레트 (item_card·scheduler_card 와 같은 시각 언어) ──────────────────────
IMG_BG = (30, 31, 34)
PANEL = (43, 45, 49)
TILE = (35, 36, 40)  # 패널 안의 어두운 칸
NAME = (240, 242, 245)
TEXT = (214, 217, 222)
MUTED = (150, 154, 162)
LINE = (66, 69, 76)
DARK = (30, 31, 34)  # 밝은 바탕 위 글자
ACCENT = (255, 156, 56)  # 1위·대표·경험치 오렌지
CHALLENGERS = (250, 204, 21)  # 챌린저스 표시
_SILHOUETTE = (74, 77, 85)

SCALE = 2
_BODY_X = 150  # 원본 300×300 에서 캐릭터 몸 중심
_FACE_Y = 154  # 원본에서 얼굴 중심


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

    def printable(self, text: str) -> str:
        """글꼴에 없는 글자(이모지·장식 문자)를 뺀다. 그대로 그리면 깨진 네모가 된다."""
        font = self.font(27, True)
        missing = bytes(font.getmask("\U0010ffff"))
        kept = (c for c in text if c == " " or bytes(font.getmask(c)) != missing)
        return " ".join("".join(kept).split())

    def fit(self, text: str, size: int, bold: bool, limit: int) -> str:
        """폭을 넘으면 말줄임표로 줄인다(긴 서버 별명)."""
        if self.width(text, size, bold) <= limit:
            return text
        while text and self.width(text + "…", size, bold) > limit:
            text = text[:-1]
        return text + "…"

    def pill(self, cx, y, text, size, fg, bg) -> None:
        half = self.width(text, size, True) / 2 + 12
        height = size + 16
        self.box(cx - half, y, cx + half, y + height, height / 2, bg)
        self.text(cx, y + height / 2, text, size, fg, bold=True, anchor="mm")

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
    ) -> None:
        """캐릭터를 발이 base_y 에 닿게 세운다. half·height 는 남길 좌우 폭·키(원본 px).

        bottom 은 발 위치(원본 y)를 고정할 때 넘긴다 — 동작 프레임마다 위아래로 흔들리지 않게.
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
        body = body.crop((0, max(box[1], foot - height), body.width, foot))
        self._paste(body, cx, base_y, zoom)

    def face(self, image: Image.Image | None, x, y, size: int, *, radius=12) -> None:
        """얼굴만 둥근 칸에 담는다. (x, y) 는 왼쪽 위."""
        tile = Canvas(size, size, IMG_BG)
        half = 16  # 얼굴 32×32 를 칸에 꽉 채운다
        box = (_BODY_X - half, _FACE_Y - half, _BODY_X + half, _FACE_Y + half)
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
