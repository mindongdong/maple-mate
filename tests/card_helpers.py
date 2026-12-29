"""카드 테스트가 함께 쓰는 도우미 — 만든 그림을 다시 열어 색을 센다."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageChops

from maple_mate.bot.canvas import SCALE

_CHARACTERS = Path(__file__).resolve().parents[1] / "site/scripts/characters"
# 리뉴얼에서 없애거나 새로 그릴 카드. 갤러리와 토큰 검사에서 빠진다. 그 이슈가 줄을 뺀다.
OLD_CARDS = {
    "bitik_card.py",
    "item_card.py",
    "leaderboard_image.py",
    "scheduler_card.py",
    "spec_card.py",
    "table_image.py",
}
PICTURE = (_CHARACTERS / "mage_A00_E02.png").read_bytes()  # 주황·회색이 없는 그림


def opened(data: bytes) -> Image.Image:
    return Image.open(io.BytesIO(data)).convert("RGB")


def painted(image: Image.Image, color, box=None, *, near=8) -> tuple[float, ...] | None:
    """color 로 칠한 곳을 감싸는 네모(논리 픽셀). box = 찾을 범위. 없으면 None.

    near = 팔레트로 줄이며 생기는 차이. 카드 바탕과 비슷한 `tile` 은 작게 넘긴다.
    """
    left, top = box[:2] if box else (0, 0)
    if box:
        image = image.crop([round(v * SCALE) for v in box])
    difference = ImageChops.difference(image, Image.new("RGB", image.size, color))
    channels = [band.point(lambda v: 255 * (v <= near)) for band in difference.split()]
    red, green, blue = channels
    found = ImageChops.multiply(ImageChops.multiply(red, green), blue).getbbox()
    if found is None:
        return None
    x1, y1, x2, y2 = (v / SCALE for v in found)
    return left + x1, top + y1, left + x2, top + y2


def text_boxes(monkeypatch) -> list[tuple]:
    """그리는 글을 (글, 글자가 칠해지는 네모, 그림 크기) 로 모은다(실제 픽셀)."""
    from maple_mate.bot.canvas import Canvas

    drawn: list[tuple] = []
    original = Canvas.text

    def text(self, x, y, value, size, fill, *, bold=False, anchor="ma"):
        at, font = (x * SCALE, y * SCALE), self.font(size, bold)
        box = self.draw.textbbox(at, value, font=font, anchor=anchor)
        drawn.append((value, box, self.image.size))
        original(self, x, y, value, size, fill, bold=bold, anchor=anchor)

    monkeypatch.setattr(Canvas, "text", text)
    return drawn


def texts(monkeypatch) -> list[tuple]:
    """그리는 글을 (글, x, y, 크기, 색) 으로 모은다."""
    from maple_mate.bot.canvas import Canvas

    drawn: list[tuple] = []
    original = Canvas.text

    def text(self, x, y, value, size, fill, **kwargs):
        drawn.append((value, x, y, size, fill))
        original(self, x, y, value, size, fill, **kwargs)

    monkeypatch.setattr(Canvas, "text", text)
    return drawn
