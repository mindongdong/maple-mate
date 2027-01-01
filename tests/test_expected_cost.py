"""기대값 엔진 단위테스트 — 마르코프 누적기댓값 vs 이미지 + 운지수/손익메소.

expected_meso(level, 0, N) 는 기댓값 이미지 "누적기댓값"(정가 plain)을 재현해야 한다.
이미지는 정수 메소로 절사 표기 → 엔진 float 와 ±1 차이(허용오차 2)로 검증. 파괴 구간(16성+)
포함 — 파괴→12성 되돌림 고정점 풀이가 맞아야 통과한다.
"""

from __future__ import annotations

import random
import time
from array import array

import pytest

from maple_mate.history.expected_cost import (
    ClimbItem,
    _climb_attempt_samples,
    _item_meso_samples,
    actual_paid_meso,
    expected_meso,
    meso_luck_percentile,
    net_meso,
)
from maple_mate.history.service import StarforceAttempt, aggregate_starforce
from maple_mate.history.starforce_data import DESTROY_STAR, STARFORCE_PROB, cost

# 기댓값/200레벨_기댓값.png "누적기댓값" (reach N → 메소). 16~20성 = 파괴 구간.
_CUM_200 = {
    1: 234_947,
    2: 729_836,
    5: 3_952_431,
    10: 18_069_010,
    15: 732_061_370,
    16: 1_015_240_995,
    17: 1_360_520_194,
    18: 2_811_073_257,
    20: 13_539_425_831,
}
# 기댓값/250레벨_기댓값.png "누적기댓값".
_CUM_250 = {
    1: 457_894,
    5: 7_714_142,
    10: 35_278_280,
    12: 161_432_369,
    14: 700_722_369,
    15: 1_429_782_702,
}


@pytest.mark.parametrize("n,expected", _CUM_200.items())
def test_expected_meso_level_200_matches_cumulative_image(
    n: int, expected: int
) -> None:
    assert expected_meso(200, 0, n) == pytest.approx(expected, abs=2)


@pytest.mark.parametrize("n,expected", _CUM_250.items())
def test_expected_meso_level_250_matches_cumulative_image(
    n: int, expected: int
) -> None:
    assert expected_meso(250, 0, n) == pytest.approx(expected, abs=2)


def test_expected_meso_zero_when_end_not_above_start() -> None:
    assert expected_meso(200, 5, 5) == 0.0
    assert expected_meso(200, 7, 3) == 0.0


def test_expected_meso_destruction_region_costs_more_than_no_destruction() -> None:
    # 16성(파괴 구간 진입)은 15성보다 비싸야 한다(파괴 후 재등반 기대비용 반영).
    assert expected_meso(200, 0, 16) > expected_meso(200, 0, 15)


def test_expected_meso_interval_uses_absorbing_start() -> None:
    # 구간 시작이 0 이 아니어도 흡수 비용으로 계산된다(파괴는 12로 되돌림).
    v = expected_meso(200, 15, 18)
    assert v > 0


def test_net_meso_rounds_difference() -> None:
    assert net_meso(100, 250.4) == -150  # round(100 - 250.4)
    assert net_meso(1000, 600.0) == 400


# ── meso_luck_percentile: 메소 행운 백분위 (ADR-0002) ──────────────────────────


def test_meso_luck_none_when_no_items() -> None:
    assert meso_luck_percentile([]) is None


def test_meso_luck_mc_mean_approximates_markov_expected() -> None:
    # 시뮬 평균이 마르코프 기대값과 ±5% 이내(엔진 일관성). 0→18(파괴 구간 포함). 무이벤트 마스크.
    nothing = frozenset()
    samples = _item_meso_samples(200, 0, 18, *[nothing] * 4, False, 2000)
    mc_mean = sum(samples) / len(samples)
    assert mc_mean == pytest.approx(expected_meso(200, 0, 18), rel=0.05)


