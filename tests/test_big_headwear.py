"""큰 머리 장식 (#377) — 얼굴 칸에 얼굴이 보이고, 전신을 세우는 카드에서 귀 끝이 잘리지 않는다."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageSequence

from maple_mate.bot.achievement_card import Winner, render_achievement_together
from maple_mate.bot.canvas import SCALE, Canvas, load_character
from maple_mate.bot.daily_card import Deed, Star, render_daily
from maple_mate.bot.enhance_card import EnhanceStar, render_destroy, render_success
from maple_mate.bot.item_brag_card import render_brag
from maple_mate.bot.item_compare_card import Gear, Wearer
from maple_mate.bot.level_card import Racer, render_level
from maple_mate.bot.newcomer_card import render_newcomer
from maple_mate.bot.news_card import Passing, render_gap, render_overtake
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.solo_card import render_solo
from scripts.card_gallery import masked

from .card_helpers import PICTURE, opened, painted

_SAMPLES = sorted(
    (Path(__file__).resolve().parents[1] / "site/scripts/characters").glob("*.png")
)
SKIN = (126, 196, 178)  # 탈의 색
BIG = masked(PICTURE)


def _looks(data: bytes) -> list[tuple[float, float]]:
    """장마다 탈의 (폭, 높이)."""
    boxes = [
        painted(frame.convert("RGB"), SKIN, near=10)
        for frame in ImageSequence.Iterator(Image.open(io.BytesIO(data)))
    ]
    return [(x2 - x1, y2 - y1) for x1, y1, x2, y2 in filter(None, boxes)]


def _racer(name: str, **kwargs) -> Racer:
    given = {"rank": "1위", "image": BIG} | kwargs
    return Racer(name, name, 288, 0.5, **given)


def _stand(rank: int, image: bytes = PICTURE) -> Stand:
    return Stand("가", "가", "1억", rank, frames=[image] * 4)


def _star(image: bytes) -> Star:
    return Star("가", "가", [Deed("Lv.288")], image, image)


_CARDS = {
    "시상대": lambda: render_podium(
        [_stand(2), _stand(1, BIG), _stand(3)],
        title="전투력",
        frame_ms=180,
    ),
    "두 명": lambda: render_podium(
        [_stand(2, BIG), _stand(1)],
        title="전투력",
        frame_ms=180,
    ),
    "레벨": lambda: render_level(
        [_racer("가", image=PICTURE), _racer("나")], [("0.1레벨 차", False)]
    ),
    "한 명": lambda: render_solo("가", "가", "1억", title="전투력", image=BIG),
    "자랑": lambda: render_brag(Wearer("가", "가", BIG, Gear("검", None, 17))),
    "새 친구": lambda: render_newcomer(
        "가", "가", 288, image=BIG, walk=[BIG] * 4, jump=BIG, motion=True
    ),
    "강화": lambda: render_success(
        EnhanceStar("가", "가", "검", BIG, BIG), 22, motion=True
    ),
    "파괴": lambda: render_destroy(EnhanceStar("가", "가", "검", BIG), 21),
    "역전": lambda: render_overtake(
        _racer("가", image=PICTURE),
        _racer("나"),
        Passing(PICTURE, [BIG] * 4, BIG),
        motion=True,
    ),
    "추격": lambda: render_gap(
        _racer("가"), _racer("나", image=PICTURE), "추격", "0.8레벨 차", "0.3레벨 차"
    ),
    "일일 소식": lambda: render_daily([_star(BIG), _star(PICTURE)], motion=True),
    "업적": lambda: render_achievement_together(
        [Winner("가", "가", BIG, BIG), Winner("나", "나", None, None)],
        "하드 세렌",
        "첫 격파",
        "이름",
        motion=True,
    ),
}


@pytest.mark.parametrize("path", _SAMPLES, ids=lambda path: path.stem)
def test_an_ordinary_face_is_the_same(path):
    """얼굴 자리 32×32 를 그대로 키운 그림이다."""
    image = load_character(path.read_bytes())
    canvas = Canvas(64, 64)
    canvas.face(image, 0, 0, 64, radius=0)
    face = image.crop((134, 138, 166, 170)).transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    face = face.resize((128, 128), Image.Resampling.NEAREST)
    expected = Canvas(64, 64, (30, 31, 34)).image
    expected.paste(face, (0, 0), face)
    assert canvas.image.tobytes() == expected.tobytes()


@pytest.mark.parametrize("size", [44, 52, 64])
def test_a_face_shows_the_whole_mask(size):
    canvas = Canvas(size, size)
    canvas.face(load_character(BIG), 0, 0, size, radius=0)
    left, top, right, bottom = painted(canvas.image, SKIN, near=0)
    # 귀 끝은 조금 잘려도 탈의 얼굴은 다 보인다
    assert right - left > size * 0.9 and bottom - top > size * 0.9
    eyes = painted(canvas.image, (255, 255, 255), near=0)
    assert eyes is not None and eyes[2] - eyes[0] > size * 0.4


def test_a_tall_hat_leaves_the_face_in_its_cell():
    """얼굴이 보이는 높은 장식. 장식이 아무리 높아도 얼굴이 칸의 절반이다."""
    tall = Image.open(io.BytesIO(PICTURE)).convert("RGBA")
    tall.paste(SKIN, (140, 20, 160, 130))
    canvas = Canvas(52, 52)
    canvas.face(tall, 0, 0, 52, radius=0)
    _, top, _, bottom = painted(canvas.image, SKIN, near=0)
    assert top == 0 and 13 < bottom < 26


@pytest.mark.parametrize("name", _CARDS)
def test_the_ears_are_whole_on_every_card(name):
    """자르지 않고 전신을 작게 그린다. 움직여도 장마다 크기가 같다."""
    x1, y1, x2, y2 = painted(opened(BIG), SKIN, near=0)
    looks = _looks(_CARDS[name]())
    width, height = looks[-1]
    assert abs(height / width - (y2 - y1) / (x2 - x1)) < 0.03
    assert {tall for _, tall in looks} == {height}
    # 걸어 들어올 때는 카드 끝에 걸려 폭이 좁다
    assert max(wide for wide, _ in looks) == width


@pytest.mark.parametrize("zoom", [2, 2.5, 3, 3.5])
def test_the_body_shrinks_by_whole_dots_and_only_so_far(zoom):
    """도트가 고른 정수배이고, 아주 높은 장식도 2/3 까지만 줄이고 위를 자른다."""
    widths = {}
    for ears in (0, 24, 90):
        canvas = Canvas(400, 400)
        image = load_character(masked(PICTURE, ears))
        canvas.character(image, 200, 390, zoom=zoom, half=44, height=78)
        left, top, right, _ = painted(canvas.image, SKIN, near=0)
        widths[ears] = (right - left) * SCALE / 59
        assert top >= 390 - 78 * zoom - 1
    assert widths[0] == zoom * SCALE
    assert widths[0] > widths[24] >= widths[90] >= zoom * SCALE * 2 / 3
    assert all(width == int(width) for width in widths.values())


@pytest.mark.parametrize("path", _SAMPLES, ids=lambda path: path.stem)
def test_an_ordinary_body_is_the_same(path):
    """몸 중심에서 좌우 44, 발에서 78 을 그대로 키운 그림이다."""
    image = load_character(path.read_bytes())
    canvas = Canvas(300, 300)
    canvas.character(image, 150, 280, zoom=3, half=44, height=78)
    body = image.crop((106, 0, 194, 300))
    foot = body.getbbox()[3]
    body = body.crop((0, max(body.getbbox()[1], foot - 78), 88, foot))
    body = body.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    body = body.resize((88 * 6, body.height * 6), Image.Resampling.NEAREST)
    expected = Canvas(300, 300).image
    expected.paste(body, (300 - 44 * 6, 560 - body.height), body)
    assert canvas.image.tobytes() == expected.tobytes()
