"""한 명 카드 (#97, #296) — 참여 1명, 참여 전, 나만 값이 있을 때."""

from __future__ import annotations

import pytest

from maple_mate.bot import solo_card
from maple_mate.bot.canvas import ACCENT, BRONZE, GOLD, SILVER
from maple_mate.bot.solo_card import render_solo

from .card_helpers import PICTURE, colors, opened, text_boxes, texts

_ME = ("단풍이", "민지", "2억 8700만")
_REST = {"title": "전투력", "detail": "Lv.286 79%"}
_INVITE = "친구가 참여하면 여기에서 함께 비교해요"


def test_the_value_is_the_biggest_and_the_nickname_comes_next(monkeypatch):
    drawn = texts(monkeypatch)
    render_solo(*_ME, **_REST, caption=_INVITE, image=PICTURE)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["2억 8700만"] == max(size.values())
    assert size["민지"] > size["Lv.286 79% · 단풍이"] > size[_INVITE]
    assert "전투력" in size


@pytest.mark.parametrize("extra", [{}, {"caption": _INVITE}, {"exp": 0.5}])
def test_nobody_is_first_or_orange(monkeypatch, extra):
    drawn = texts(monkeypatch)
    render_solo(*_ME, **_REST, **extra)
    metals = (*ACCENT, *GOLD, *SILVER, *BRONZE)
    assert not any(colors(fill) & set(metals) for *_, fill in drawn)


@pytest.mark.parametrize("image", [PICTURE, None, b"broken"])
@pytest.mark.parametrize(
    "extra", [{}, {"caption": _INVITE}, {"challengers": True, "stale": True}]
)
def test_the_size_never_changes(image, extra):
    card = opened(render_solo(*_ME, **_REST, **extra, image=image))
    assert (card.width / 2, card.height / 2) == (780, 352)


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
    size = {word: size for word, _, _, size, _ in drawn}
    assert size["1234억 5678만"] == max(size.values())
    [detail] = [word for word in size if word.startswith("Lv.286 79% · WW")]
    assert "🍁" not in detail


def test_the_tries_are_written_under_the_value(monkeypatch):
    drawn = texts(monkeypatch)
    sub = "12번 중 5번 성공"
    render_solo("단풍이", "민지", "상위 34%", title="강화 운", sub=sub)
    at = {value: (y, size) for value, _, y, size, _ in drawn}
    assert at[f"{sub} · 단풍이"][0] > at["상위 34%"][0]
    assert at[f"{sub} · 단풍이"][1] < at["상위 34%"][1]


@pytest.mark.parametrize("exp", [0, 0.75, 1])
def test_the_level_has_an_exp_bar(monkeypatch, exp):
    drawn, bars = texts(monkeypatch), []
    monkeypatch.setattr(solo_card, "exp_bar", lambda *args, **kwargs: bars.append(args))
    render_solo("단풍이", "민지", "Lv.286", title="레벨", exp=exp)
    assert [bar[4] for bar in bars] == [exp]
    y = {value: y for value, _, y, *_ in drawn}
    assert y["Lv.286"] == y["99%" if exp == 1 else f"{exp:.0%}"]
