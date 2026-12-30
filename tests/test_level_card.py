"""레벨 카드 (#97, #297) — 사람마다 이름표, 레벨, 경험치 막대. 자는 어느 카드에서나 같다."""

from __future__ import annotations

from dataclasses import replace

import pytest

from maple_mate.bot.canvas import ACCENT, MUTED, NAME, NEUTRAL, TEXT
from maple_mate.bot.level_card import Racer, percents, render_level

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

_LONG = "WWMMWWMMWWMM"
_FLOORS = {2: 322, 3: 296}


def _racers(*values: float, me: int = 0) -> list[Racer]:
    """뒤 → 앞. 맨 앞이 1위, me 위가 나."""
    count = len(values)
    return [
        Racer(
            f"캐릭{place}",
            f"별명{place}",
            int(value),
            value % 1,
            rank=f"{place}위",
            accent=place == 1,
            mine=place == me,
            image=PICTURE,
        )
        for place, value in zip(range(count, 0, -1), values, strict=True)
    ]


def _render(*values: float, me=0, week="", accent=None, **marks) -> bytes:
    gaps = [("0.4레벨 차", i == accent) for i in range(len(values) - 1)]
    return render_level(_racers(*values, me=me), gaps, week=week, **marks)


def _bar(card: bytes, i: int, count: int) -> tuple[float, float]:
    """i 번째 사람 막대의 (채운 길이, 막대 높이)."""
    image = opened(card)
    width = 780 / count
    floor = _FLOORS[count]
    box = (i * width, floor + 130, (i + 1) * width, floor + 162)
    x1, y1, x2, y2 = painted(image, ACCENT if i == count - 1 else TEXT, box)
    return x2 - x1, y2 - y1


@pytest.mark.parametrize("others", [(287.95, 288.9), (200.0, 299.0)])
def test_the_same_progress_is_as_long_on_every_card(others):
    behind, ahead = others
    length, height = _bar(_render(behind, 288.25, ahead), 1, 3)
    assert length == pytest.approx(184 / 4, abs=1) and height == pytest.approx(
        10, abs=1
    )
    length, _ = _bar(_render(288.25, ahead), 0, 2)
    assert length == pytest.approx(232 / 4, abs=1)


def test_everyone_has_a_nickname_a_character_a_rank_and_a_level(monkeypatch):
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54, me=2)
    color = {value: color for value, *_, color in drawn}
    size = {value: size for value, _, _, size, _ in drawn}
    for place in (1, 2, 3):
        first = place == 1
        assert color[f"별명{place}"] == (ACCENT if first else NAME)
        assert color[f"{place}위"] == (ACCENT if first else TEXT)
        assert color[f" · 캐릭{place}"] == MUTED
    assert [value for value, *_ in drawn].count(" (나)") == 1
    assert {"레벨", "Lv.287", "Lv.288", "84%", "19%", "54%"} <= {
        value.strip() for value in size
    }
    assert size["Lv.288"] == 36 == max(size.values())


def test_nobody_is_me_on_a_card_without_me(monkeypatch):
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54)
    assert not any("(나)" in value for value, *_ in drawn)


@pytest.mark.parametrize(
    ("levels", "written"),
    [
        # 같은 % 인데 차이가 있으면 둘 다 자세히 적는다
        ([(288, 0.5409), (288, 0.5482)], ["54.09%", "54.82%"]),
        ([(287, 0.1), (288, 0.5409), (288, 0.5482)], ["10%", "54.09%", "54.82%"]),
        ([(288, 0.5409), (288, 0.5409), (288, 0.5482)], ["54.09%"] * 2 + ["54.82%"]),
        # 차이가 없거나, 레벨이 다르거나, % 가 다르다
        ([(288, 0.5409), (288, 0.5409)], ["54%", "54%"]),
        ([(287, 0.5409), (288, 0.5482)], ["54%", "54%"]),
        ([(288, 0.19), (288, 0.54)], ["19%", "54%"]),
        # 다음 레벨이 되기 전에는 100% 로 적지 않는다
        ([(299, 0.99999)], ["99%"]),
        ([(299, 0.99995), (299, 0.99999)], ["99.99%", "99.99%"]),
    ],
)
def test_percents_get_two_decimals_only_to_tell_two_people_apart(levels, written):
    assert percents(levels) == written


def test_progress_read_from_a_float_keeps_its_percent():
    assert percents([(288, 288.19 - 288), (288, 288.54 - 288)]) == ["19%", "54%"]
    close = [(288, 288.5409 - 288), (288, 288.5482 - 288)]
    assert percents(close) == ["54.09%", "54.82%"]


@pytest.mark.parametrize("count", [2, 3])
def test_gaps_lie_on_the_floor_between_two_people(count):
    """머리를 덮지 않고, 나와 바로 위 친구 사이만 주황이다."""
    values = (287.84, 288.19, 288.54)[-count:]
    floor = _FLOORS[count]
    image = opened(_render(*values, accent=count - 2))
    above = (0, 0, 780, floor + 20)
    left, top, right, bottom = painted(image, ACCENT, above)
    assert floor - 22 <= top < floor < bottom <= floor + 22
    ahead = {2: (196, 584), 3: (390, 638)}[count]
    assert ahead[0] < left < right < ahead[1]
    grey = painted(image, NEUTRAL, (0, floor - 4, 780, floor + 4), near=2)
    assert (grey is None) == (count == 2)


def test_my_week_says_whose_it_is(monkeypatch):
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54, me=2, week="0.4레벨")
    [size] = [
        size
        for value, _, _, size, _ in drawn
        if value == "별명2 님은 7일 동안 0.4레벨 올랐어요"
    ]
    assert size == 20


@pytest.mark.parametrize("count", [2, 3])
def test_long_words_stay_inside(monkeypatch, count):
    boxes = text_boxes(monkeypatch)
    racers = [
        replace(racer, name=_LONG, owner=_LONG * 3, rank="공동 119위", image=image)
        for racer, image in zip(
            _racers(*[299.99] * count, me=2), [None, b"broken", None], strict=False
        )
    ]
    gaps = [("100.5레벨 차", True)] * (count - 1)
    card = render_level(racers, gaps, week="0.4레벨", challengers=True, stale=True)
    assert all(24 <= x1 / 2 and x2 / 2 <= 756 for _, (x1, _, x2, _), _ in boxes)
    [week] = [value for value, *_ in boxes if "7일" in value]
    assert week.startswith(_LONG) and week.endswith("… 님은 7일 동안 0.4레벨 올랐어요")
    assert {"챌린저스", "지금 값이 아니에요"} <= {value for value, *_ in boxes}
    assert len(card) <= 300_000


def test_a_nickname_that_cannot_be_drawn_is_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    me = replace(_racers(288.1, 288.2, me=2)[0], owner="🍁")
    render_level([me, _racers(288.2)[0]], [("0.1레벨 차", True)], week="0.4레벨")
    words = [value for value, *_ in drawn]
    assert "캐릭2" in words and "캐릭2 님은 7일 동안 0.4레벨 올랐어요" in words


@pytest.mark.parametrize(
    ("values", "week", "height"),
    [
        ((288.1, 288.2), "", 492),
        ((288.1, 288.2), "0.4레벨", 528),
        ((288.0, 288.1, 288.2), "", 470),
        ((288.0, 288.1, 288.2), "0.4레벨", 506),
    ],
)
def test_only_my_week_adds_height(values, week, height):
    card = opened(_render(*values, me=1, week=week, challengers=True, stale=True))
    assert (card.width / 2, card.height / 2) == (780, height)
