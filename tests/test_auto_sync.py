"""저장할 캐릭터 고르기 (#106, ADR-0035 결정 4). DB 에 넣고 빼는 것은 `tests/db/test_auto_sync.py` 가 본다."""

from __future__ import annotations

from maple_mate.registration import realm
from maple_mate.registration.auto_sync import pick_characters
from maple_mate.registration.service import AccountCharacter


def _character(
    name: str, level: int | None, world: str = "스카니아"
) -> AccountCharacter:
    return AccountCharacter(f"o-{name}", name, world, "히어로", level)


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


def test_the_best_challengers_character_is_added_to_the_top_ten(monkeypatch):
    main = [_character(f"본{i:02}", 280 + i) for i in range(12)]
    account = [_character("챌1", 200, "챌린저스"), _character("챌2", 210, "챌린저스3")]
    top = [f"본{i:02}" for i in range(11, 1, -1)]
    assert _names(main + account) == [*top, "챌2"]
    assert _names(main + account, ["o-챌2"]) == [*top, "챌1"]
    assert _names(main) == top
    monkeypatch.setattr(realm, "CHALLENGERS_ENABLED", False)
    assert _names(main + account) == top


def test_challengers_already_in_the_top_ten_add_nothing():
    main = [_character(f"본{i:02}", 260 + i) for i in range(12)]
    account = [_character("챌1", 299, "챌린저스"), _character("챌2", 210, "챌린저스")]
    picked = _names(main + account)
    assert len(picked) == 10 and picked[0] == "챌1" and "챌2" not in picked
