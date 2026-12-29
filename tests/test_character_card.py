"""캐릭터 목록과 등록 완료 (#121) — 어떤 이름이든 한 줄로 칸 안에 그린다."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import NAME
from maple_mate.bot.character_card import (
    CharacterTile,
    render_character_list,
    render_registered,
)

from .card_helpers import opened, painted, texts

_CARDS = {
    "캐릭터 목록": lambda name: render_character_list([CharacterTile(name, 285)], 10),
    "등록 완료": lambda name: render_registered(name, 285, "스카니아", None),
}


@pytest.mark.parametrize("card", _CARDS)
@pytest.mark.parametrize("name", ["가\n나", "가\u3164나"])
def test_odd_name_is_one_line(monkeypatch, card, name):
    drawn = texts(monkeypatch)
    _CARDS[card](name)
    assert "가 나" in {value for value, *_ in drawn}


def test_registered_name_stays_inside(monkeypatch):
    drawn = texts(monkeypatch)
    card = opened(render_registered("W" * 20, 285, "스카니아", None))
    [name] = [value for value, *_ in drawn if value.startswith("W")]
    assert name.endswith("…")
    assert painted(card, NAME, (757, 0, 780, 320)) is None


@pytest.mark.parametrize(
    ("count", "shown"), [(3, "3 / 10"), (10, "10 / 10"), (11, "11개")]
)
def test_count_never_goes_over_the_limit(monkeypatch, count, shown):
    """자동 저장은 지우는 것이 없어 10개를 넘을 수 있다 (#109)."""
    drawn = texts(monkeypatch)
    render_character_list([CharacterTile("캐릭", 285)] * count, 10)
    assert shown in {value for value, *_ in drawn}
