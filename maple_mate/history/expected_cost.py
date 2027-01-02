"""스타포스 기대값·운빨 엔진 (순수). 메소 컬럼(기대/실제)과 운빨 백분위 산출.

- expected_meso: 마르코프 흡수 기대비용(시작★→최종★). 파괴→12성 되돌림을 고정점으로 풀이.
- actual_paid_meso: 실지불(할인 반영) 합산 — 운빨·손익의 분자(ADR-0016).
- net_meso: 총 사용 − 기댓값 (기댓값 대비 손익, CONTEXT.md).
- meso_luck_percentile: 실제 총 메소가 가능한 결과 분포에서 상위 몇 %인지(ADR-0002).
  손익과 같은 메소 기반 → 정렬 일치, 파괴 손해 반영. 몬테카를로(레벨 무관 시도분포 캐시).
  아직 다음 별에 닿지 못한 구간은 쓴 만큼까지만 견준다(#278).

이벤트 보정(ADR-0016): 기대값·분포·비용을 강화 당시 이벤트(파괴확률 감소·비용 할인)로 중립화한다 —
성수별 마스크(destroy_stars·discount_stars)를 주입받아 조정 확률 `(p',m',d')`·조정 비용 `cost'`를 쓴다.
마스크가 빈 frozenset 이면 정가·무이벤트와 **동일**(회귀 가드).

그때의 규칙(#400): catch_stars 는 성공 확률 1.05배, guard_stars 는 파괴 방지를 쓴 성수, keep 은 파괴된 뒤
12성이 아니라 그 별로 복구하는지다. 복구와 파괴 방지에 더 든 메소는 기록에 없어 실지불과 표본 양쪽에서 뺀다.

검증: expected_meso(level, 0, N) 가 기댓값 이미지 "누적기댓값" 재현(test_expected_cost.py).
"""

from __future__ import annotations

import math
import random
from array import array
from collections.abc import Iterable, Sequence
from functools import lru_cache
from itertools import islice
from typing import NamedTuple

from .starforce_data import (
    DESTROY_STAR,
    KEEP_STAR,
    MAX_STAR,
    STARFORCE_PROB,
    apply_catch,
    apply_destroy_reduction,
    cost,
    discounted_cost,
)


class ClimbItem(NamedTuple):
    """운빨 분포 산출 단위 — 레벨 매칭 아이템 1개의 climb + 실지불 + 성수별 이벤트 마스크.

    destroy_stars/discount_stars 가 빈 frozenset 이면 정가·무이벤트(현행과 동일). 4-튜플
    ``(level, start, end, actual)`` 도 ``ClimbItem(*t)`` 로 받아 빈 마스크로 정규화한다(회귀 가드).
    unfinished_meso 는 end_star 에 닿은 뒤 다음 별을 노리며 썼지만 아직 못 올린 실지불이다(#278).
    """

    level: int
    start_star: int
    end_star: int
    actual_meso: float
    destroy_stars: frozenset[int] = frozenset()
    discount_stars: frozenset[int] = frozenset()
    unfinished_meso: float = 0.0
    catch_stars: frozenset[int] = frozenset()
    guard_stars: frozenset[int] = frozenset()
    keep: bool = False


def _prob_row(
    star: int,
    destroy_stars: frozenset[int],
    catch_stars: frozenset[int],
    guard_stars: frozenset[int],
    keep: bool,
) -> tuple[float, float, float]:
    """성수의 1행 전이확률 (성공, 유지, `_fallen(keep)` 성으로 내려감)."""
    row = STARFORCE_PROB[star]
    if star in catch_stars:
        row = apply_catch(row)
    if star in destroy_stars:
        row = apply_destroy_reduction(row)
    if star in guard_stars or (keep and star <= KEEP_STAR):  # 그 별에 머문다
        p, m, d = row
        row = (p, m + d, 0.0)
    return row


def _fallen(keep: bool) -> int:
    """파괴되어 내려가는 별."""
    return KEEP_STAR if keep else DESTROY_STAR


def _item_cost(level: int, star: int, discount_stars: frozenset[int]) -> float:
    """성수의 1회 시도 비용 — discount_stars 에 들면 30% 할인, 아니면 정가(float)."""
    return (
        discounted_cost(level, star)
        if star in discount_stars
        else float(cost(level, star))
    )