def test_meso_luck_high_when_cheap() -> None:
    # 기댓값의 40%만 쓰면 매우 운 좋음 → 상위권(L 큼).
    exp = expected_meso(200, 0, 18)
    score = meso_luck_percentile([(200, 0, 18, int(exp * 0.4))])
    assert score is not None and score > 80


def test_meso_luck_low_when_expensive() -> None:
    # 기댓값의 2배를 쓰면 매우 운 나쁨 → 하위권(L 작음).
    exp = expected_meso(200, 0, 18)
    score = meso_luck_percentile([(200, 0, 18, int(exp * 2))])
    assert score is not None and score < 20


def test_meso_luck_monotonic_cheaper_is_luckier() -> None:
    exp = expected_meso(200, 0, 18)
    cheap = meso_luck_percentile([(200, 0, 18, int(exp * 0.6))])
    pricey = meso_luck_percentile([(200, 0, 18, int(exp * 1.4))])
    assert cheap is not None and pricey is not None and cheap > pricey


def test_meso_luck_same_bucket_items_are_decorrelated() -> None:
    # 같은 (시작★,최종★) 장비 여러 개를 똑같은 비율로 싸게 끝냈으면, 독립 합산상 1개보다
    # 훨씬 더 운 좋아야 한다(중심극한: 평균에서 √m·σ 만큼 더 벗어남). 시드 상관 버그가
    # 있으면 완전 상관이라 1개와 동일한 백분위로 압축돼 이 검증이 실패한다.
    exp = expected_meso(200, 0, 18)
    cheap = int(exp * 0.6)
    one = meso_luck_percentile([(200, 0, 18, cheap)])
    five = meso_luck_percentile([(200, 0, 18, cheap)] * 5)
    assert one is not None and five is not None
    assert five > one + 5  # 압축이 풀려 유의하게 더 높은 행운 백분위


def test_finished_climbs_keep_their_values() -> None:
    """끝내지 못한 구간이 없으면 #278 전과 같은 값이다."""
    destroy, every = frozenset(range(15, 22)), frozenset(range(30))
    once = float(cost(200, 17))
    for items, score in (
        ([(200, 17, 18, once)], 92.46),
        ([(200, 17, 18, once * 10)], 36.2),
        ([(200, 15, 19, 2e9, destroy, every), (160, 12, 17, 4e8)], 71.14),
        ([(200, 21, 22, 3e9), (200, 21, 22, 1e9)], 74.52),
    ):
        assert meso_luck_percentile(items) == pytest.approx(score)


# ── 끝내지 못한 구간 (#278) ─────────────────────────────────────────────────


def _unfinished(star: int, tries: int) -> ClimbItem:
    """star 에서 tries 번 눌러 별이 그대로인 장비."""
    paid = float(cost(200, star) * tries)
    return ClimbItem(200, star, star, 0, unfinished_meso=paid)


@pytest.mark.parametrize("star", [10, 17, 22])
def test_one_failure_is_half_of_the_chance_to_fail(star: int) -> None:
    fail = 1 - STARFORCE_PROB[star][0]
    score = meso_luck_percentile([_unfinished(star, 1)])
    assert score == pytest.approx(50 * fail, abs=2)


def test_more_failures_are_worse_but_never_the_worst() -> None:
    scores = [meso_luck_percentile([_unfinished(17, n)]) for n in (1, 3, 10, 20)]
    assert scores == sorted(scores, reverse=True) and scores[-1] > 1


def test_a_discount_does_not_change_the_luck_of_failures() -> None:
    """할인한 금액에 소수가 남아도 같은 횟수만큼 쓴 것으로 센다."""
    every = frozenset(range(30))
    for level in range(100, 251, 10):
        paid = [actual_paid_meso(level, [(17, off)] * 3) for off in (False, True)]
        full = ClimbItem(level, 17, 17, 0, unfinished_meso=paid[0])
        cheap = ClimbItem(level, 17, 17, 0, frozenset(), every, paid[1])
        assert meso_luck_percentile([cheap]) == meso_luck_percentile([full])


