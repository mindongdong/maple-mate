"""저장할 캐릭터 고르기 (#106, ADR-0035 결정 4). DB 에 넣는 것은 `tests/db/test_onboarding.py` 가 본다."""

from __future__ import annotations

from maple_mate.registration.auto_sync import pick_characters
from maple_mate.registration.service import AccountCharacter


def _character(name: str, level: int | None) -> AccountCharacter:
    return AccountCharacter(f"o-{name}", name, "스카니아", "히어로", level)


def _names(account, excluded=()) -> list[str]:
    return [c.nickname for c in pick_characters(account, set(excluded))]


def test_top_ten_by_level():
    account = [_character(f"캐릭{i:02}", 200 + i) for i in range(12)]
    assert _names(account) == [f"캐릭{i:02}" for i in range(11, 1, -1)]


def test_same_level_goes_by_name_and_unknown_level_goes_last():
    account = [_character("다", 250), _character("나", None), _character("가", 250)]
    assert _names(account) == ["가", "다", "나"]


def test_characters_i_took_out_are_skipped_and_not_counted():
    account = [_character(f"캐릭{i:02}", 200 + i) for i in range(12)]
    picked = _names(account, ["o-캐릭11", "o-캐릭05"])
    assert len(picked) == 10
    assert not {"캐릭11", "캐릭05"} & set(picked) and picked[-1] == "캐릭00"


def test_an_empty_account_picks_nothing():
    assert _names([]) == []
