"""서버 소식 카드 PNG 렌더 (전달-무관 순수 렌더, `asyncio.to_thread` 호출 전제, ADR-0031).

캐릭터들이 바닥선 위에 나란히 서고, 아래 막대에 실제 값의 위치를 찍는다. 앞선 사람이 항상
오른쪽이다. 두 명(추격·역전·벌리기)과 세 명(내 위치)이 같은 함수를 쓴다.
"""

from __future__ import annotations

import io
import math
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image, ImageDraw

from .table_image import _load_fonts

_RGB = tuple[int, int, int]

# ── 팔레트 (item_card·scheduler_card 와 같은 시각 언어) ──────────────────────
_IMG_BG = (30, 31, 34)
_PANEL = (43, 45, 49)
_NAME = (240, 242, 245)
_TEXT = (214, 217, 222)
_MUTED = (150, 154, 162)
_LINE = (66, 69, 76)
_GRAY = (148, 155, 164)
_DARK = (30, 31, 34)  # 밝은 알약 위 글자
EXP = (255, 156, 56)  # 경험치 오렌지
_BADGE_TEXT = (250, 204, 21)  # 챌린저스 표시
_BADGE_BG = (72, 60, 24)

# ── 치수(논리 픽셀) — 실제 이미지는 _SCALE 배 ────────────────────────────────
_SCALE = 2
_W, _H = 780, 420
_BASE_Y = 254  # 바닥선
_BAR_Y = 364
_BAR_X1, _BAR_X2 = 60, 720
_ZOOM = 3  # 도트 그림 확대(정수배·최근접)
_BODY_X = 150  # 원본 300×300 에서 캐릭터 몸 중심
_CENTERS = {2: (180, 600), 3: (138, 390, 642)}
_HALF = {2: 60, 3: 42}  # 몸 중심에서 좌우로 남길 폭(원본 px) — 이웃·글자와 겹치지 않게
_NAME_WIDTH = {2: 300, 3: 236}


@dataclass(frozen=True)
class Runner:
    """카드에 서는 캐릭터 1명. image = 자세 이미지 PNG(300×300)."""

    name: str
    detail: str  # "Lv.288 (34%) · 1위"
    value: float  # 막대 위 위치
    image: bytes
    alt_name: str = ""  # name 에 그릴 수 있는 글자가 없을 때


@dataclass(frozen=True)
class RaceCard:
    runners: Sequence[Runner]  # 뒤 → 앞(왼쪽 → 오른쪽), 2명 또는 3명
    gaps: Sequence[str]  # 이웃 사이 문구 — runners 보다 1개 적다
    caption: str = ""  # 막대 아래 한 줄
    badge: str | None = None  # "챌린저스"
    focus: int | None = None  # 강조할 사람(내 위치). None 이면 맨 앞


class _Canvas:
    def __init__(self) -> None:
        self.image = Image.new("RGB", (_W * _SCALE, _H * _SCALE), _IMG_BG)
        self.draw = ImageDraw.Draw(self.image)
        self._fonts: dict[int, tuple] = {}

    def font(self, size: int, bold: bool):
        if size not in self._fonts:
            self._fonts[size] = _load_fonts(size * _SCALE)
        return self._fonts[size][bold]

    def box(self, x1, y1, x2, y2, radius, fill) -> None:
        self.draw.rounded_rectangle(
            [v * _SCALE for v in (x1, y1, x2, y2)], radius * _SCALE, fill=fill
        )

    def dot(self, x, y, r, fill) -> None:
        self.draw.ellipse([v * _SCALE for v in (x - r, y - r, x + r, y + r)], fill=fill)

    def width(self, text: str, size: int, bold: bool) -> float:
        return self.draw.textlength(text, font=self.font(size, bold)) / _SCALE

    def text(self, x, y, text, size, fill, *, bold=False, anchor="ma") -> None:
        self.draw.text(
            (x * _SCALE, y * _SCALE),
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

    def character(self, png: bytes, cx: float, half: int) -> None:
        """캐릭터를 오른쪽을 보게 뒤집어 바닥선에 세운다."""
        source = Image.open(io.BytesIO(png)).convert("RGBA")
        body = source.crop((_BODY_X - half, 0, _BODY_X + half, source.height))
        box = body.getbbox()
        if box is None:
            raise ValueError("빈 캐릭터 이미지")
        top = max(box[1], box[3] - 78)  # 높은 장식은 패널 위로 넘치지 않게 자른다
        body = body.crop((0, top, body.width, box[3]))
        body = body.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
        factor = _ZOOM * _SCALE
        body = body.resize((body.width * factor, body.height * factor), Image.NEAREST)
        self.image.paste(
            body,
            (round(cx * _SCALE - body.width / 2), _BASE_Y * _SCALE - body.height),
            body,
        )


def render_race_card(card: RaceCard) -> bytes:
    """카드 → PNG 바이트. 캐릭터 이미지가 깨졌으면 예외(호출자가 글로 대신한다)."""
    count = len(card.runners)
    centers = _CENTERS[count]
    focus = count - 1 if card.focus is None else card.focus
    c = _Canvas()
    c.box(8, 8, _W - 8, _H - 8, 16, _PANEL)
    c.box(40, _BASE_Y - 1, 740, _BASE_Y + 2, 1, _LINE)

    for runner, x in zip(card.runners, centers, strict=True):
        c.character(runner.image, x, _HALF[count])
    for i, runner in enumerate(card.runners):
        highlight = card.focus is not None and i == focus
        limit = _NAME_WIDTH[count]
        name = c.printable(runner.name) or runner.alt_name
        name = c.fit(name, 27, True, limit)
        c.text(
            centers[i], _BASE_Y + 14, name, 27, EXP if highlight else _NAME, bold=True
        )
        c.text(centers[i], _BASE_Y + 49, runner.detail, 20 if count == 2 else 19, _TEXT)

    size = 28 if count == 2 else 20
    for i, gap in enumerate(card.gaps):
        # 내 위치에서는 바로 위와의 격차만 강조한다.
        color = EXP if count == 2 or i == focus else _GRAY
        c.pill((centers[i] + centers[i + 1]) / 2, 30, gap, size, _DARK, color)
    if card.badge:  # 세 명이면 위쪽에 자리가 없어 막대 아래에 둔다
        y = 84 if count == 2 else _BAR_Y + 12
        c.pill(_W / 2, y, card.badge, 17, _BADGE_TEXT, _BADGE_BG)

    values = [r.value for r in card.runners]
    low, high = math.floor(min(values)), math.floor(max(values)) + 1

    def bar_x(value: float) -> float:
        return _BAR_X1 + (value - low) / (high - low) * (_BAR_X2 - _BAR_X1)

    c.box(_BAR_X1, _BAR_Y - 5, _BAR_X2, _BAR_Y + 5, 5, _LINE)
    if count == 2:
        c.box(bar_x(values[0]), _BAR_Y - 5, bar_x(values[1]), _BAR_Y + 5, 0, EXP)
    for i in sorted(range(count), key=lambda i: i == focus):  # 강조할 점을 위에
        c.dot(bar_x(values[i]), _BAR_Y, 10, EXP if i == focus else _GRAY)
    c.text(_BAR_X1, _BAR_Y + 16, f"Lv.{low}", 18, _MUTED, anchor="la")
    c.text(_BAR_X2, _BAR_Y + 16, f"Lv.{high}", 18, _MUTED, anchor="ra")
    c.text(_W / 2, _BAR_Y + 16, card.caption, 18, _TEXT)

    out = io.BytesIO()
    c.image.quantize(200).save(out, "PNG", optimize=True)
    return out.getvalue()
