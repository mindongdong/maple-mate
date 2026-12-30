"""아이템 파싱 + 정적 부위표 단위테스트 (handoff §6: 0성 vs 스타포스 불가 구분)."""

from __future__ import annotations

import pytest

from maple_mate.character.equipment_slots import SLOT_CHOICES, starforce_capable
from maple_mate.character.item import (
    choose_worn,
    parse_item,
)

# ── 정적 부위표 ──────────────────────────────────────────────────────


def test_slot_choices_within_discord_cap():
    assert len(SLOT_CHOICES) <= 25
    assert "반지1" in SLOT_CHOICES and "펜던트2" in SLOT_CHOICES


def test_starforce_capable_allowlist():
    assert starforce_capable("모자") is True
    assert starforce_capable("반지1") is True
    assert starforce_capable("기계 심장") is True
    # 불가 부위
    assert starforce_capable("엠블렘") is False
    assert starforce_capable("훈장") is False
    assert starforce_capable("포켓 아이템") is False


def test_starforce_capable_special_ring_excluded():
    # 반지 슬롯이라도 특수 반지(special_ring_level>0)는 스타포스 불가.
    assert starforce_capable("반지2", special_ring_level=5) is False
    assert starforce_capable("반지2", special_ring_level=0) is True


# ── 0성 vs 불가 구분 (핵심) ──────────────────────────────────────────


def test_zero_star_shown_on_capable_slot():
    raw = {"item_name": "0성 반지", "starforce": "0", "special_ring_level": 0}
    view = parse_item(raw, "반지1")
    assert view.starforce == "0"  # 진짜 0성 → 표시


def test_starforce_hidden_on_incapable_slot():
    raw = {"item_name": "칠흑의 보스 엠블렘", "starforce": "0"}
    view = parse_item(raw, "엠블렘")
    assert view.starforce is None  # 불가 부위 → starforce='0' 이어도 숨김


def test_starforce_hidden_on_special_ring():
    raw = {"item_name": "리스트레인트 링", "starforce": "0", "special_ring_level": 4}
    view = parse_item(raw, "반지3")
    assert view.starforce is None


def test_starforce_shown_on_secondary_weapon_with_ring_level():
    # 보조무기 극한의 포스실드에도 special_ring_level 이 온다. 반지가 아니라 별을 숨기지 않는다.
    raw = {"item_name": "극한의 포스실드", "starforce": "12", "special_ring_level": 11}
    assert parse_item(raw, "보조무기").starforce == "12"


def test_starforce_value_shown_when_enhanced():
    raw = {"item_name": "앱솔랩스 모자", "starforce": "22"}
    assert parse_item(raw, "모자").starforce == "22"


# ── 잠재/에디셔널/아이콘 ──────────────────────────────────


def test_potential_shown_when_grade_present_hidden_when_null():
    raw = {
        "item_name": "x",
        "starforce": "0",
        "potential_option_grade": "레전드리",
        "potential_option_1": "INT +12%",
        "potential_option_2": "INT +9%",
        "potential_option_3": None,
        "additional_potential_option_grade": None,  # 잠재 불가/미설정 → 숨김
    }
    view = parse_item(raw, "모자")
    assert view.potential is not None
    assert view.potential.grade == "레전드리"
    assert view.potential.options == ("INT +12%", "INT +9%")
    assert view.additional_potential is None


def test_parse_item_includes_icon_url():
    raw = {
        "item_name": "하이네스 워리어헬름",
        "item_icon": "https://open.api.nexon.com/static/maplestory/item/icon/ABC",
        "starforce": "19",
    }
    view = parse_item(raw, "모자")
    assert view.icon_url.endswith("/ABC")


# ── 보여 줄 세팅 ────────────────────────────────────────────────────


def _raw(name: str, slot: str, part: str | None = None, **more) -> dict:
    return {
        "item_name": name,
        "item_equipment_slot": slot,
        "item_equipment_part": part or slot.rstrip("1234"),
    } | more


def _gear(preset_no, now, *presets, job="히어로") -> dict:
    gear = {f"item_equipment_preset_{n}": items for n, items in enumerate(presets, 1)}
    return {
        "character_class": job,
        "preset_no": preset_no,
        "item_equipment": now,
    } | gear


def _names(worn) -> dict[str, str]:
    return {slot: view.item_name for slot, view in worn.slots.items()}


