"""레벨 카드 (#97, #297) — 사람마다 이름표, 레벨, 경험치 막대. 자는 어느 카드에서나 같다."""

from __future__ import annotations

from dataclasses import replace

import pytest

from maple_mate.bot import level_card
from maple_mate.bot.canvas import (
    ACCENT,
    BRONZE,
    GOLD,
    NEUTRAL,
    PAD,
    SILVER,
    Canvas,
)
from maple_mate.bot.level_card import Racer, percents, render_level

from .card_helpers import PICTURE, opened, text_boxes, texts, tinted

_LONG = "WWMMWWMMWWMM"


def _racers(*values: float) -> list[Racer]:
    """뒤 → 앞. 맨 앞이 1위."""
    count = len(values)
    return [
        Racer(
            f"캐릭{place}",
            f"별명{place}",
            int(value),
            value % 1,
            rank=place,
            image=PICTURE,
        )
        for place, value in zip(range(count, 0, -1), values, strict=True)
    ]


def _render(*values: float, week=None, accent=None, **marks) -> bytes:
    gaps = [("0.4레벨", i == accent) for i in range(len(values) - 1)]
    return render_level(_racers(*values), gaps, week=week, **marks)


@pytest.fixture
def bars(monkeypatch) -> list[tuple]:
    """그린 경험치 막대의 (길이, 채운 비율, 색)."""
    drawn: list[tuple] = []

    def exp_bar(c, x1, x2, y, ratio, fill, **kwargs):
        drawn.append((x2 - x1, ratio, fill))

    monkeypatch.setattr(level_card, "exp_bar", exp_bar)
    return drawn


@pytest.fixture
def medals(monkeypatch) -> list[int]:
    drawn: list[int] = []
    monkeypatch.setattr(Canvas, "medal", lambda self, x, y, r, rank: drawn.append(rank))
    return drawn


@pytest.mark.parametrize("values", [(287.95, 288.25, 288.9), (288.25, 299.0)])
def test_every_bar_is_the_whole_level(bars, values):
    """막대의 자는 언제나 그 레벨의 0~100% 다."""
    _render(*values)
    assert [ratio for _, ratio, _ in bars] == pytest.approx([v % 1 for v in values])
    assert len({length for length, *_ in bars}) == 1


def test_everyone_has_a_nickname_a_character_a_medal_and_a_level(
    monkeypatch, bars, medals
):
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54)
    words = {value.strip() for value, *_ in drawn}
    assert {"레벨", "287", "288", "84%", "19%", "54%"} <= words
    assert {f"{who}{i}" for who in ("별명", "캐릭") for i in (1, 2, 3)} <= words
    assert medals == [3, 2, 1]
    assert [fill for *_, fill in bars] == [BRONZE, SILVER, GOLD]
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["288"] > size["별명1"] > size["캐릭1"]


def test_the_leader_of_two_is_orange_and_the_gap_is_the_biggest(monkeypatch, bars):
    drawn = texts(monkeypatch)
    _render(287.84, 288.54)
    assert [fill for *_, fill in bars] == [NEUTRAL, ACCENT]
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["0.4레벨"] == max(size.values())
    assert {value for value, *_, fill in drawn if tinted(fill, ACCENT)} == {"0.4레벨"}


def test_a_tie_of_two_has_no_leader(monkeypatch, bars, medals):
    drawn = texts(monkeypatch)
    racers = [replace(racer, rank=1) for racer in _racers(288.5, 288.5)]
    render_level(racers, [("동률", False)])
    assert medals == [1, 1] and {fill for *_, fill in bars} == {NEUTRAL}
    assert not any(tinted(fill, ACCENT) for *_, fill in drawn)
    assert "동률" in [value for value, *_ in drawn]


def _percents(*levels: tuple[int, float]) -> list[str]:
    return percents([Racer("", "", level, ratio, 1) for level, ratio in levels])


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
    assert _percents(*levels) == written


def test_progress_read_from_a_float_keeps_its_percent():
    assert _percents((288, 288.19 - 288), (288, 288.54 - 288)) == ["19%", "54%"]
    close = [(288, 288.5409 - 288), (288, 288.5482 - 288)]
    assert _percents(*close) == ["54.09%", "54.82%"]


def test_only_the_chosen_gap_is_orange(monkeypatch):
    """세 사람이면 나와 바로 위 친구 사이만 주황이다."""
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54, accent=1)
    gaps = {x: tinted(fill, ACCENT) for v, x, *_, fill in drawn if v == "0.4레벨"}
    left, right = sorted(gaps)
    assert left < 390 < right and (gaps[left], gaps[right]) == (False, True)


def test_my_week_says_whose_it_is(monkeypatch):
    drawn = texts(monkeypatch)
    _render(287.84, 288.19, 288.54, week=("별명2", "0.4레벨"))
    assert "별명2 님은 7일 동안 0.4레벨 올랐어요" in [value for value, *_ in drawn]


@pytest.mark.parametrize("count", [2, 3])
def test_long_words_stay_inside(monkeypatch, count):
    boxes = text_boxes(monkeypatch)
    racers = [
        replace(racer, name=_LONG, owner=_LONG * 3, rank=119, image=image)
        for racer, image in zip(
            _racers(*[299.99] * count), [None, b"broken", None], strict=False
        )
    ]
    gaps = [("100.5레벨", True)] * (count - 1)
    week = _LONG * 3, "0.4레벨"
    card = render_level(racers, gaps, week=week, challengers=True, stale=True)
    assert all(PAD <= x1 / 2 and x2 / 2 <= 780 - PAD for _, (x1, _, x2, _), _ in boxes)
    [week] = [value for value, *_ in boxes if "7일" in value]
    assert week.startswith(_LONG) and week.endswith("… 님은 7일 동안 0.4레벨 올랐어요")
    assert {"챌린저스", "지금 값이 아니에요"} <= {value for value, *_ in boxes}
    assert len(card) <= 300_000


def test_a_nickname_that_cannot_be_drawn_is_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    me, other = _racers(288.1, 288.2)
    render_level([replace(me, owner="🍁"), other], [("0.1레벨", True)])
    assert [value for value, *_ in drawn].count("캐릭2") == 1


@pytest.mark.parametrize("values", [(288.1, 288.2), (288.0, 288.1, 288.2)])
def test_only_my_week_adds_height(values):
    plain = opened(_render(*values))
    marked = opened(_render(*values, challengers=True, stale=True))
    week = opened(_render(*values, week=("별명1", "0.4레벨")))
    assert plain.size == marked.size and plain.width == 1560
    assert week.height > plain.height
