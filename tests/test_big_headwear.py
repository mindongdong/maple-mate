"""큰 머리 장식 (#377) — 얼굴 칸에 탈이 다 보이고, 전신을 세우는 카드에서 귀 끝이 잘리지 않는다."""

from __future__ import annotations

from datetime import datetime

import pytest

from maple_mate.bot.achievement_card import Winner, render_achievement_together
from maple_mate.bot.canvas import Canvas, load_character
from maple_mate.bot.daily_card import Deed, Star, render_daily
from maple_mate.bot.embeds import KST
from maple_mate.bot.enhance_card import EnhanceStar, render_destroy, render_success
from maple_mate.bot.item_brag_card import render_brag
from maple_mate.bot.item_compare_card import Gear, Wearer
from maple_mate.bot.level_card import Racer, render_level
from maple_mate.bot.newcomer_card import render_newcomer
from maple_mate.bot.news_card import Passing, render_gap, render_overtake
from maple_mate.bot.plan_card import Member, render_plan
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.solo_card import render_solo
from scripts.card_gallery import masked

from .card_helpers import PICTURE, painted

SKIN = (126, 196, 178)  # 탈의 색
BIG = masked(PICTURE)


def _racer(name: str, **kwargs) -> Racer:
    given = {"rank": 1, "image": BIG} | kwargs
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
        [_racer("가", image=PICTURE, rank=2), _racer("나")], [("0.1레벨", False)]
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
        _racer("가", image=PICTURE, rank=2),
        _racer("나"),
        Passing(PICTURE, [BIG] * 4, BIG),
        motion=True,
    ),
    "일정": lambda: render_plan(
        "하드 세렌 약속",
        datetime(2027, 1, 5, 21, 30, tzinfo=KST),
        [Member("가", "가", walk=[BIG] * 4), Member("나", "나", walk=[PICTURE] * 4)],
        started=True,
        frame_ms=180,
    ),
    "추격": lambda: render_gap(
        _racer("가", rank=2), _racer("나", image=PICTURE), "추격", "0.8레벨", "0.3레벨"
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


@pytest.mark.parametrize("radius", [21, 26, 32])
def test_a_face_shows_the_whole_mask(radius):
    canvas = Canvas(80, 80)
    canvas.face(load_character(BIG), 40, 40, radius)
    left, top, right, bottom = painted(canvas.image, SKIN, near=0)
    assert right - left > radius * 1.5 and bottom - top > radius * 1.5
    eyes = painted(canvas.image, (255, 255, 255), near=0)
    assert eyes is not None and eyes[2] - eyes[0] > radius * 0.6


@pytest.mark.parametrize("name", _CARDS)
def test_the_ears_are_whole_on_every_card(monkeypatch, name):
    """자르지 않고 몸째 줄인다. 움직여도 장마다 크기가 같다."""
    worn = []
    paste = Canvas._paste

    def spy(self, body, cx, floor, zoom):
        if painted(body.convert("RGB"), SKIN, near=0):
            worn.append((body.height, zoom, floor * 2 - round(body.height * zoom * 2)))
        paste(self, body, cx, floor, zoom)

    monkeypatch.setattr(Canvas, "_paste", spy)
    _CARDS[name]()
    _, top, _, foot = load_character(BIG).getbbox()
    assert {height for height, *_ in worn} == {foot - top}
    assert len({zoom for _, zoom, _ in worn}) == 1
    assert all(at >= 0 for *_, at in worn)  # 카드의 위로도 넘치지 않는다