DEFAULT_SIMS = (
    5000  # (시작★,최종★)별 몬테카를로 표본 수. 분포는 레벨 무관이라 1회만 계산·캐시.
)
_DECORR_STRIDE = (
    7919  # 같은 (시작★,최종★) 아이템 간 페어링 탈상관용 소수 오프셋(아래 참조).
)
_SIM_GUARD = 5000  # 단일 시뮬 최대 시도(파괴 지옥 꼬리에서 무한루프 방지)


def expected_meso(
    level: int,
    start_star: int,
    end_star: int,
    destroy_stars: frozenset[int] = frozenset(),
    discount_stars: frozenset[int] = frozenset(),
    catch_stars: frozenset[int] = frozenset(),
    guard_stars: frozenset[int] = frozenset(),
    keep: bool = False,
) -> float:
    """start_star → end_star 도달까지의 기대 소모 메소. 마스크 빈 경우 = 정가·무이벤트(현행).

    상태=성수. 전이: 성공→s+1 / 유지→s / 파괴→F(12, 별을 유지하면 22). 비용=조정비용 매 시도.
    흡수 상태 C[end]=0, C[s]=(cost+p·C[s+1]+d·C[F])/(1−m). 파괴가 F로 되돌리므로
    C[F]=X 를 미지수로 두고 C[s]=a[s]+b[s]·X 하향 전개 → C[F]=X 고정점으로 X 해 → 역대입.

    이벤트 보정(ADR-0016): destroy_stars 성수는 `(p,m',d')` 조정(파괴↓), discount_stars 성수는
    비용 30% 할인. 둘 다 그 성수의 a/b 계수에만 들어가 기대값을 강화 당시 조건으로 맞춘다.
    """
    if end_star <= start_star:
        return 0.0
    if not 0 <= start_star or end_star > MAX_STAR:
        raise ValueError(f"성수 범위 오류: start={start_star}, end={end_star}")

    fallen = _fallen(keep)
    rows = [
        _prob_row(s, destroy_stars, catch_stars, guard_stars, keep)
        for s in range(end_star)
    ]
    # C[s] = a[s] + b[s]·X (X = C[fallen]). a[end]=b[end]=0 (흡수).
    a = [0.0] * (end_star + 1)
    b = [0.0] * (end_star + 1)
    for s in range(end_star - 1, -1, -1):
        p, m, d = rows[s]
        denom = 1.0 - m
        a[s] = (_item_cost(level, s, discount_stars) + p * a[s + 1]) / denom
        b[s] = (p * b[s + 1] + d) / denom

    has_destroy = any(d > 0 for _, _, d in rows[start_star:])
    if has_destroy and fallen <= end_star:
        x = a[fallen] / (1.0 - b[fallen])
    else:
        x = 0.0  # 파괴 구간 미포함 → b[s] 전부 0, X 무관(곱해서 사라짐)
    return a[start_star] + b[start_star] * x


def actual_paid_meso(level: int, attempts: Iterable[tuple[int, bool]]) -> float:
    """이력 시도들의 실지불 합(분자, 할인 반영). attempts = [(before_star, 할인적용여부), ...].

    각 시도의 **실제** 할인 플래그로 정확 계산(ADR-0016 §3-3): 할인 시 정가×0.7, 아니면 정가.
    float 유지(표시에서 정수화). 무이벤트(전부 False)면 정가 합산이다.
    """
    return sum(
        discounted_cost(level, s) if discounted else float(cost(level, s))
        for s, discounted in attempts
    )


def net_meso(actual: float, expected: float) -> int:
    """기댓값 대비 손익 = 실제 − 기대 (반올림 정수). 음수면 기댓값보다 덜 씀(운 좋음)."""
    return round(actual - expected)


