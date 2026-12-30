"""한 명 카드 (#97, #296) — 참여 1명, 참여 전, 나만 값이 있을 때."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, LINE, MUTED, TEXT
from maple_mate.bot.solo_card import render_solo

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

_ME = ("단풍이", "민지", "2억 8700만")
_REST = {"title": "전투력", "detail": "Lv.286 79%"}
_INVITE = "친구가 참여하면 여기에서 함께 비교해요"


def test_the_value_is_the_biggest_and_the_nickname_comes_next(monkeypatch):
    drawn = texts(monkeypatch)
    render_solo(*_ME, **_REST, caption=_INVITE, image=PICTURE)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["2억 8700만"] == 56
    assert size["민지"] == 28
    assert size["Lv.286 79% · 단풍이"] == size[_INVITE] == 20
    assert "전투력" in size


@pytest.mark.parametrize("image", [PICTURE, None, b"broken"])
def test_nobody_is_orange(image):
    card = opened(render_solo(*_ME, **_REST, caption=_INVITE, image=image))
    assert painted(card, ACCENT) is None


@pytest.mark.parametrize(
    ("extra", "height"),
    [
        ({}, 340),
        ({"caption": _INVITE}, 380),
        ({"caption": _INVITE, "challengers": True, "stale": True}, 380),
    ],
)
def test_only_the_caption_adds_height(extra, height):
    card = opened(render_solo(*_ME, **_REST, **extra))
    assert (card.width / 2, card.height / 2) == (780, height)


@pytest.mark.parametrize("owner", ["", "🍁", "단풍이"])
def test_one_name_is_written_once(monkeypatch, owner):
    drawn = texts(monkeypatch)
    render_solo("단풍이", owner, "상위 34%", title="강화 운")
    assert [value for value, *_ in drawn if "단풍이" in value] == ["단풍이"]


def test_long_words_stay_inside(monkeypatch):
    boxes, drawn = text_boxes(monkeypatch), texts(monkeypatch)
    name = "WWMMWWMMWWMM🍁"
    render_solo(name, "W" * 32, "1234억 5678만", **_REST, image=PICTURE)
    assert all(box[2] / 2 <= 756 for _, box, _ in boxes)
    [value] = [size for word, _, _, size, _ in drawn if word == "1234억 5678만"]
    assert value == 36
    [detail] = [word for word, *_, color in drawn if color == MUTED]
    assert detail.startswith("Lv.286 79% · WW") and detail.endswith("…")


def test_the_tries_are_written_under_the_value(monkeypatch):
    drawn = texts(monkeypatch)
    card = render_solo("단풍이", "민지", "상위 34%", title="강화 운", sub="강화 12번")
    place = {value: (x, y, size, color) for value, x, y, size, color in drawn}
    value, sub = place["상위 34%"], place["강화 12번"]
    assert sub[0] == value[0] and value[1] < sub[1] < 316
    assert sub[2:] == (20, MUTED)
    assert opened(card).height / 2 == 340  # 카드 높이는 그대로다


def test_the_level_has_an_exp_bar(monkeypatch):
    drawn = texts(monkeypatch)
    card = opened(render_solo("단풍이", "민지", "Lv.286", title="레벨", exp=0.75))
    place = {value: (x, y, size, color) for value, x, y, size, color in drawn}
    level, percent = place["Lv.286"], place["75%"]
    assert level[2] == 56 and level[1] == percent[1] < 260
    assert percent[2:] == (24, TEXT)
    below = (400, 255, 756, 275)
    assert painted(card, TEXT, below) == pytest.approx((400, 260, 625, 270), abs=1)
    assert painted(card, LINE, below)[2] == pytest.approx(700, abs=1)
    assert painted(card, ACCENT) is None and card.height / 2 == 340