def _average_luck(*gear: tuple[int, int], people: int) -> float:
    """gear = (시작 별, 시도 수)대로 누른 people 명의 평균 백분위. 씨앗은 고정이다."""
    rng = random.Random(278)
    scores = []
    for _ in range(people):
        attempts = []
        for item, (star, tries) in enumerate(gear):
            for second in range(tries):
                up, stay, _ = STARFORCE_PROB[star]
                roll = rng.random()
                after, result = star + 1, "성공"
                if roll >= up:
                    after, result = star, "실패(유지)"
                if roll >= up + stay:
                    after, result = DESTROY_STAR, "파괴"
                when = f"2026-02-01T10:00:{second:02d}+09:00"
                attempts.append(StarforceAttempt(f"{item}", star, after, result, when))
                star = after
        score = aggregate_starforce(attempts, lambda item: 200).luck_score
        assert score
        scores.append(score)
    return sum(scores) / people


@pytest.mark.slow
@pytest.mark.parametrize("gear", [(17, 1), (17, 5), (17, 30), (22, 5), (22, 30)])
def test_people_in_the_same_condition_average_fifty(gear: tuple[int, int]) -> None:
    """백분위가 맞으면 같은 별에서 같은 횟수를 누른 사람들의 평균은 50이다."""
    assert 45 < _average_luck(gear, people=300) < 55


@pytest.mark.slow
@pytest.mark.parametrize(
    "gear",
    [[(17, 1)] * 10, [(17, 10)] * 3, [(15, 20), (17, 20), (21, 20)], [(22, 10)] * 5],
)
def test_many_items_do_not_make_everyone_lucky(gear: list[tuple[int, int]]) -> None:
    """장비가 여럿이면 올린 장비가 크게 앞서는 만큼 못 올린 장비도 뒤진 것으로 센다."""
    assert 40 < _average_luck(*gear, people=150) < 60


def test_a_long_streak_is_quick_even_the_first_time() -> None:
    """25성에서 300번 실패. 다른 작업과 CPU를 나눠 써도 흔들리지 않게 쓴 CPU 시간을 잰다."""
    started = time.thread_time()
    score = meso_luck_percentile([_unfinished(25, 300)])
    assert time.thread_time() - started < 1
    assert score is not None and 0 < score < 50


# ── 이벤트 보정 (ADR-0016) ─────────────────────────────────────────────────


def test_no_event_masks_match_legacy_values() -> None:
    # 빈 마스크 = 정가·무이벤트 회귀: 기대값/분포 모두 현행 값과 동일.
    assert expected_meso(200, 15, 18, frozenset(), frozenset()) == expected_meso(
        200, 15, 18
    )
    assert meso_luck_percentile(
        [ClimbItem(200, 0, 18, 5_000_000_000)]
    ) == meso_luck_percentile([(200, 0, 18, 5_000_000_000)])


def test_destroy_reduction_lowers_expected_in_destroy_region() -> None:
    # 파괴감소(d↓ → 재등반↓)는 파괴 구간 기대값을 낮춘다.
    destroy = frozenset(range(15, 22))
    assert expected_meso(200, 15, 21, destroy, frozenset()) < expected_meso(200, 15, 21)


def test_destroy_reduction_below_destroy_floor_has_no_effect() -> None:
    # 파괴 없는 성수(d=0)는 파괴감소 마스크가 무영향(11→13 구간).
    destroy = frozenset({11, 12})
    assert expected_meso(200, 11, 13, destroy, frozenset()) == expected_meso(
        200, 11, 13
    )


