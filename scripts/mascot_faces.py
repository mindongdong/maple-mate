"""안내 화면의 마스코트 네 장을 `site/public/mascot/` 에 그린다 (#303).

사이트의 마스코트(`site/public/mascot.png`)에 눈과 작은 표시만 덧그린다. 봇은 사이트에 올라간 주소를
임베드의 썸네일로 쓴다(`bot/embeds.py` 의 `Mate`). 카드 안의 얼굴(`maple_mate/bot/assets/mate.webp`)도 함께 그린다. 디스코드가 같은 주소의 그림을 한동안 기억할 수 있어,
모양을 바꾸면 파일 이름과 `Mate` 의 주소도 함께 바꾼다.

실행(레포 루트):
    PYTHONPATH=. uv run python scripts/mascot_faces.py
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

from maple_mate.bot import canvas
from maple_mate.bot.embeds import Mate

_PUBLIC = Path(__file__).resolve().parents[1] / "site/public"
OUT = _PUBLIC / "mascot"
CARD_FACE = Path(canvas.__file__).parent / "assets/mate.webp"

SIZE = 256
_ORIGINAL = 512  # 아래 좌표는 모두 원본의 픽셀이다
_ZOOM = 2  # 두 배로 그린 뒤 줄여 선을 매끄럽게 한다
_LEFT, _RIGHT = (131, 322), (289, 340)  # 두 눈의 가운데
_TILT = 11  # 얼굴이 기운 각도

_INK, _SKIN = (92, 46, 30, 255), (255, 238, 228, 255)
_WHITE, _MOUTH = (255, 255, 255, 255), (244, 128, 128, 255)
_BLUE, _GOLD = (122, 190, 240, 255), (250, 204, 21, 255)
_GREY, _SLATE = (148, 155, 170, 255), (108, 122, 150, 255)

Point = tuple[float, float]
Color = tuple[int, int, int, int]


def _scaled(points: Iterable[Point]) -> list[Point]:
    return [(x * _ZOOM, y * _ZOOM) for x, y in points]


def _line(
    draw: ImageDraw.ImageDraw, points: Sequence[Point], width: float, fill: Color = _INK
) -> None:
    """양 끝이 둥근 선."""
    points, width = _scaled(points), width * _ZOOM
    draw.line(points, fill, width, joint="curve")
    for x, y in (points[0], points[-1]):
        half = width / 2
        draw.ellipse((x - half, y - half, x + half, y + half), fill)


def _tilted(center: Point, points: Iterable[Point]) -> list[Point]:
    """가운데에서 잰 점들을 얼굴만큼 기울여 옮긴다."""
    cos, sin = math.cos(math.radians(_TILT)), math.sin(math.radians(_TILT))
    x0, y0 = center
    return [(x0 + x * cos - y * sin, y0 + x * sin + y * cos) for x, y in points]


def _arc(center: Point, rx: float, ry: float) -> list[Point]:
    """웃는 눈의 곡선. ry 가 음수면 감은 눈이다."""
    steps = [math.pi * i / 24 for i in range(25)]
    return _tilted(center, [(-rx * math.cos(t), -ry * math.sin(t)) for t in steps])


def _erase(image: Image.Image, *eyes: Point) -> None:
    """눈을 살색으로 덮는다."""
    mask = Image.new("L", image.size)
    for x, y in eyes:
        box = _scaled([(x - 38, y - 38), (x + 38, y + 38)])
        ImageDraw.Draw(mask).ellipse([*box[0], *box[1]], 255)
    image.paste(_SKIN, (0, 0), mask.filter(ImageFilter.GaussianBlur(3)))


def _z(draw: ImageDraw.ImageDraw, x: float, y: float, side: float, width: int) -> None:
    points = [(x, y), (x + side, y), (x, y + side), (x + side, y + side)]
    _line(draw, points, width + 9, _WHITE)
    _line(draw, points, width, _SLATE)


def _sweat(draw: ImageDraw.ImageDraw, x: float, y: float, size: float) -> None:
    for grow, fill in ((6, _INK), (0, _BLUE)):
        turns = [math.radians(-35 + 250 * i / 24) for i in range(25)]
        round_ = [
            (x + (size + grow) * math.cos(t) * 0.86, y + (size + grow) * math.sin(t))
            for t in turns
        ]
        draw.polygon(_scaled([(x, y - 1.5 * size - grow * 1.6), *round_]), fill)
    shine = _scaled(
        [(x - size * 0.5, y - size * 0.1), (x - size * 0.12, y + size * 0.45)]
    )
    draw.ellipse([*shine[0], *shine[1]], _WHITE)


def draw_face(mate: Mate) -> Image.Image:
    source = Image.open(_PUBLIC / "mascot.png").convert("RGBA")
    side = _ORIGINAL * _ZOOM
    face = source.resize((side, side), Image.LANCZOS)
    draw = ImageDraw.Draw(face)
    if mate is Mate.HELLO:  # 한쪽 눈 찡긋
        _erase(face, _RIGHT)
        _line(draw, _arc(_RIGHT, 27, 20), 9)
    elif mate is Mate.SLEEP:
        _erase(face, _LEFT, _RIGHT)
        for x, y in (_LEFT, _RIGHT):
            _line(draw, _arc((x, y - 4), 27, -15), 9)
    elif mate is Mate.STUCK:  # 처진 눈썹
        _line(draw, [(100, 284), (150, 268)], 8)
        _line(draw, [(268, 290), (314, 316)], 8)
    else:  # 웃는 눈과 벌린 입
        _erase(face, _LEFT, _RIGHT)
        for x, y in (_LEFT, _RIGHT):
            _line(draw, _arc((x, y + 8), 28, 24), 9)
        turns = [math.pi * i / 16 for i in range(17)]
        lips = [(19 * math.cos(t), 30 * math.sin(t)) for t in turns]
        mouth = _tilted((203, 366), [(-19, 0), (19, 0), *lips])
        draw.polygon(_scaled(mouth), _MOUTH)
        _line(draw, [*mouth, mouth[0]], 7)

    # 네 장 모두 같은 크기와 자리다. 얼굴은 왼쪽 아래에 두고 오른쪽 위에 표시를 그린다
    small = int(side * 0.9)
    sheet = Image.new("RGBA", (side, side))
    body = face.resize((small, small), Image.LANCZOS)
    sheet.alpha_composite(body, (0, side - small + int(side * 0.03)))
    draw = ImageDraw.Draw(sheet)
    if mate is Mate.HELLO:
        for mark in ([(438, 96), (462, 62)], [(462, 122), (498, 104)]):
            _line(draw, mark, 11, _GREY)
    elif mate is Mate.SLEEP:
        _z(draw, 392, 62, 30, 10)
        _z(draw, 436, 14, 46, 12)
    elif mate is Mate.STUCK:
        _sweat(draw, 356, 322, 21)
    else:
        for mark in (
            [(414, 72), (424, 34)],
            [(446, 92), (476, 60)],
            [(468, 122), (504, 108)],
        ):
            _line(draw, mark, 11, _GOLD)
    return sheet.resize((SIZE, SIZE), Image.LANCZOS)


def _card_face() -> Image.Image:
    """카드 안의 얼굴. 인사하는 그림에서 오른쪽 위의 표시를 지우고 여백을 자른다."""
    face = draw_face(Mate.HELLO)
    face.paste((0, 0, 0, 0), (206, 0, SIZE, 76))
    return face.crop((3, 44, 232, 253))


def main() -> None:
    _card_face().save(CARD_FACE, lossless=True)
    OUT.mkdir(exist_ok=True)
    for mate in Mate:
        path = OUT / mate.value.rpartition("/")[2]
        draw_face(mate).save(path, optimize=True)
        print(f"{path}: {path.stat().st_size // 1024}KB")


if __name__ == "__main__":
    main()
