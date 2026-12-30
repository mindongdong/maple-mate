"""가짜 응답으로 확인 스크립트를 시험한다. 이름과 수치는 모두 지어낸 것이다."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from maple_mate.nexon.client import NexonClient
from scripts import check_combat_ratio as cr

KEY = "secret-key"


def item(slot, part, attack, *, exceptional=0, boss=0, potential=None):
    zero = dict.fromkeys(("str", "dex", "int", "luk", "max_hp", "magic_power"), "0")
    return {
        "item_name": f"지어낸 {part}",
        "item_equipment_slot": slot,
        "item_equipment_part": part,
        "starforce": "0",
        "item_total_option": zero
        | {"attack_power": str(attack), "boss_damage": str(boss)}
        | {"damage": "0", "all_stat": "0"},
        "item_exceptional_option": zero | {"attack_power": str(exceptional)},
        "potential_option_1": potential,
    }


def person(job, items, power, **basic):
    """STR 1000만 있는 사람. 계산값 = 40 × 공격력 × (1 + 데미지) × 1.35 (제로는 × 1.287)."""
    ap = {"STR": 1000, "DEX": 0, "INT": 0, "LUK": 0}
    stats = {f"AP 배분 {k}": v for k, v in ap.items()} | {"전투력": round(power)}
    return {
        "character/basic": {
            "character_class": job,
            "character_level": 280,
            "world_name": "스카니아",
            "character_guild_name": None,
            "access_flag": "true",
        }
        | basic,
        "character/stat": {
            "final_stat": [
                {"stat_name": k, "stat_value": str(v)} for k, v in stats.items()
            ]
        },
        "character/item-equipment": {
            "preset_no": 1,
            "item_equipment": items,
            "item_equipment_preset_1": items,
            "title": None,
        },
        "character/set-effect": {"set_effect": []},
        "character/hyper-stat": {"use_preset_no": "1"},
        "character/ability": {"preset_no": 1, "ability_info": []},
        "character/hexamatrix-stat": {},
        "character/symbol-equipment": {"symbol": []},
        "character/pet-equipment": {},
        "character/skill": {"character_skill": []},
        "user/union-raider": {"use_preset_no": 1, "union_raider_stat": []},
        "user/union-artifact": {"union_artifact_effect": []},
        "user/union-champion": {},
    }


class FakeNexon:
    def __init__(self, people):
        self.people, self.calls = people, []

    def __call__(self, request):
        self.calls.append(time.monotonic())
        path, query = request.url.path.split("/v1/")[1], request.url.params
        if path == "id":
            name = query["character_name"]
            if name not in self.people:
                error = {"name": "OPENAPI00004", "message": f"{name} {KEY}"}
                return httpx.Response(400, json={"error": error})
            return httpx.Response(200, json={"ocid": f"ocid-{name}"})
        found = self.people[query["ocid"].removeprefix("ocid-")][path]
        return httpx.Response(200, json=found)


def run(people, names=None, throttle=0.0):
    fake = FakeNexon(people)

    async def go():
        transport = httpx.MockTransport(fake)
        async with NexonClient(KEY, throttle=throttle, transport=transport) as nexon:
            return await cr.check(nexon, names or list(people))

    return asyncio.run(go()), fake


def medians(text, group):
    block = text.split(group)[1].split("\n\n")[0]
    return [float(x.split("중앙값 ")[1].split()[0]) for x in block.splitlines()[1:]]


HAT, BLADE, BIG = "모자", "태도", "대검"


def people(counted: bool, *, blade_boss_counted=True):
    """게임이 두 수치를 전투력에 넣는(counted) 세상과 넣지 않는 세상. 진짜 비율은 1.14 ± 0.01."""
    found = {}
    for n, noise in enumerate((1.13, 1.135, 1.14, 1.145, 1.15)):
        base = 54 * noise
        plain = [item("모자", HAT, 1000)]
        found[f"보통{n}"] = person("히어로", plain, base * 1000)
        strong = [item("모자", HAT, 1000, exceptional=60)]
        found[f"강화{n}"] = person("히어로", strong, base * (1060 if counted else 1000))
        zero = [
            item("무기", BLADE, 1000, boss=30, potential="보스 몬스터 데미지 +20%"),
            item("보조무기", BIG, 1000),
        ]
        base *= 1.287
        found[f"대검{n}"] = person("제로", zero, base * 1000 * 1.5)
        glass = [*zero, item("보조무기", "모래시계", 500, boss=50)]
        damage = 2.0 if blade_boss_counted else 1.5
        power = 1500 * damage if counted else 1000 * 1.5
        found[f"시계{n}"] = person("제로", glass, base * power)
    return found


def test_counted_world_moves_to_the_median():
    text, _ = run(people(True))
    before, only, _, after = medians(text, cr.GROUPS[0])
    assert before == pytest.approx(1.14 * 1.06, abs=1e-3)
    assert (only, after) == pytest.approx((1.14, 1.14), abs=1e-3)
    before, _, only, after, no_blade = medians(text, cr.GROUPS[1])
    assert before == pytest.approx(1.14 * 2, abs=1e-3)
    assert (only, after) == pytest.approx((1.14, 1.14), abs=1e-3)
    assert no_blade > 1.4
    for group in cr.GROUPS[2:]:
        assert medians(text, group) == pytest.approx([1.14] * 4, abs=1e-3)
    assert "다시 구하면 1.287" in text


def test_uncounted_world_moves_away():
    text, _ = run(people(False))
    before, *_, after = medians(text, cr.GROUPS[0])
    assert before == pytest.approx(1.14, abs=1e-3) and after < 1.08
    before, _, _, after, _ = medians(text, cr.GROUPS[1])
    assert before == pytest.approx(1.14, abs=1e-3) and after < 0.6


def test_blade_damage_replaced_by_hourglass_is_visible():
    text, _ = run(people(True, blade_boss_counted=False))
    *_, after, no_blade = medians(text, cr.GROUPS[1])
    assert after < 1.0 and no_blade == pytest.approx(1.14, abs=1e-3)


def test_nothing_identifying_is_printed_and_the_rest_are_counted():
    plain = [item("모자", HAT, 1000)]
    found = people(True) | {
        "도전중": person("히어로", plain, 1, world_name="챌린저스3"),
        "오래쉼": person("히어로", plain, 1, access_flag="false"),
        "빈응답": person(None, None, 1),
    }
    text, _ = run(found, [*found, "없는이름"])
    for secret in (*found, "없는이름", "ocid", KEY, "지어낸"):
        assert secret not in text
    assert "계산한 사람 20명" in text
    for why in ("챌린저스", "7일 넘게", "조회 실패(INVALID_PARAM)", "응답 해석 실패"):
        assert f"뺀 사람 1명: {why}" in text


def test_calls_are_spaced():
    one = {"보통0": people(True)["보통0"]}
    _, fake = run(one, throttle=0.05)
    assert len(fake.calls) <= cr.CALLS_PER_PERSON
    gaps = [b - a for a, b in zip(fake.calls, fake.calls[1:])]
    assert sum(gaps) >= 0.05 * len(gaps) * 0.95


def test_names_file(tmp_path):
    path = tmp_path / "names.txt"
    path.write_text("# 메모\n하나\n\n둘\n하나\n셋\n", encoding="utf-8")
    assert cr.read_names(path, 2) == ["하나", "둘"]
