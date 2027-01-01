"""최고 프리셋 전투력 계산 단위테스트 (ADR-0032). 넥슨 응답 모양의 최소 재료로 검증."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import date
from types import SimpleNamespace

import httpx
import pytest

from maple_mate.character import combat_power as cp
from maple_mate.character import commands as char_commands
from maple_mate.character import service
from maple_mate.character.combat_power import (
    Estimate,
    EstimateError,
    PowerMaterials,
    count_sets,
    estimate_best_power,
)
from maple_mate.character.service import BestPower, PowerInfo, fetch_best_power
from maple_mate.nexon import client as client_module
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.service import Target, TargetOutcome

from .time_limit import within


def _item(name: str, slot: str = "모자", *, options=(), star: int = 0, **stats) -> dict:
    option = dict.fromkeys(
        ("str", "dex", "int", "luk", "max_hp", "attack_power", "magic_power")
        + ("boss_damage", "damage", "all_stat"),
        "0",
    ) | {k: str(v) for k, v in stats.items()}
    item = {
        "item_name": name,
        "item_equipment_slot": slot,
        "item_total_option": option,
        "starforce": str(star),
    }
    for n, text in enumerate(options, start=1):
        item[f"potential_option_{n}"] = text
    return item


_HUNT = [_item("사냥 모자", attack_power=1000, options=("아이템 드롭률 +20%",))]
_BOSS = [_item("보스 모자", attack_power=1000, options=("공격력 +50%",))]
_GUILD = {
    "guild_noblesse_skill": [
        {
            "skill_name": "보스 킬링 머신",
            "skill_effect": "보스 몬스터 공격 시 데미지 100% 증가",
        }
    ]
}


def _materials(**changes) -> PowerMaterials:
    """STR 직업, 1번=사냥·2번=보스 장비. 현재 1번 착용."""
    applied = {"STR": 1000, "DEX": 0, "INT": 0, "LUK": 0}
    base = PowerMaterials(
        job="히어로",
        level=280,
        stat={
            "final_stat": [
                *(
                    {"stat_name": f"AP 배분 {k}", "stat_value": str(v)}
                    for k, v in applied.items()
                ),
                {"stat_name": "전투력", "stat_value": "0"},
            ]
        },
        equipment={
            "preset_no": 1,
            "item_equipment": _HUNT,
            "item_equipment_preset_1": _HUNT,
            "item_equipment_preset_2": _BOSS,
            "item_equipment_preset_3": [],
            "title": None,
        },
        set_effect={"set_effect": []},
        hyper_stat={"use_preset_no": "1"},
        ability={"preset_no": 1, "ability_info": []},
        hexa_stat={},
        symbol={"symbol": []},
        pet={},
        skill={"character_skill": []},
        raider={
            "use_preset_no": 1,
            "union_raider_stat": [],
            "union_state_stat": [],
            "union_state_stat_preset": [],
        },
        artifact={"union_artifact_effect": []},
        champion={},
        guild={},
    )
    return replace(base, **changes)


def _with_power(m: PowerMaterials, power: int) -> PowerMaterials:
    stats = [e for e in m.stat["final_stat"] if e["stat_name"] != "전투력"]
    return replace(
        m,
        stat={
            "final_stat": [*stats, {"stat_name": "전투력", "stat_value": str(power)}]
        },
    )


# 사냥 세팅 계산값 = 4×1000/100 × 1000 × 1 × 1.35 = 54,000 (비율 1.14 → 실제 61,560)
_HUNT_POWER = 61560


def _best(m: PowerMaterials) -> int:
    return estimate_best_power(m).power


def test_best_preset_scales_actual_power_by_ratio():
    m = _with_power(_materials(), _HUNT_POWER)
    assert _best(m) == pytest.approx(_HUNT_POWER * 1.5, abs=2)


def test_best_preset_combines_all_dimensions():
    m = _with_power(
        _materials(
            hyper_stat={
                "use_preset_no": "1",
                "hyper_stat_preset_3": [{"stat_increase": "데미지 100% 증가"}],
            },
            ability={
                "preset_no": 1,
                "ability_info": [],
                "ability_preset_2": {
                    "ability_info": [
                        {"ability_value": "AP를 직접 투자한 STR의 10% 만큼 DEX 증가"},
                        {"ability_value": "일반 몬스터 공격 시 데미지 9% 증가"},
                    ]
                },
            },
            raider={
                "use_preset_no": 1,
                "union_raider_stat": [],
                "union_state_stat": [],
                "union_state_stat_preset": [
                    {"preset_no": 4, "union_state_stat": ["크리티컬 데미지 135% 증가"]}
                ],
            },
        ),
        _HUNT_POWER,
    )
    # 장비 1.5배 × 하이퍼 2배 × 어빌리티 부스탯 100/4000 × 유니온 크뎀 2배
    expected = _HUNT_POWER * 1.5 * 2 * 1.025 * 2
    assert _best(m) == pytest.approx(expected, rel=1e-4)


_SAME_BOSS = [_item("다른 보스 모자", attack_power=1500)]  # _BOSS 와 점수가 같다


@pytest.mark.parametrize(
    ("active", "presets", "chosen"),
    [
        (1, (_HUNT, _BOSS, None), 2),
        (1, (_HUNT, _HUNT, _BOSS), 3),
        (3, (_BOSS, _HUNT, _SAME_BOSS), 3),  # 동점이면 지금 켜 둔 것
        (2, (_HUNT, _HUNT, None), 2),
        (1, (_HUNT, _BOSS, _SAME_BOSS), 2),  # 켜 둔 것이 동점에 없으면 작은 번호
    ],
)
def test_the_preset_of_the_best_power(active, presets, chosen):
    gear = {f"item_equipment_preset_{n}": items for n, items in enumerate(presets, 1)}
    gear |= {"preset_no": active, "item_equipment": presets[active - 1]}
    power = _HUNT_POWER * (1 if presets[active - 1] is _HUNT else 1.5)
    m = _with_power(_materials(equipment=gear), round(power))
    assert estimate_best_power(m).preset == chosen


def test_never_lower_than_actual_power():
    m = _with_power(
        _materials(
            equipment={
                "preset_no": 2,
                "item_equipment": _BOSS,
                "item_equipment_preset_1": _HUNT,
                "item_equipment_preset_2": _BOSS,
            }
        ),
        92000,
    )
    assert estimate_best_power(m) == Estimate(92000, 2)


def test_missing_guild_effect_is_detected_and_restored():
    # 길드 보뎀 100% 가 빠진 채 기록된 날 → 길드 포함 기준(2배)으로 되돌려 계산한다.
    off = _with_power(_materials(guild=_GUILD), _HUNT_POWER)
    on = _with_power(_materials(guild=_GUILD), _HUNT_POWER * 2)
    assert _best(off) == pytest.approx(_HUNT_POWER * 3, abs=3)
    assert _best(on) == pytest.approx(_HUNT_POWER * 3, abs=3)


def test_low_but_normal_ratio_is_not_mistaken_for_missing_guild_effect():
    # 프리셋이 하나뿐이면 현재값 그대로여야 한다(비율 1.0 = 정상 기록 범위의 아래쪽).
    only = {"preset_no": 1, "item_equipment": _HUNT, "item_equipment_preset_1": _HUNT}
    guild = {"guild_skill": [{"skill_name": "", "skill_effect": "데미지 30% 증가"}]}
    power = round(54000 * 1.3) + 1
    m = _with_power(_materials(equipment=only, guild=guild), power)
    assert _best(m) == power


def test_liberation_final_damage_follows_each_preset_weapon():
    def weapon(name):
        return _item(name, "무기", attack_power=1000)

    old, genesis = [weapon("낡은 무기")], [weapon("제네시스 스피어")]
    for worn, other, power, expected in (
        (old, genesis, 61560, 61560 * 1.1),
        (genesis, old, 61560 * 1.1, 61560 * 1.1),
    ):
        m = _materials(
            equipment={
                "preset_no": 1,
                "item_equipment": worn,
                "item_equipment_preset_1": worn,
                "item_equipment_preset_2": other,
            },
            set_effect={
                "set_effect": [
                    {
                        "set_name": "에테르넬 세트(전사)",
                        "total_set_count": 1,
                        "set_effect_info": [],
                    }
                ]
                if worn is genesis
                else []
            },
        )
        best = _best(_with_power(m, round(power)))
        assert best == pytest.approx(expected, abs=2)


def test_zero_attack_becomes_estimate_error():
    bare = {"preset_no": 1, "item_equipment": [_item("맨손 모자")]}
    with pytest.raises(EstimateError, match="ZeroDivisionError"):
        _best(_with_power(_materials(equipment=bare), 1000))


@pytest.mark.parametrize(
    ("option", "known"),
    [("보스 몬스터 데미지 +30%", False), ("올스탯 +15, 공격력 +10", True)],
)
def test_unknown_equipment_set_is_rejected_but_pet_set_is_not(option, known):
    entry = {
        "set_name": "처음 보는 세트",
        "total_set_count": 3,
        "set_effect_info": [{"set_count": 3, "set_option": option}],
    }
    m = _with_power(_materials(set_effect={"set_effect": [entry]}), _HUNT_POWER)
    if known:
        assert _best(m) > _HUNT_POWER
    else:
        with pytest.raises(EstimateError, match="처음 보는 세트"):
            _best(m)


def test_self_check_rejects_ratio_out_of_range():
    with pytest.raises(EstimateError, match="비율 이탈"):
        _best(_with_power(_materials(), _HUNT_POWER * 3))


def test_self_check_rejects_set_count_mismatch():
    # 현재 착용 세트를 규칙이 다르게 세면(신규 장비 등) 계산하지 않는다.
    m = _materials(
        set_effect={
            "set_effect": [
                {
                    "set_name": "칠흑의 보스 세트",
                    "total_set_count": 2,
                    "set_effect_info": [],
                }
            ]
        }
    )
    with pytest.raises(EstimateError, match="세트 개수 불일치"):
        _best(_with_power(m, _HUNT_POWER))


def test_unexpected_response_becomes_estimate_error():
    with pytest.raises(EstimateError, match="해석 실패"):
        _best(_materials(stat={}))


# ── 옵션 문구 해석 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("text", "check"),
    [
        ("STR +12%", lambda t: t.pct["STR"] == 12),
        ("캐릭터 기준 9레벨 당 DEX +2 (최대 300레벨)", lambda t: t.flat["DEX"] == 62),
        ("STR, DEX, LUK 40 증가", lambda t: t.flat["LUK"] == 40 and not t.flat["INT"]),
        (
            "올스탯 20, 최대 HP/MP 1000 증가",
            lambda t: (t.flat["INT"], t.flat["HP"]) == (20, 1000),
        ),
        ("공격력과 마력 18 증가", lambda t: t.attack == {"공격력": 18, "마력": 18}),
        ("공격력 +9%", lambda t: t.attack_pct == {"공격력": 9}),
        ("보스 몬스터 공격 시 데미지 40% 증가", lambda t: t.damage == 40),
        ("크리티컬 데미지 3.00% 증가", lambda t: t.critical == 3),
        ("민첩성 90 증가", lambda t: t.flat["DEX"] == 90),
        (
            "힘 40, 민첩 40, 지력 40, 운 40, 체력 2000 증가",
            lambda t: t.flat["LUK"] == 40,
        ),
    ],
)
def test_option_text_is_summed(text, check):
    total = cp._Total()
    total.add_text(text, 280)
    assert check(total)


@pytest.mark.parametrize(
    "text",
    [
        "일반 몬스터 공격 시 데미지 12% 증가",
        "공격 시 20%의 확률로 데미지 20% 증가",
        "상태 이상에 걸린 대상 공격 시 데미지 8% 증가",
        "방어율 무시 10% 증가",
        "크리티컬 확률 5% 증가",
        "스킬 재사용 대기시간 6% 감소",
    ],
)
def test_option_text_outside_combat_power_is_ignored(text):
    total = cp._Total()
    total.add_text(text, 280)
    assert total == cp._Total()


# ── 세트 개수·무기 환산 ──────────────────────────────────────────────────────


def _arcane(count: int) -> list[dict]:
    slots = ("모자", "신발", "장갑", "망토", "어깨장식")[:count]
    return [_item(f"아케인셰이드 나이트{slot}", slot) for slot in slots]


def test_liberated_weapon_counts_as_lucky_item():
    weapon = _item("제네시스 스피어", "무기")
    assert count_sets([*_arcane(4), weapon]) == {
        "아케인셰이드 세트": 5,
        "에테르넬 세트": 1,
    }
    assert (
        count_sets([*_arcane(2), weapon])["아케인셰이드 세트"] == 2
    )  # 3개 미만은 미적용


def test_lucky_hat_applies_once_with_liberated_weapon():
    hat = _item("카오스 벨룸의 헬름")
    weapon = _item("제네시스 스피어", "무기")
    assert count_sets([*_arcane(5)[1:], hat])["아케인셰이드 세트"] == 5
    assert count_sets([*_arcane(5)[1:], hat, weapon])["아케인셰이드 세트"] == 5


def test_secondary_weapon_and_spare_ring_are_not_set_members():
    items = [
        _item("앱솔랩스 블레이드", "보조무기"),
        _item("고통의 근원", "예비 특수 반지"),
    ]
    assert count_sets(items) == {}


@pytest.mark.parametrize(
    ("name", "base", "add", "total", "expected"),
    [  # 제네시스 22성 1추 → 활 832, 2추 → 789 (게임 내 환산값)
        ("제네시스 가즈", 172, 106, 545, 832),
        ("제네시스 스피어", 340, 163, 828, 788),
        ("이름 모를 무기", 100, 0, 200, 200),
    ],
)
def test_weapon_attack_is_converted_to_bow(name, base, add, total, expected):
    weapon = _item(name, "무기", star=22, attack_power=total) | {
        "item_base_option": {"attack_power": str(base)},
        "item_add_option": {"attack_power": str(add)},
        "item_etc_option": {"attack_power": "72"},
    }
    adjusted = total + cp._weapon_adjustment(weapon, "공격력")
    assert adjusted == pytest.approx(expected, abs=1)


def _zero_items(*subs: tuple[str, str], attack: int = 1000) -> list[dict]:
    """태도(무기 칸)와, 보조무기 칸에 함께 오는 (이름, 부위)."""
    items = [("라즐리", "무기", "태도"), *((n, "보조무기", part) for n, part in subs)]
    return [
        _item(name, slot, attack_power=attack) | {"item_equipment_part": part}
        for name, slot, part in items
    ]


_LAPIS = ("라피스", "대검")
_HOURGLASS = ("아스트라 아워글라스", "모래시계")


@pytest.mark.parametrize("subs", [[_LAPIS], [_LAPIS, _HOURGLASS], [_HOURGLASS, _LAPIS]])
def test_zero_counts_only_the_long_sword(subs):
    items = _zero_items(*subs)
    m = _materials(
        job="제로",
        equipment={
            "preset_no": 1,
            "item_equipment": items,
            "item_equipment_preset_2": items,
        },
    )
    for preset in (1, 2):
        assert [i["item_name"] for i in cp._preset_items(m, preset)] == ["라즐리"]


def test_other_jobs_keep_their_secondary_weapon():
    items = [_item("앱솔랩스 블레이드", "보조무기")]
    m = _materials(equipment={"preset_no": 1, "item_equipment": items})
    assert cp._preset_items(m, 1) == items


@pytest.mark.parametrize("glass_in", [(1,), (2,), (1, 2)])
@pytest.mark.parametrize(
    ("other_hat", "expected"),
    [
        (400, Estimate(96000, 2)),  # 공격력 1000 → 1200
        (200, Estimate(80000, 1)),  # 같은 세팅은 지금 켜 둔 것
        (0, Estimate(80000, 1)),
    ],
)
def test_hourglass_never_changes_the_estimate(other_hat, expected, glass_in):
    def zero(hat: int, *glasses: int) -> PowerMaterials:
        """태도 800. 1번 세팅의 모자는 200, 2번 세팅의 모자는 hat."""
        worn = {}
        for preset, attack in ((1, 200), (2, hat)):
            subs = [_LAPIS, _HOURGLASS] if preset in glasses else [_LAPIS]
            items = _zero_items(*subs, attack=800)
            worn[preset] = [*items, _item("모자", attack_power=attack)]
        equipment = {
            "preset_no": 1,
            "item_equipment": worn[1],
            "item_equipment_preset_2": worn[2],
        }
        return _with_power(_materials(job="제로", equipment=equipment), 80000)

    assert estimate_best_power(zero(other_hat)) == expected
    assert estimate_best_power(zero(other_hat, *glass_in)) == expected


# ── 익셉셔널 강화 ────────────────────────────────────────────────────────────


def _exceptional(**stats) -> dict:
    """넥슨은 `item_total_option` 과 따로, 문자열로 준다."""
    return {"item_exceptional_option": {k: str(v) for k, v in stats.items()}}


def _two_presets(worn: dict, other: dict) -> PowerMaterials:
    equipment = {
        "preset_no": 1,
        "item_equipment": [worn],
        "item_equipment_preset_2": [other],
    }
    return _with_power(_materials(equipment=equipment), _HUNT_POWER)


@pytest.mark.parametrize(
    ("option", "gain"),
    [
        ({"attack_power": 100, "magic_power": 100}, 1.1),  # 1000 → 1100
        ({"str": 400}, 1.4),  # 주스탯 4000 → 5600
        ({"str": 400, "dex": 400, "int": 400, "luk": 400}, 1.5),  # 부스탯 DEX +400
        ({"max_hp": 5000, "max_mp": 5000, "exceptional_upgrade": 1}, 1),
    ],
)
def test_exceptional_in_one_preset_changes_that_preset(option, gain):
    plain = _item("모자", attack_power=1000)
    m = _two_presets(plain, plain | _exceptional(**option))
    assert _best(m) == pytest.approx(_HUNT_POWER * gain, abs=2)


def test_exceptional_only_in_worn_preset_lowers_the_other():
    # 공격력: 지금 1000+500, 다른 세팅 1200. 익셉셔널을 빼고 보면 다른 세팅이 1.2배로 나온다.
    worn = _item("모자", attack_power=1000) | _exceptional(attack_power=500)
    m = _two_presets(worn, _item("다른 모자", attack_power=1200))
    power = round(_HUNT_POWER * 1.5)
    assert _best(_with_power(m, power)) == power


def test_exceptional_hp_counts_for_demon_avenger():
    total = cp._exceptional_total(_exceptional(max_hp=750))
    assert total.flat["HP"] == 750


@pytest.mark.parametrize(
    "missing",
    [
        {},
        {"item_exceptional_option": None},
        {"item_exceptional_option": {}},
        {"item_exceptional_option": {"str": None, "attack_power": None}},
    ],
)
def test_missing_exceptional_option_counts_as_zero(missing):
    plain = _item("모자", attack_power=1000)
    assert _best(_two_presets(plain | missing, plain | missing)) == (_HUNT_POWER)


# ── 조회 + 대체 ──────────────────────────────────────────────────────────────


class _Nexon:
    """fetch_best_power 가 부르는 메서드만 흉내. 날짜 지정 stat = 과거 전투력."""

    def __init__(self, m: PowerMaterials, *, past="90000", **basic):
        self._m, self._past = m, past
        self._basic = {
            "character_class": m.job,
            "character_level": m.level,
            "world_name": "스카니아",
            "character_guild_name": None,
            "access_flag": "true",
        } | basic
        self.dated = 0
        self.forgotten = []

    def forget(self, ocid):
        self.forgotten.append(ocid)

    async def character_basic(self, ocid):
        return self._basic

    async def character_stat(self, ocid, date=None):
        if date is None:
            assert not self.forgotten  # 받아 둔 스탯을 쓰기 전에 캐시를 비우면 안 된다
            return self._m.stat
        self.dated += 1
        return {"final_stat": [{"stat_name": "전투력", "stat_value": self._past}]}

    def __getattr__(self, name):
        attribute = {
            "character_item_equipment": "equipment",
            "character_set_effect": "set_effect",
            "character_hyper_stat": "hyper_stat",
            "character_ability": "ability",
            "character_hexamatrix_stat": "hexa_stat",
            "character_symbol_equipment": "symbol",
            "character_pet_equipment": "pet",
            "character_beginner_skill": "skill",
            "union_raider": "raider",
            "union_artifact": "artifact",
            "union_champion": "champion",
        }[name]

        async def call(ocid):
            return getattr(self._m, attribute)

        return call


_TODAY = date(2026, 12, 28)


async def test_fetch_best_power_estimates_without_weekly_calls():
    nexon = _Nexon(_with_power(_materials(), _HUNT_POWER))
    best = await fetch_best_power(nexon, "o", _TODAY)
    assert best.estimated and best.issue is None
    assert best.value == pytest.approx(_HUNT_POWER * 1.5, abs=2)
    assert nexon.dated == 0
    assert (best.preset, best.complete) == (2, True)


async def test_fetch_best_power_falls_back_to_weekly_max_with_issue():
    nexon = _Nexon(_with_power(_materials(), 1000))  # 비율 이탈
    best = await fetch_best_power(nexon, "o", _TODAY)
    assert (best.value, best.estimated) == (90000, False)
    assert "비율 이탈" in best.issue
    assert (best.preset, best.complete) == (None, True)  # 재료는 모두 받았다


@pytest.mark.parametrize(
    ("basic", "complete"),
    [({"world_name": "챌린저스2"}, False), ({"access_flag": "false"}, True)],
)
async def test_expected_fallbacks_are_not_reported(basic, complete):
    best = await fetch_best_power(
        _Nexon(_with_power(_materials(), 1000), **basic), "o", _TODAY
    )
    assert best == BestPower(90000, estimated=False, issue=None, complete=complete)


async def test_material_fetch_failure_falls_back():
    nexon = _Nexon(_with_power(_materials(), _HUNT_POWER))

    async def broken(ocid):
        raise NexonAPIError("OPENAPI00001", "x", error_class=ErrorClass.NEXON_API)

    nexon.union_raider = broken
    best = await fetch_best_power(nexon, "o", _TODAY)
    assert best.value == 90000 and not best.estimated and best.issue
    assert (best.preset, best.complete) == (None, False)
    assert nexon.forgotten == ["o"]  # 일부만 받은 재료는 다음 조회에 섞지 않는다


async def test_stalled_material_falls_back_within_time_limit(monkeypatch):
    monkeypatch.setattr(service, "POWER_MATERIALS_TIMEOUT", 0.01)
    nexon = _Nexon(_with_power(_materials(), _HUNT_POWER))

    async def stalled(ocid):
        await asyncio.sleep(5)

    nexon.union_raider = stalled
    best = await fetch_best_power(nexon, "o", _TODAY)
    assert best.value == 90000 and not best.estimated and not best.complete
    assert "시간 초과" in best.issue


# ── 표시·운영 기록 ───────────────────────────────────────────────────────────


async def test_fetch_spec_outcomes_records_issue_for_ops(monkeypatch):
    info = PowerInfo(date=None, image_url=None)

    async def fake_info(nexon, ocid):
        return info

    async def fake_best(nexon, ocid, today, *, cache=None):
        return BestPower(
            5, estimated=False, issue="오류" * 1000 if ocid == "bad" else None
        )

    recorded = []

    async def fake_record(session_factory, **fields):
        recorded.append(fields)

    monkeypatch.setattr(service, "fetch_power_info", fake_info)
    monkeypatch.setattr(service, "fetch_best_power", fake_best)
    monkeypatch.setattr(char_commands.error_log, "record", fake_record)
    targets = [
        Target(guild_id=1, discord_user_id=n, nickname=o, ocid=o)
        for n, o in enumerate(("good", "bad"))
    ]
    deps = SimpleNamespace(
        nexon=object(), cipher=None, session_factory=object(), combat_power_cache={}
    )
    outcomes = await char_commands.fetch_spec_outcomes(
        deps, targets, command="내 캐릭터 전투력"
    )
    assert [o.data.best_power.value for o in outcomes] == [5, 5]
    [row] = recorded
    assert (row["error_type"], row["target_ocid"]) == ("power_estimate", "bad")
    assert len(row["detail"]) == 500  # 운영 요약 임베드 필드 상한(1,024자) 보호


@pytest.mark.parametrize("moves", [True, False])
async def test_comparison_sorts_by_best_power_and_puts_unknown_last(monkeypatch, moves):
    captured = {}

    def fake_render(climbers, *, frame_ms, motion):
        captured["climbers"], captured["motion"] = climbers, motion
        return b"GIF"

    async def fake_walk(nexon, image_url, emotion):
        return [f"{image_url}:{emotion}".encode()]

    monkeypatch.setattr(char_commands.spec_card, "render_spec_card", fake_render)
    monkeypatch.setattr(char_commands.motion, "walk_frames", fake_walk)

    def outcome(name, best):
        info = PowerInfo(date=None, image_url=name, best_power=best)
        target = Target(guild_id=1, discord_user_id=None, nickname=name, ocid=name)
        return TargetOutcome(target=target, data=info)

    outcomes = [
        outcome("미상", BestPower(None, estimated=False)),
        outcome("낮음", BestPower(100000000, estimated=False)),
        outcome("높음", BestPower(200000000, estimated=True)),
    ]
    embed, file = await char_commands.build_spec_comparison(
        SimpleNamespace(nexon=object(), config=SimpleNamespace(card_motion=moves)),
        outcomes,
        outcomes,
        footer="최신 기준",
        caption=lambda t: f"@{t.nickname}",
    )
    assert captured["motion"] is moves
    climbers = captured["climbers"]
    assert [(c.name, c.world, c.power_text, c.gap) for c in climbers] == [
        ("높음", "@높음", "2억", ""),
        # 7일 최고값이어도 표시를 붙이지 않는다(ADR-0033)
        ("낮음", "@낮음", "1억", "−1억"),
        ("미상", "@미상", "—", ""),
    ]
    assert climbers[0].frames == ["높음:E09".encode()]  # 1위는 환호
    assert file.filename == "spec.webp" and embed.image.url is None
    assert embed.description is None and embed.footer.text == "최신 기준"


async def test_comparison_starts_a_new_snapshot_instead_of_mixing_old_basic(
    monkeypatch,
):
    """캐릭터 목록이 받아 둔 옛 basic 과 새 재료를 섞지 않는다(ADR-0032).

    섞이면 새 묶음에 basic 이 빠져, 다음 조회가 재료 전부를 다시 부른다.
    """
    now, level, calls = [1000.0], [279], []

    def handle(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rsplit("/", 1)[1]
        calls.append(path)
        if path == "basic":
            body = {"character_class": "x", "world_name": "스카니아"}
            return httpx.Response(200, json={**body, "character_level": level[0]})
        power = {"stat_name": "전투력", "stat_value": "5"}
        return httpx.Response(200, json={"final_stat": [power]})

    levels = []

    def fake_estimate(materials):
        levels.append(materials.level)
        return Estimate(5, 1)

    monkeypatch.setattr(client_module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(service, "estimate_best_power", fake_estimate)
    nexon = NexonClient("k", throttle=0, transport=httpx.MockTransport(handle))

    async def compare():
        now[0] += 300
        calls.clear()
        await service.fetch_power_info(nexon, "o")
        await fetch_best_power(nexon, "o", date(2026, 12, 28), cache={})

    await nexon.character_basic("o")  # 목록·경험치가 basic 만 받아 둔 상태
    level[0] = 280
    await compare()
    assert levels == [280] and calls.count("basic") == 1
    await compare()
    assert calls == []  # 30분 안에는 다시 부르지 않는다
    await nexon.aclose()


def test_long_texts_are_read_quickly():
    with within(0.5):
        cp._Total().add_text("1" * 50_000 + "레벨 당", 280)
        cp._Total().add_text(("1" * 900 + "\n") * 2000, 280)
        assert cp._set_label("(" * 50_000)