# 1년 치면 서로 다른 구간과 조건이 20명에 600개쯤이다. 두 캐시를 합쳐 200MB 를 넘지 않게 둔다(#400).
@lru_cache(maxsize=512)
def _climb_attempt_samples(
    start: int,
    end: int,
    destroy_stars: frozenset[int],
    catch_stars: frozenset[int],
    guard_stars: frozenset[int],
    keep: bool,
    n_sims: int,
) -> array[int]:
    """start★→end★ climb 을 n_sims 회 시뮬 → 각 표본의 '성수별 시도횟수' 벡터를 이어 붙인 것.

    벡터 하나는 `_lowest(start, keep)` 부터 end−1 성까지다. 레벨 무관(확률표만 결정) → 구간과 조건별
    1회 계산 후 캐시. 결정적 시드라 재현 가능. 전이: 성공→s+1 / 유지→s / 파괴→`_fallen(keep)`.
    가드 초과(극단 파괴 꼬리)는 절단. 할인은 비용에만 영향이라 이 단계 키에 불포함.
    """
    rng = random.Random(start * 100 + end)
    probs = [
        _prob_row(s, destroy_stars, catch_stars, guard_stars, keep) for s in range(end)
    ]
    ups, stays = [p for p, _, _ in probs], [p + m for p, m, _ in probs]
    fallen, lowest = _fallen(keep), _lowest(start, keep)
    samples = array("H")
    # 봇이 막 떴을 때 걸리는 시간의 거의 전부다. 1년 치면 수백만 번을 돌아 변수를 미리 꺼내 둔다(#400).
    draws = iter(rng.random, 1.0)  # 끝나지 않는다. random() 은 1.0 을 주지 않는다
    for _ in range(n_sims):
        counts = [0] * end
        star = start
        up, stay = ups[star], stays[star]
        for r in islice(draws, _SIM_GUARD):
            counts[star] += 1
            if r < up:
                star += 1
                if star == end:
                    break
            elif r < stay:
                continue
            else:
                star = fallen
            up, stay = ups[star], stays[star]
        samples.extend(counts[lowest:])
    return samples


def _lowest(start: int, keep: bool) -> int:
    return min(start, _fallen(keep))


@lru_cache(maxsize=2048)
def _item_meso_samples(
    level: int,
    start: int,
    end: int,
    destroy_stars: frozenset[int],
    discount_stars: frozenset[int],
    catch_stars: frozenset[int],
    guard_stars: frozenset[int],
    keep: bool,
    n_sims: int,
) -> array[float]:
    """(level,start,end,조건) climb 의 총 메소 표본 분포. 시도횟수 벡터 × 조정 비용 합산."""
    costs = [
        _item_cost(level, s, discount_stars) for s in range(_lowest(start, keep), end)
    ]
    tries = _climb_attempt_samples(
        start, end, destroy_stars, catch_stars, guard_stars, keep, n_sims
    )
    width = len(costs)
    return array(
        "d",
        (
            sum(n * c for n, c in zip(tries[at : at + width], costs))
            for at in range(0, len(tries), width)
        ),
    )


def _unfinished_samples(item: ClimbItem, lead: float, n_sims: int) -> list[float]:
    """n_sims 명이 end★ 에서 item.unfinished_meso 만큼만 써 봤을 때의 메소.

    못 올렸으면 나와 같은 처지라 내가 쓴 만큼이고, 그 안에 다음 별을 올렸으면 그때까지 쓴 메소에서 lead 를
    뺀다. 쓴 메소가 저마다 달라 저장하지 않는다. 결정적 시드라 같은 기록이면 같은 값이다.
    """
    start, goal, meso = item.end_star, item.end_star + 1, item.unfinished_meso
    rng = random.Random(start * 100 + goal)
    rows = [
        _prob_row(s, item.destroy_stars, item.catch_stars, item.guard_stars, item.keep)
        for s in range(goal)
    ]
    fallen = _fallen(item.keep)
    costs = [_item_cost(item.level, s, item.discount_stars) for s in range(goal)]
    log_stay = [math.log(stay) for _, stay, _ in rows]
    success = [up / (up + destroy) for up, _, destroy in rows]  # 유지가 아닐 때
    samples: list[float] = []
    for _ in range(n_sims):
        star, left = start, meso
        while star < goal:
            # 유지가 끝날 때까지의 시도 수를 한 번에 뽑는다(기하분포).
            tries = 1 + int(math.log(1.0 - rng.random()) / log_stay[star])
            left -= tries * costs[star]
            if left < -0.5:  # 다 썼다. 0.5는 할인 금액의 소수 오차
                samples.append(meso)
                break
            star = star + 1 if rng.random() < success[star] else fallen
        else:
            samples.append(meso - left - lead)
    return samples


