"""아이템 파싱 + 정적 부위표 단위테스트 (handoff §6: 0성 vs 스타포스 불가 구분)."""

from __future__ import annotations

from maple_mate.character.equipment_slots import SLOT_CHOICES, starforce_capable
from maple_mate.character.item import (
    find_slot_item,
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


# ── 슬롯 매칭 ────────────────────────────────────────────────


def test_find_slot_item_matches_by_slot_not_part():
    payload = {
        "item_equipment": [
            {
                "item_equipment_part": "반지",
                "item_equipment_slot": "반지1",
                "item_name": "반지A",
            },
            {
                "item_equipment_part": "반지",
                "item_equipment_slot": "반지2",
                "item_name": "반지B",
            },
        ]
    }
    assert find_slot_item(payload, "반지2")["item_name"] == "반지B"
    assert find_slot_item(payload, "반지4") is None
