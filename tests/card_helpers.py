"""카드 테스트가 함께 쓰는 도우미 — 만든 그림을 다시 열어 색을 센다."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageChops, ImageSequence

from maple_mate.bot.canvas import SCALE

_CHARACTERS = Path(__file__).resolve().parents[1] / "site/scripts/characters"
# 리뉴얼에서 없애거나 새로 그릴 카드. 갤러리와 토큰 검사에서 빠진다. 그 이슈가 줄을 뺀다.
OLD_CARDS: set[str] = set()
PICTURE = (_CHARACTERS / "mage_A00_E02.png").read_bytes()  # 주황·회색이 없는 그림


def opened(data: bytes) -> Image.Image:
    """움직이는 그림은 마지막 장."""
    image = Image.open(io.BytesIO(data))
    image.seek(getattr(image, "n_frames", 1) - 1)
    return image.convert("RGB")


def frames(data: bytes) -> list[tuple[Image.Image, int]]:
    """움직이는 그림의 장마다 (그림, 밀리초). 멈춘 그림은 한 장이고 시간이 0 이다."""
    shown = []
    for frame in ImageSequence.Iterator(Image.open(io.BytesIO(data))):
        frame.load()
        shown.append((frame.convert("RGB"), frame.info.get("duration", 0)))
    return shown


def far(a: Image.Image, b: Image.Image) -> int:
    """두 그림이 가장 많이 다른 곳의 차이(0~255). 압축하면 같은 그림도 조금씩 다르다."""
    return max(high for _, high in ImageChops.difference(a, b).getextrema())


def painted(image: Image.Image, color, box=None, *, near=8) -> tuple[float, ...] | None:
    """color 로 칠한 곳을 감싸는 네모(논리 픽셀). box = 찾을 범위. 없으면 None.

    near = 그림을 압축하며 생기는 차이. 카드 바탕과 비슷한 `tile` 은 작게 넘긴다.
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
    original = Canvas._write

    def write(draw, x, y, runs, fill):
        boxes = []
        at = x
        for run, font in runs:
            boxes.append(draw.textbbox((at, y), run, font=font, anchor="ls"))
            at += font.getlength(run)
        lefts, tops, rights, bottoms = zip(*boxes, strict=True)
        box = min(lefts), min(tops), max(rights), max(bottoms)
        drawn.append(("".join(run for run, _ in runs), box, draw.im.size))
        original(draw, x, y, runs, fill)

    monkeypatch.setattr(Canvas, "_write", staticmethod(write))
    return drawn


def bodies(monkeypatch) -> list[tuple]:
    """세우는 캐릭터를 (그림, x, 뜬 높이) 로 모은다."""
    from maple_mate.bot.canvas import Canvas

    drawn: list[tuple] = []
    original = Canvas.character

    def character(self, image, cx, floor, *, up=0, **kwargs):
        drawn.append((image, cx, up))
        original(self, image, cx, floor, up=up, **kwargs)

    monkeypatch.setattr(Canvas, "character", character)
    return drawn


def zooms(monkeypatch) -> dict[float, set[float]]:
    """세운 자리마다 캐릭터를 그린 배율. 장마다 같아야 한다."""
    from maple_mate.bot.canvas import Canvas

    drawn: dict[float, set[float]] = {}
    original = Canvas._paste

    def paste(self, body, cx, floor, zoom):
        drawn.setdefault(cx, set()).add(zoom)
        original(self, body, cx, floor, zoom)

    monkeypatch.setattr(Canvas, "_paste", paste)
    return drawn


def tall(top: int) -> bytes:
    """머리 끝이 top 이고 발이 200 에 있는 캐릭터 그림."""
    image, out = Image.new("RGBA", (300, 300)), io.BytesIO()
    image.paste((200, 80, 80, 255), (130, top, 170, 200))
    image.save(out, "PNG")
    return out.getvalue()


def texts(monkeypatch, *, parts: bool = False) -> list[tuple]:
    """그리는 글을 (글, x, y, 크기, 색) 으로 모은다. 색을 이어 칠한 글은 색이 여럿이다.

    `3억 8210만` 처럼 숫자와 단위를 나눠 그리는 수치도 한 글이다. parts 면 나눈 그대로 온다.
    """
    from maple_mate.bot.canvas import Canvas

    drawn: list[tuple] = []
    text, number = Canvas.text, Canvas.number

    def write(self, x, y, value, size, fill, **kwargs):
        drawn.append((value, x, y, size, fill))
        text(self, x, y, value, size, fill, **kwargs)

    def count(self, x, y, value, size, fill, **kwargs):
        before = len(drawn)
        number(self, x, y, value, size, fill, **kwargs)
        if not parts:
            drawn[before:] = [(value, x, y, size, fill)]

    monkeypatch.setattr(Canvas, "text", write)
    monkeypatch.setattr(Canvas, "number", count)
    return drawn


def colors(fill) -> set[tuple]:
    """글의 색. 한 색이면 하나, 이어 칠했으면 여럿."""
    return {fill} if isinstance(fill[0], int) else set(fill)


def tinted(fill, metal) -> bool:
    """금·은·동이나 주황 같은 색 묶음(metal)으로 칠했는지."""
    return colors(fill) <= set(metal)