def meso_luck_percentile(
    items: Sequence[ClimbItem | tuple], n_sims: int = DEFAULT_SIMS
) -> float | None:
    """실제 총 메소가 가능한 결과 분포에서 차지하는 행운 백분위 (0~100, 높을수록 운 좋음).

    items = [ClimbItem(level, 시작★, 최종★, 실지불, destroy_stars, discount_stars), ...]
    (레벨 매칭된 아이템; 4-튜플도 빈 마스크로 정규화). 각 아이템의 시작★→최종★ climb 분포를
    **강화 당시 이벤트 조건**(마스크)으로 시뮬해 '총 메소' 분포를 만들고, 실지불 총합이 그보다 비싼
    표본의 비율(mid-p)을 L 로 반환한다(ADR-0002·0016). 싸게 끝냈으면 L 큼=운 좋음, 비싸게
    썼으면(파괴 출혈 등) L 작음=운 나쁨. 정렬·표시는 손익(메소)과 일관된다.

    끝내지 못한 구간(unfinished_meso)은 내가 쓴 만큼까지만 견준다(#278). 그 안에 다음 별을 올린 표본은
    쓴 메소가 나와 같아도 운이 좋다(0.5). 그 구간뿐이면 값은 50 × (쓴 만큼 안에 못 올릴 확률)이다.
    여러 장비를 더할 때는 올린 장비가 크게 앞서는 만큼 못 올린 장비도 뒤져야 평균이 50 근처에 남는다. 올린
    표본이 다음 별의 기댓값 × (1 − 1/장비 수)만큼 더 앞선 것으로 센다. 장비 수에 따른 이 비율은 모의
    실험으로 골랐다(ADR-0016 개정). 매칭 아이템이 없으면 None.

    탈상관: 시뮬 분포는 (시작★,최종★,마스크)별로 캐시 공유한다(성능). 같은 구간 아이템(예: 방어구
    세트를 함께 강화)은 동일 표본열을 보므로, 그대로 인덱스 페어링하면 합 분포가 완전 상관 →
    분산이 √m배가 아닌 m배로 부풀어 운빨이 50%로 압축된다. 아이템마다 다른 오프셋으로 표본열을
    회전(_DECORR_STRIDE)해, 같은 k에서 서로 다른 독립 표본이 더해지도록 한다(합 분포 복원).
    """
    if not items:
        return None
    climbs = [ClimbItem(*it) for it in items]  # 4-튜플(무이벤트)도 빈 마스크로 정규화
    totals = [0.0] * n_sims
    actual_total = 0.0
    for idx, it in enumerate(climbs):
        offset = (idx * _DECORR_STRIDE) % n_sims  # 아이템별 고유 회전 → 독립 페어링
        parts: list[tuple[float, Sequence[float]]] = []
        if it.end_star > it.start_star:
            samples = _item_meso_samples(
                it.level,
                it.start_star,
                it.end_star,
                it.destroy_stars,
                it.discount_stars,
                it.catch_stars,
                it.guard_stars,
                it.keep,
                n_sims,
            )
            parts.append((it.actual_meso, samples))
        if it.unfinished_meso:
            ahead = expected_meso(
                it.level,
                it.end_star,
                it.end_star + 1,
                it.destroy_stars,
                it.discount_stars,
                it.catch_stars,
                it.guard_stars,
                it.keep,
            )
            lead = 0.5 + ahead * (1 - 1 / len(climbs))
            parts.append((it.unfinished_meso, _unfinished_samples(it, lead, n_sims)))
        for actual, samples in parts:
            actual_total += actual
            for k in range(n_sims):
                totals[k] += samples[(k + offset) % n_sims]

    greater = sum(1 for t in totals if t > actual_total)
    equal = sum(1 for t in totals if t == actual_total)
    return 100.0 * (greater + 0.5 * equal) / n_sims
