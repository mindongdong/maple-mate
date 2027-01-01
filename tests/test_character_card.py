"""캐릭터 목록 (#121) — 어떤 이름이든 한 줄로 칸 안에 그린다."""

from __future__ import annotations

import pytest

from maple_mate.bot.character_card import CharacterTile, render_character_list

from .card_helpers import texts


@pytest.mark.parametrize("name", ["가\n나", "가\u3164나"])
def test_odd_name_is_one_line(monkeypatch, name):
    drawn = texts(monkeypatch)
    render_character_list([CharacterTile(name, 285)], 10)
    assert "가 나" in {value for value, *_ in drawn}


@pytest.mark.parametrize(
    ("count", "shown"), [(3, "3 / 10"), (10, "10 / 10"), (11, "11개")]
)
def test_count_never_goes_over_the_limit(monkeypatch, count, shown):
    """자동 저장은 지우는 것이 없어 10개를 넘을 수 있다 (#109)."""
    drawn = texts(monkeypatch)
    render_character_list([CharacterTile("캐릭", 285)] * count, 10)
    assert shown in {value for value, *_ in drawn}