def test_event_adjustment_pulls_inflated_luck_toward_median() -> None:
    # 핵심: 파괴감소 이벤트 중 강화한 실지불을 *무이벤트* 분포로 재면 과대평가(운 좋아 보임).
    # 같은 actual 을 *이벤트 조건* 분포로 재면 백분위가 낮아진다(50%쪽 회귀). 분포가 더 싸지므로
    # 고정 actual 대비 '더 비싼 표본 비율'이 줄어 L 가 작아진다(수학적으로 naive ≥ adjusted).
    destroy = frozenset(range(15, 22))
    actual = int(expected_meso(200, 15, 21, destroy, frozenset()))
    naive = meso_luck_percentile([ClimbItem(200, 15, 21, actual)])
    adjusted = meso_luck_percentile(
        [ClimbItem(200, 15, 21, actual, destroy, frozenset())]
    )
    assert naive is not None and adjusted is not None
    assert naive > adjusted


def test_uniform_discount_is_percentile_neutral() -> None:
    # 할인을 actual·분포 양쪽에 동일 적용(모든 성수)하면 백분위는 불변 — 0.7 균일 스케일은
    # 순서를 보존한다(손익도 0.7배일 뿐 부호·정렬 동일 = 할인 중립, CONTEXT §165).
    all_stars = frozenset(range(30))
    actual = int(expected_meso(200, 0, 18) * 0.8)
    base = meso_luck_percentile([ClimbItem(200, 0, 18, actual)])
    discounted = meso_luck_percentile(
        [ClimbItem(200, 0, 18, actual * 0.7, frozenset(), all_stars)]
    )
    assert base is not None and discounted is not None
    assert discounted == pytest.approx(base, abs=0.5)


def test_actual_paid_meso_applies_discount_per_attempt() -> None:
    # 실지불 = 시도별 실제 할인 플래그. 할인 시도는 0.7배, 정가 시도는 그대로.
    cost_11, cost_12 = 20_891_500, 38_048_200  # cost(200,11)·cost(200,12)
    full = actual_paid_meso(200, [(11, False), (12, False)])
    assert full == float(cost_11 + cost_12)
    half_disc = actual_paid_meso(200, [(11, True), (12, False)])
    assert half_disc == pytest.approx(cost_11 * 0.7 + cost_12)


# ── 그때의 확률과 복구 방식 (#400) ─────────────────────────────────────────

EVERY = frozenset(range(30))


def _mean(start: int, end: int, *rules) -> float:
    samples = _item_meso_samples(200, start, end, *rules, 5000)
    assert isinstance(samples, array) and samples.typecode == "d"
    return sum(samples) / len(samples)


@pytest.mark.parametrize("guard", [frozenset(), frozenset({15, 16, 17})])
@pytest.mark.parametrize("keep", [False, True])
@pytest.mark.parametrize(("start", "end"), [(10, 17), (17, 22), (22, 24)])
def test_the_expected_cost_is_the_mean_of_the_samples(start, end, keep, guard) -> None:
    rules = (frozenset({17, 18}), frozenset({18}), EVERY, guard, keep)
    expected = expected_meso(200, start, end, *rules)
    assert _mean(start, end, *rules) == pytest.approx(expected, rel=0.05)


def test_a_guarded_star_never_breaks_and_costs_the_same() -> None:
    """17성에서 18성으로 갈 때 17성을 누른 것뿐이다."""
    guard = frozenset({17})
    tries = _climb_attempt_samples(17, 18, frozenset(), frozenset(), guard, False, 5000)
    width = len(tries) // 5000
    assert sum(tries) == sum(tries[width - 1 :: width])  # 12~16성을 누른 적이 없다
    plain = expected_meso(200, 17, 18, guard_stars=guard)
    assert plain == pytest.approx(cost(200, 17) / STARFORCE_PROB[17][0])


def test_a_kept_star_costs_less_than_climbing_back() -> None:
    kept, back = (expected_meso(200, 17, 22, keep=keep) for keep in (True, False))
    assert kept < back


def test_the_samples_are_small_enough_to_keep() -> None:
    tries = _climb_attempt_samples(
        17, 22, frozenset(), frozenset(), frozenset(), False, 5000
    )
    assert isinstance(tries, array) and tries.typecode == "H"
    assert _climb_attempt_samples.cache_info().maxsize == 512
    assert _item_meso_samples.cache_info().maxsize == 2048
