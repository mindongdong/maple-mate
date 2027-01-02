"""잠재 합을 `STR n%급` 으로 (#403, ADR-0037). 스탯은 모두 지어낸 것이다."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import replace

import pytest

from maple_mate.character import combat_power as cp
from maple_mate.character.combat_power import Estimate, Rate, estimate_best_power
from maple_mate.character.item_summary import MAIN_STATS, summarize

from .test_combat_power import _item, _materials, _with_power
from .test_item_summary import _potential

LEVEL = 295
# 예시 장비(#403)의 잠재와 에디셔널
HAT = (
    ["올스탯 +10%", "스킬 재사용 대기시간 -2초", "올스탯 +7%"],
    ["스킬 재사용 대기시간 -1초", "올스탯 +6%", "캐릭터 기준 9레벨 당 STR +1"],
)


def _stats(job: str) -> tuple[cp._Total, str, str]:
    """(그 장비를 뺀 합계, AP 를 투자한 스탯, 공격력이나 마력)."""
    if job == "제논":
        flat = {"STR": 4000, "DEX": 3000, "LUK": 5000}
        percent = {"STR": 300, "DEX": 300, "INT": 100, "LUK": 300}
        fixed = {"STR": 14000, "DEX": 14000, "LUK": 15000}
        main = "LUK"
    elif job == "데몬어벤져":
        flat, percent = {"HP": 40000, "STR": 2000}, {"HP": 300, "STR": 100}
        fixed, main = {"HP": 120000, "STR": 400}, "STR"
    else:
        [main] = MAIN_STATS[job]
        subs = {"섀도어": ("DEX", "STR"), "비숍": ("LUK",)}.get(job, ("DEX",))
        flat = {main: 6000} | dict.fromkeys(subs, 3000)
        percent = {main: 500} | dict.fromkeys(subs, 200)
        fixed = {main: 30000} | dict.fromkeys(subs, 1000)
    attack = dict.fromkeys(("공격력", "마력"), 3500)
    total = cp._Total(*map(Counter, (flat, percent, fixed, attack)))
    return total, main, "마력" if main == "INT" else "공격력"


def _rate(job: str, options=()) -> Rate:
    """그 장비까지 낀 합계의 교환비."""
    total, main, kind = _stats(job)
    for text in options:
        total.add_text(text, LEVEL)
    return cp._rate(total, job, main, kind, LEVEL)


def _by_score(job: str, options) -> float:
    """`_score` 를 세 번 불러 구한 값: 뺀 값, 넣은 값, 뺀 값에 주스탯 1% 를 더한 값."""
    without, main, kind = _stats(job)
    worn, one = without + cp._Total(), without + cp._Total()
    for text in options:
        worn.add_text(text, LEVEL)
    unit = {"제논": "올스탯 +1%", "데몬어벤져": "최대 HP +1%"}
    one.add_text(unit.get(job, f"{main} +1%"), LEVEL)
    base, got, step = (
        cp._score(t, job, main, kind, LEVEL) for t in (without, worn, one)
    )
    return (got - base) / (step - base)


def _card(job, options, additional=(), slot="모자", rate=None) -> tuple:
    rate = rate or _rate(job, [*options, *additional])
    got = summarize(_potential(options, additional), slot, job, rate=rate)
    return got.potential, got.flat


@pytest.mark.parametrize(
    ("job", "options", "form"),
    [
        ("히어로", [*HAT[0], *HAT[1]], "STR {}%급"),
        ("히어로", ["STR +12%", "공격력 +12", "STR +18", "올스탯 +5"], "STR {}%급"),
        ("히어로", ["STR +9%", "DEX +9%", "DEX +100"], "STR {}%급"),
        ("히어로", ["캐릭터 기준 10레벨 당 공격력 +1", "공격력 +10"], "STR {}%급"),
        ("보우마스터", ["올스탯 +9%", "공격력 +14", "DEX +16"], "DEX {}%급"),
        ("나이트로드", ["LUK +12%", "캐릭터 기준 9레벨 당 LUK +1"], "LUK {}%급"),
        # 부스탯이 둘이다
        ("섀도어", ["올스탯 +9%", "LUK +12%", "공격력 +11"], "LUK {}%급"),
        ("비숍", ["INT +12%", "올스탯 +9%", "마력 +13", "공격력 +13"], "INT {}%급"),
        ("제논", ["올스탯 +9%", "STR +12%", "공격력 +12", "LUK +18"], "올 {}%급"),
        ("제논", ["올스탯 +9%", "캐릭터 기준 9레벨 당 DEX +2"], "올 {}%급"),
        ("데몬어벤져", ["최대 HP +12%", "최대 HP +900", "공격력 +12"], "HP {}%급"),
        ("데몬어벤져", ["최대 HP +12%", "STR +12%", "STR +9%"], "HP {}%급"),
        ("데몬어벤져", ["최대 HP +12%", "올스탯 +9%", "올스탯 +7%"], "HP {}%급"),
        ("데몬어벤져", ["최대 HP +9%", "STR +180", "올스탯 +120"], "HP {}%급"),
    ],
)
def test_the_rate_gives_the_same_as_the_score(job, options, form):
    """풀어 쓴 식과 전투력 식을 세 번 부른 값이 같다."""
    percent = math.floor(_by_score(job, options) + 0.5)
    [*_, last], flat = _card(job, options[:3], options[3:])
    assert (last, flat) == (form.format(percent), ())


def test_the_example_hat():
    """`23 × (1 + B ÷ 4A) + 32 × (100 + STR %) ÷ A`. 32 = 295 ÷ 9 의 몫."""
    rate = _rate("히어로", [*HAT[0], *HAT[1]])
    a, b, percent = 6000 + 32, 3000, 523
    assert rate.percent["올스탯"] == pytest.approx(1 + b / (4 * a))
    assert rate.percent["DEX"] == pytest.approx(b / (4 * a))
    assert rate.flat["STR"] == pytest.approx((100 + percent) / a)
    assert _card("히어로", *HAT, rate=rate) == (("쿨감 3초", "STR 29%급"), ())


def test_flat_attack_by_the_written_out_formula():
    rate = _rate("히어로")
    main, sub = 6000 * 6 + 30000, 3000 * 3 + 1000
    expected = 100 * (main * 4 + sub) / (4 * 6000 * 3500)
    assert rate.flat["공격력"] == pytest.approx(expected)
    assert "마력" not in rate.flat


def test_avenger_by_the_written_out_formula():
    """STR 은 HP 17.5 ÷ 4 와 같다. 단위는 순수 HP 와 장비 HP 를 더한 값의 1%."""
    rate = _rate("데몬어벤져")
    pure, hp, strength = 845 + 90 * LEVEL, 40000, 2000
    unit = (pure + hp) * 4 / 17.5  # STR 로 센 HP 1% 의 100배
    assert rate.percent == pytest.approx(
        {"최대 HP": 1, "STR": strength / unit, "올스탯": strength / unit}
    )
    full = (pure + hp) * 4 + 120000
    power = 4 * (pure / 14 + (full - pure) / 17.5) + strength * 2 + 400
    assert rate.flat == pytest.approx(
        {
            "최대 HP": 400 / (pure + hp),
            "STR": 200 / unit,
            "올스탯": 200 / unit,
            "공격력": 100 * power / (1.5 * 3500 * unit),
        }
    )


@pytest.mark.parametrize(
    "strange",
    [
        "캐릭터 기준 9레벨당 올스탯 +100",
        "캐릭터 기준 9레벨 당 올스탯 +100",
        "캐릭터 기준 9레벨당 최대 HP +9000",
        "0레벨 당 STR +100",
        "레벨당 STR +100",
    ],
)
@pytest.mark.parametrize("job", ["히어로", "제논", "데몬어벤져"])
def test_a_strange_per_level_line_is_skipped(job, strange):
    """확인하지 못한 문장은 세지 않고, 혼자면 바꾸지 않은 모양 그대로다."""
    rate = _rate(job)
    known = ["공격력 +30", "최대 HP +9%", "올스탯 +9%"]
    assert _card(job, known, [strange], rate=rate) == _card(job, known, rate=rate)
    alone = summarize(_potential([strange]), "모자", job)
    assert _card(job, [strange], rate=rate) == (alone.potential, alone.flat)


@pytest.mark.parametrize(
    ("job", "options", "card"),
    [
        # 바꿀 것이 없으면 글이 지금과 같다
        ("히어로", ["STR +12%", "STR +9%", "공격력 +9%"], ("공9%", "STR 21%")),
        ("제논", ["올스탯 +9%", "올스탯 +3%"], ("올12%",)),
        ("데몬어벤져", ["최대 HP +12%"], ("HP 12%",)),
        ("히어로", ["크리티컬 데미지 +8%", "몬스터 방어율 무시 +40%"], ("크뎀 8%",)),
        (
            "히어로",
            ["메소 획득량 +20%", "아이템 드롭률 +20%"],
            ("아획 20%", "메획 20%"),
        ),
    ],
)
def test_nothing_to_convert_reads_as_before(job, options, card):
    assert _card(job, options) == (card, ())


@pytest.mark.parametrize("slot", ["무기", "보조무기", "엠블렘"])
def test_weapon_damage_stays_apart(slot):
    options = ["보스 몬스터 데미지 +40%", "공격력 +12%", "올스탯 +6%"]
    additional = ["공격력 +12", "데미지 +10%", "캐릭터 기준 9레벨 당 STR +1"]
    groups, flat = _card("히어로", options, additional, slot)
    assert groups[:2] == ("보뎀50%", "공12%")
    # 6 × 1.12 + 공격력 12 의 3.9 + 32 의 3.2
    assert groups[2:] == ("STR 14%급",) and flat == ()


def test_drop_rate_stays_before_the_converted_value():
    options = ["아이템 드롭률 +20%", "STR +36"]
    assert _card("히어로", options) == (("아획 20%", "STR 4%급"), ())


def test_what_rounds_to_nothing_is_kept_as_it_is():
    """0%급이라고 적지 않는다. 고정값이 사라지지도 않는다."""
    assert _card("데몬어벤져", ["최대 HP +60"]) == ((), ("HP 60",))
    assert _card("히어로", ["DEX +3%"]) == ((), ())


def test_without_a_rate_the_flat_values_stay():
    """챌린저스와 전투력을 계산하지 못한 캐릭터."""
    got = summarize(_potential(*HAT), "모자", "히어로")
    assert got.potential == ("쿨감 3초", "올스탯 23%")
    assert got.flat == ("9레벨당 STR 1",)


def test_another_main_stat_is_not_converted():
    """AP 를 직업 표와 다른 스탯에 투자했다."""
    assert _card("히어로", *HAT, rate=_rate("비숍")) == (
        ("쿨감 3초", "올스탯 23%"),
        ("9레벨당 STR 1",),
    )


def test_an_unknown_job_is_left_out():
    assert _card("시티즌", *HAT, rate=_rate("히어로")) == ((), ())


def test_the_detail_keeps_the_real_lines():
    raw = _potential(*HAT)
    rated = summarize(raw, "모자", "히어로", rate=_rate("히어로"))
    assert rated.detail == summarize(raw, "모자", "히어로").detail


# ── 전투력 계산에서 꺼내기 ──────────────────────────────────────────────────


def _gear(presets) -> dict:
    return {"preset_no": 1, "item_equipment": presets[0]} | {
        f"item_equipment_preset_{n}": items for n, items in enumerate(presets, 1)
    }


def test_the_rate_is_of_the_best_combination():
    """최고 전투력이 나온 장비와 하이퍼 스탯으로 센다."""
    hunt = [_item("사냥 모자", attack_power=1000)]
    boss = [_item("보스 모자", attack_power=1500, str=500, all_stat=20)]
    m = _materials(
        equipment=_gear([hunt, boss]),
        hyper_stat={
            "use_preset_no": "1",
            "hyper_stat_preset_3": [{"stat_increase": "힘 3000 증가"}],
        },
    )
    best = estimate_best_power(_with_power(m, 61560))
    assert best.preset == 2
    rate = best.rate
    assert (rate.main, rate.level) == (("STR",), 280)
    # A = AP 1000 + 장비 500, STR 20%, 하이퍼 3000, 공격력 1500
    assert rate.flat["STR"] == pytest.approx(120 / 1500)
    assert rate.flat["공격력"] == pytest.approx(
        100 * 4 * (1500 * 1.2 + 3000) / (4 * 1500 * 1500)
    )


@pytest.mark.parametrize(
    ("job", "main"), [("제논", ("STR", "DEX", "LUK")), ("데몬어벤져", ("HP",))]
)
def test_the_unit_of_xenon_and_avenger(job, main):
    assert _rate(job).main == main == MAIN_STATS[job]


def test_no_stat_to_measure_by_gives_no_rate():
    total, main, kind = _stats("히어로")
    assert cp._rate(replace(total, flat=Counter()), "히어로", main, kind, 1) is None


def test_the_rate_does_not_change_the_estimate():
    m = _with_power(_materials(), 61560)
    best = estimate_best_power(m)
    assert best == Estimate(best.power, best.preset) and best.rate is not None