def _rest(worn) -> list[str]:
    return sorted(view.item_name for view in worn.rest)


_HAT = _raw("모자", "모자")
_FARM = [_HAT, _raw("드롭 반지", "반지1"), _raw("드롭 펜던트", "펜던트")]
_BOSS = [_HAT, _raw("보스 반지", "반지2")]


def test_the_calculated_preset_is_shown_and_its_empty_slots_stay_empty():
    worn = choose_worn(_gear(1, _FARM, _FARM, _BOSS), 2)
    assert _names(worn) == {"모자": "모자", "반지2": "보스 반지"}
    assert _rest(worn) == ["드롭 반지", "드롭 펜던트"]
    assert worn.best is True


def test_the_active_preset_is_what_is_worn_now():
    worn = choose_worn(_gear(1, _FARM, _BOSS, _BOSS), 1)
    assert _names(worn)["반지1"] == "드롭 반지" and worn.best is True


@pytest.mark.parametrize(
    ("preset_no", "preset"),
    [(1, None), (None, 2), (1, 3)],
    ids=["계산하지 못함", "프리셋 번호 없음", "그 프리셋을 비움"],
)
def test_otherwise_what_is_worn_now_is_shown(preset_no, preset):
    worn = choose_worn(_gear(preset_no, _FARM, _FARM, _BOSS, []), preset)
    assert _names(worn).keys() == {"모자", "반지1", "펜던트"}
    assert _rest(worn) == ["보스 반지"] and worn.best is False


@pytest.mark.parametrize("empty", [None, []])
def test_no_equipment_at_all_is_no_value(empty):
    gear = _gear(None, empty, empty, empty, empty, job=None)
    assert choose_worn(gear, 2) is None
    assert choose_worn({}, None) is None


def test_a_ring_moved_to_another_slot_is_one_ring():
    ring = _raw("보스 반지", "반지1", starforce="22")
    moved = ring | {"item_equipment_slot": "반지3"}
    weaker = ring | {"starforce": "17"}
    worn = choose_worn(_gear(1, [ring], [ring], [moved], [weaker, moved]))
    assert _names(worn) == {"반지1": "보스 반지"}
    assert [view.starforce for view in worn.rest] == ["17"]


def test_the_spare_ring_slot_is_not_worn():
    spare = _raw("리스트레인트 링", "예비 특수 반지", "반지")
    worn = choose_worn(_gear(1, [_HAT, spare], [_HAT, spare]))
    assert _names(worn) == {"모자": "모자"} and worn.rest == ()


def _zero_weapon(name: str, slot: str, part: str, base: int) -> dict:
    return _raw(
        name,
        slot,
        part,
        item_base_option={"attack_power": str(base), "base_equipment_level": 250},
        item_add_option={"attack_power": "270"},
    )


_LONG = _zero_weapon("태도", "무기", "태도", 370)
_GREAT = _zero_weapon("대검", "보조무기", "대검", 375)
_GLASS = _raw("아스트라 아워글라스", "보조무기", "모래시계")


@pytest.mark.parametrize(
    ("items", "shown", "rest"),
    [
        ([_LONG, _GREAT], "대검", []),
        ([_LONG, _GREAT, _GLASS], "아스트라 아워글라스", ["대검"]),
        ([_GLASS, _GREAT, _LONG], "아스트라 아워글라스", ["대검"]),
    ],
)
@pytest.mark.parametrize("preset", [1, 2, None])
def test_zero_shows_the_hourglass_and_reads_the_flame_with_the_great_sword(
    items, shown, rest, preset
):
    worn = choose_worn(_gear(1, items, items, items, job="제로"), preset)
    assert _names(worn) == {"무기": "태도", "보조무기": shown}
    assert _rest(worn) == rest
    # 태도의 추옵은 대검의 기본 공격력으로 계산한다
    assert worn.slots["무기"].summary.flame == "1추"


def test_a_zero_weapon_of_another_preset_uses_its_own_great_sword():
    other = [
        _LONG | {"item_name": "다른 태도"},
        _GREAT | {"item_name": "다른 대검", "item_base_option": {}},
    ]
    worn = choose_worn(_gear(1, [_LONG, _GREAT], [_LONG, _GREAT], other, job="제로"))
    flames = {view.item_name: view.summary.flame for view in worn.rest}
    assert flames["다른 태도"] != "1추" and worn.slots["무기"].summary.flame == "1추"
