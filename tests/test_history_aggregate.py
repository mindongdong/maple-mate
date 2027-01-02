"""캐릭터 필터·결과 파싱·아이템별 집계(시작/최종★·matched/total) 단위테스트."""

from __future__ import annotations

import random
from datetime import datetime, timedelta

import pytest

from maple_mate.history import service
from maple_mate.history.expected_cost import expected_meso
from maple_mate.history.service import (
    StarforceAttempt,
    _majority,
    aggregate_starforce,
    parse_attempts,
)
from maple_mate.history.starforce_data import cost

from .starforce_helpers import AFTER, BEFORE, player, record


def _record(name: str, before: int, after: int, result: str, when: str) -> dict:
    return {
        "character_name": name,
        "before_starforce_count": before,
        "after_starforce_count": after,
        "item_upgrade_result": result,
        "target_item": "하이네스 워리어헬름",
        "date_create": when,
    }


# ── parse_attempts: 계정 전체(닉 필터 없음) + 결과 파싱 ─────────────────────


def test_parse_attempts_returns_all_with_character_name() -> None:
    # 계정 전체화 — 닉 필터 없이 전 캐릭터 반환, character_name 보존(집계 그룹 키).
    records = [
        _record("단풍이", 19, 19, "실패(유지)", "2026-05-31T17:46:44+09:00"),
        _record("부캐", 10, 11, "성공", "2026-05-31T18:00:00+09:00"),
    ]
    attempts = parse_attempts(records)
    assert len(attempts) == 2
    assert {a.character_name for a in attempts} == {"단풍이", "부캐"}


def test_parse_attempts_keeps_result_suffix_variants() -> None:
    records = [
        _record("단풍이", 19, 19, "실패(유지)", "2026-05-31T17:00:00+09:00"),
        _record("단풍이", 22, 12, "파괴", "2026-05-31T17:01:00+09:00"),
        _record("단풍이", 12, 11, "실패(하락)", "2026-05-31T17:02:00+09:00"),
        _record("단풍이", 11, 12, "성공", "2026-05-31T17:03:00+09:00"),
    ]
    results = [a.result for a in parse_attempts(records)]
    assert results == ["실패(유지)", "파괴", "실패(하락)", "성공"]


def test_parse_attempts_preserves_all_characters() -> None:
    records = [_record("다른캐릭", 0, 1, "성공", "2026-05-31T17:00:00+09:00")]
    attempts = parse_attempts(records)
    assert len(attempts) == 1
    assert attempts[0].character_name == "다른캐릭"


def test_parse_attempts_parses_event_flags_in_range() -> None:
    # 파괴감소·할인이 별 객체로 분리되며, 이 시도의 before_star 가 범위에 들면 적용(ADR-0016).
    rec = _record("단풍이", 17, 18, "성공", "2026-05-31T17:00:00+09:00")
    rec["starforce_event_list"] = [
        {
            "destroy_decrease_rate": "30",
            "starforce_event_range": "15,16,17,18,19,20,21",
        },
        {"cost_discount_rate": "30", "starforce_event_range": "0~29"},
    ]
    a = parse_attempts([rec])[0]
    assert a.destroy_reduced is True  # 17 ∈ 15~21
    assert a.cost_discount is True  # 17 ∈ 0~29


def test_parse_attempts_event_out_of_range_not_applied() -> None:
    rec = _record("단풍이", 22, 23, "성공", "2026-05-31T17:00:00+09:00")
    rec["starforce_event_list"] = [
        {
            "destroy_decrease_rate": "30",
            "starforce_event_range": "15,16,17,18,19,20,21",
        },
    ]
    a = parse_attempts([rec])[0]
    assert a.destroy_reduced is False  # 22 ∉ 15~21


def test_parse_attempts_guards_non_list_event_list() -> None:
    # 빈 배열·null·비배열 모두 미적용으로 폴백(실측 가드).
    for bad in ([], None, "이상값", 0):
        rec = _record("단풍이", 17, 18, "성공", "2026-05-31T17:00:00+09:00")
        rec["starforce_event_list"] = bad
        a = parse_attempts([rec])[0]
        assert a.destroy_reduced is False and a.cost_discount is False


# ── aggregate_starforce: 시작/최종★ · matched/total · 운지수 ────────────────


def _attempt(item: str, before: int, after: int, when: str) -> StarforceAttempt:
    """2026-03-19 개편 전이면 기본 확률로 센다."""
    result = "성공" if after > before else "파괴" if after < before else "실패(유지)"
    return StarforceAttempt(item, before, after, result, when)


def test_aggregate_groups_same_item_by_character() -> None:
    # 계정 전체화: 동명 장비라도 캐릭터가 다르면 별도 그룹 — 시작/최종★ 병합 안 됨(버그 차단).
    attempts = [
        StarforceAttempt(
            target_item="재사용장비",
            before_star=11,
            after_star=12,
            result="성공",
            date_create="2026-02-01T10:00:00+09:00",
            character_name="본캐",
        ),
        StarforceAttempt(
            target_item="재사용장비",
            before_star=13,
            after_star=14,
            result="성공",
            date_create="2026-02-01T11:00:00+09:00",
            character_name="부캐",
        ),
    ]
    summary = aggregate_starforce(attempts, lambda item: 200)
    # 그룹이 합쳐지면 시작11→최종14(과대). 캐릭터별 분리면 (11→12)+(13→14).
    assert summary.expected == pytest.approx(
        expected_meso(200, 11, 12) + expected_meso(200, 13, 14)
    )
    assert summary.matched_count == 2


def test_aggregate_start_and_final_star() -> None:
    attempts = [
        _attempt("itemA", 11, 12, "2026-02-01T10:00:00+09:00"),
        _attempt("itemA", 12, 13, "2026-02-01T11:00:00+09:00"),
    ]
    summary = aggregate_starforce(
        attempts, lambda item: 200 if item == "itemA" else None
    )
    # 시작★=11, 최종★=13 → expected = 누적 11→13.
    assert summary.expected == pytest.approx(expected_meso(200, 11, 13))
    # 총 사용 메소 = cost(200,11)+cost(200,12).
    assert summary.total_meso == 20_891_500 + 38_048_200
    assert summary.matched_count == 2
    assert summary.total_count == 2
    assert summary.unmatched_items == ()
    # 2시도로 2★ 도달(최소 비용) → 메소 운빨은 평균(50) 이상.
    assert summary.luck_score is not None and summary.luck_score > 50


def test_aggregate_start_star_is_earliest_chronologically() -> None:
    # 입력 순서가 뒤섞여 있어도 시작★ = 가장 이른 시각의 before_star.
    attempts = [
        _attempt("itemA", 16, 17, "2026-02-03T10:00:00+09:00"),
        _attempt("itemA", 14, 15, "2026-02-01T10:00:00+09:00"),  # 가장 이른
        _attempt("itemA", 15, 16, "2026-02-02T10:00:00+09:00"),
    ]
    summary = aggregate_starforce(attempts, lambda item: 200)
    # 시작★=14, 최종★=17.
    assert summary.expected == pytest.approx(expected_meso(200, 14, 17))


def test_aggregate_final_star_is_max_after_ignoring_destruction_dip() -> None:
    # 파괴로 after 가 12로 떨어져도 최종★ = 기간 내 최고 after.
    attempts = [
        _attempt("itemA", 17, 18, "2026-02-01T10:00:00+09:00"),
        _attempt("itemA", 18, 12, "2026-02-01T11:00:00+09:00"),  # 파괴
    ]
    summary = aggregate_starforce(attempts, lambda item: 200)
    assert summary.expected == pytest.approx(expected_meso(200, 17, 18))


def test_aggregate_unmatched_item_excluded_but_counted_in_total() -> None:
    attempts = [
        _attempt("matched", 11, 12, "2026-02-01T10:00:00+09:00"),
        _attempt("unknown", 11, 12, "2026-02-01T10:00:00+09:00"),
        _attempt("unknown", 12, 13, "2026-02-01T11:00:00+09:00"),
    ]
    summary = aggregate_starforce(
        attempts, lambda item: 200 if item == "matched" else None
    )
    assert summary.matched_count == 1
    assert summary.total_count == 3
    assert summary.unmatched_items == ("unknown",)


def test_aggregate_all_unmatched_has_no_meso_and_no_luck() -> None:
    # 메소 운빨은 레벨 매칭 아이템 기반 → 전부 미매칭이면 None(메소도 0).
    attempts = [_attempt("unknown", 11, 12, "2026-02-01T10:00:00+09:00")]
    summary = aggregate_starforce(attempts, lambda item: None)
    assert summary.total_meso == 0
    assert summary.expected == 0.0
    assert summary.matched_count == 0
    assert summary.unmatched_items == ("unknown",)
    assert summary.luck_score is None  # 매칭 아이템 0 → 메소 운빨 산출 불가


def test_aggregate_excludes_listed_items() -> None:
    # 명시적 제외 장비(슈피겔만의 평범한 목걸이)는 집계·분모·제보에서 통째로 빠진다(미상과 구분).
    attempts = [
        _attempt("matched", 11, 12, "2026-02-01T10:00:00+09:00"),
        _attempt("슈피겔만의 평범한 목걸이", 11, 12, "2026-02-01T11:00:00+09:00"),
    ]
    summary = aggregate_starforce(
        attempts, lambda item: 200 if item == "matched" else None
    )
    assert summary.matched_count == 1
    assert summary.total_count == 1  # 제외분은 분모에서도 빠짐(2가 아님)
    assert summary.unmatched_items == ()  # 미상으로 제보되지 않음


def test_aggregate_excludes_below_min_level() -> None:
    # 100 미만 레벨 장비는 집계에서 통째로 제외(분모·제보 포함).
    attempts = [
        _attempt("matched", 11, 12, "2026-02-01T10:00:00+09:00"),
        _attempt("저레벨", 11, 12, "2026-02-01T11:00:00+09:00"),
    ]
    summary = aggregate_starforce(
        attempts, lambda item: 200 if item == "matched" else 80
    )
    assert summary.matched_count == 1
    assert summary.total_count == 1
    assert summary.unmatched_items == ()


def test_aggregate_level_100_is_included() -> None:
    # 경계: 정확히 100 레벨은 포함(미만이 아님).
    attempts = [_attempt("백제장비", 11, 12, "2026-02-01T10:00:00+09:00")]
    summary = aggregate_starforce(attempts, lambda item: 100)
    assert summary.matched_count == 1
    assert summary.total_count == 1


def test_aggregate_luck_uses_matched_items_only() -> None:
    # 운빨·메소 모두 레벨 매칭 아이템만 — 미매칭 아이템은 양쪽에서 제외(손익과 동일 기준).
    matched_only = [_attempt("matched", 11, 13, "2026-02-01T10:00:00+09:00")]
    with_unmatched = matched_only + [
        _attempt("unknown", 14, 14, "2026-02-01T11:00:00+09:00"),
    ]
    lv = lambda item: 200 if item == "matched" else None  # noqa: E731
    s1 = aggregate_starforce(matched_only, lv)
    s2 = aggregate_starforce(with_unmatched, lv)
    # 미매칭을 추가해도 운빨은 동일(매칭 아이템만 반영). total_count만 증가.
    assert s1.luck_score == s2.luck_score
    assert s2.matched_count == 1 and s2.total_count == 2
    assert s2.unmatched_items == ("unknown",)


# ── 끝낸 구간과 끝내지 못한 구간 (#278) ────────────────────────────────────


def _luck(*stars: int, level: int = 200) -> float:
    """한 장비가 stars 순서로 오르내린 기록의 운."""
    attempts = [
        _attempt("itemA", before, after, f"2026-02-01T10:{at:02d}:00+09:00")
        for at, (before, after) in enumerate(zip(stars, stars[1:]))
    ]
    luck = aggregate_starforce(attempts[::-1], lambda item: level).luck_score
    assert luck is not None
    return luck


def test_failures_after_the_best_star_are_worse_but_not_the_worst() -> None:
    once = _luck(17, 18)
    more = [_luck(17, *[18] * n) for n in (2, 6, 21)]  # 18성에서 1, 5, 20번 실패
    assert [once, *more] == sorted([once, *more], reverse=True)
    assert once > more[0] and more[-1] > 1


def test_climbing_back_after_a_destroy_costs_luck_little_by_little() -> None:
    back = [22, 22, 12, 13, 14, 14, 15, 16, 16, 17, 17, 17, 18, 18, 18, 18]
    scores = [_luck(*back[:n]) for n in (3, 8, 12, 16)]
    assert scores == sorted(set(scores), reverse=True)
    assert scores[-1] > 1


@pytest.mark.parametrize(
    ("stars", "climb", "finished"),
    [
        ([(17, 18)], (17, 18), 1),
        ([(17, 17)], (17, 17), 0),
        ([(17, 12)], (17, 17), 0),
        ([(17, 18), (18, 18)], (17, 18), 1),
        # 파괴된 뒤 시작 별로 돌아와도 끝낸 구간이 아니다.
        ([(13, 12), (12, 13)], (13, 13), 0),
        # 최고 별에 두 번 닿으면 처음까지가 끝낸 구간이다.
        ([(17, 18), (18, 12), *((s, s + 1) for s in range(12, 18))], (17, 18), 1),
        ([(29, 30)], (29, 30), 1),
    ],
)
def test_climbs_are_split_at_the_first_best_star(
    monkeypatch, stars, climb, finished
) -> None:
    """climb 은 끝낸 구간의 시작 별과 최고 별, finished 는 거기에 든 시도 수다."""
    seen: list = []
    monkeypatch.setattr(service, "meso_luck_percentile", seen.extend)
    attempts = [
        _attempt("itemA", before, after, f"2026-02-01T10:{at:02d}:00+09:00")
        for at, (before, after) in enumerate(stars)
    ]
    aggregate_starforce(attempts, lambda item: 200)
    [item] = seen
    paid = [cost(200, before) for before, _ in stars]
    assert (item.start_star, item.end_star) == climb
    assert item.actual_meso == sum(paid[:finished])
    assert item.unfinished_meso == sum(paid[finished:])


# ── 10성 필터 · 이벤트 마스크 · 실지불 (ADR-0016) ──────────────────────────


def test_aggregate_excludes_below_10_star() -> None:
    # 10성 미만 시도는 통째로 제외, 10→11(before=10)부터 집계. 경계: 9→10 제외 / 10→11 포함.
    attempts = [
        _attempt("itemA", 8, 9, "2026-02-01T10:00:00+09:00"),  # before 8 <10 제외
        _attempt(
            "itemA", 9, 10, "2026-02-01T11:00:00+09:00"
        ),  # before 9 <10 제외(9→10)
        _attempt("itemA", 10, 11, "2026-02-01T12:00:00+09:00"),  # before 10 포함(10→11)
        _attempt("itemA", 11, 12, "2026-02-01T13:00:00+09:00"),  # 포함
    ]
    summary = aggregate_starforce(attempts, lambda item: 200)
    assert summary.matched_count == 2  # 10→11, 11→12
    assert summary.total_count == 2
    # 시작★=10(필터 후 첫·가장 이른), 최종★=12.
    assert summary.expected == pytest.approx(expected_meso(200, 10, 12))


def test_aggregate_all_below_10_star_is_empty() -> None:
    # 저성만 강화(9→10 포함) → 집계 대상 0(기록없음 분기는 커맨드 계층에서 처리).
    attempts = [
        _attempt("itemA", 0, 1, "2026-02-01T10:00:00+09:00"),
        _attempt("itemA", 9, 10, "2026-02-01T11:00:00+09:00"),  # 9→10 도 제외
    ]
    summary = aggregate_starforce(attempts, lambda item: 200)
    assert summary.matched_count == 0 and summary.total_count == 0
    assert summary.total_meso == 0
    assert summary.luck_score is None


def test_aggregate_unmatched_only_includes_10_star_items() -> None:
    # 10성 미만 미상은 필터로 진입 차단, 10성+ 미상만 unmatched 에 담긴다(시드 보강 신호).
    attempts = [
        _attempt(
            "저성미상", 0, 1, "2026-02-01T10:00:00+09:00"
        ),  # <10 → 미상 제보 안 됨
        _attempt("고성미상", 15, 16, "2026-02-01T11:00:00+09:00"),  # 10+ 미상 → 제보
    ]
    summary = aggregate_starforce(attempts, lambda item: None)
    assert summary.unmatched_items == ("고성미상",)
    assert summary.total_count == 1  # 저성미상은 분모에서도 빠짐


def test_aggregate_discount_reduces_total_meso() -> None:
    # 할인 시도의 실지불은 정가의 0.7배(ADR-0016 실지불).
    full = StarforceAttempt("itemA", 11, 12, "성공", "2026-02-01T10:00:00+09:00")
    disc = StarforceAttempt(
        "itemA", 11, 12, "성공", "2026-02-01T10:00:00+09:00", cost_discount=True
    )
    s_full = aggregate_starforce([full], lambda item: 200)
    s_disc = aggregate_starforce([disc], lambda item: 200)
    assert s_disc.total_meso == round(s_full.total_meso * 0.7)


def test_event_masks_majority_and_tie() -> None:
    # 성수별 과반 투표: 17성 2/3 과반→포함, 18성 1/2 동률→포함(보수적), 19성 0/2→제외.
    def at(before: int, *, destroy: bool = False) -> StarforceAttempt:
        return StarforceAttempt(
            "x",
            before,
            before + 1,
            "성공",
            "2026-02-01T10:00:00+09:00",
            destroy_reduced=destroy,
        )

    attempts = [
        at(17, destroy=True),
        at(17, destroy=True),
        at(17, destroy=False),
        at(18, destroy=True),
        at(18, destroy=False),
        at(19, destroy=False),
        at(19, destroy=False),
    ]
    destroy_stars = _majority(attempts, lambda a: a.destroy_reduced)
    assert destroy_stars == frozenset({17, 18})  # 17 과반, 18 동률→True
    assert 19 not in destroy_stars
    assert _majority(attempts, lambda a: a.cost_discount) == frozenset()


def test_parse_attempts_excludes_special_currency_and_voucher_records() -> None:
    # upgrade_item = "사용 주문서 및 특수 재화 명"(넥슨 9/17 — 펄스 인핸서 추가). 빈 값만 메소 강화다.
    # 강화권(실측 '메멘토 방어구 스타포스 18성 강화권 (200제)' 0→18)·펄스 인핸서 기록은 메소를
    # 쓰지 않아 비용·운빨 집계에서 뺀다(넣으면 메소 강화로 오인돼 비용·이벤트 보정이 부풀려짐).
    meso = _record("단풍이", 17, 18, "성공", "2026-09-21T10:00:00+09:00")
    voucher = {
        **_record("단풍이", 0, 18, "성공", "2026-09-21T10:01:00+09:00"),
        "upgrade_item": "메멘토 방어구 스타포스 18성 강화권 (200제)",
    }
    pulse = {
        **_record("단풍이", 12, 13, "성공", "2026-09-21T10:02:00+09:00"),
        "upgrade_item": "펄스 인핸서",
    }
    attempts = parse_attempts([{**meso, "upgrade_item": ""}, voucher, pulse])
    assert [(a.before_star, a.after_star) for a in attempts] == [(17, 18)]


def test_parse_attempts_keeps_meso_records_with_null_upgrade_item() -> None:
    # upgrade_item null·빈 문자열·키 없음은 모두 메소 강화로 유지(과잉 제외 방지).
    base = _record("단풍이", 17, 18, "성공", "2026-09-21T10:00:00+09:00")
    attempts = parse_attempts(
        [{**base, "upgrade_item": None}, {**base, "upgrade_item": ""}, base]
    )
    assert len(attempts) == 3


# ── 장비 묶음과 그때의 조건 (#400) ─────────────────────────────────────────

FAIL, DESTROY = "실패(유지)", "파괴"


def _items(monkeypatch, records: list[dict]) -> list:
    """기록이 나뉜 장비 묶음들. records 의 차례가 시간 순서다."""
    seen: list = []
    monkeypatch.setattr(service, "meso_luck_percentile", seen.extend)
    when = datetime(2026, 1, 1)
    for at, one in enumerate(records):
        second = (when + timedelta(seconds=at)).time().isoformat()
        one["date_create"] = f"{one['date_create'][:10]}T{second}+09:00"
    aggregate_starforce(parse_attempts(records[::-1]), lambda item: 200)
    return seen


def _stars(items: list) -> list[tuple[int, int]]:
    return sorted((item.start_star, item.end_star) for item in items)


def _run(*steps: int | tuple[int, str], day: str = AFTER) -> list[dict]:
    """별만 적으면 성공, (별, 결과)면 그 결과다."""
    pairs = [step if isinstance(step, tuple) else (step, "성공") for step in steps]
    return [record(star, result, day=day) for star, result in pairs]


def test_two_of_the_same_name_are_two_items_in_any_order(monkeypatch) -> None:
    one = _run(15, (16, FAIL), 16, 17)
    two = _run(10, 11, (12, FAIL), 12, 13)
    mixed = [step for pair in zip(one, two) for step in pair] + two[4:]
    orders = [_items(monkeypatch, [*made]) for made in (one + two, two + one, mixed)]
    for items in orders:
        assert _stars(items) == [(10, 14), (15, 18)]
        assert sorted(items) == sorted(orders[0])


def test_a_jump_starts_a_new_item(monkeypatch) -> None:
    """강화권이나 전승으로 별이 건너뛰었다."""
    assert _stars(_items(monkeypatch, _run(10, 11, 17, 18))) == [(10, 12), (17, 19)]


@pytest.mark.parametrize(
    ("day", "broken", "then", "groups"),
    [
        (AFTER, 17, 17, 1),
        (AFTER, 17, 12, 1),
        (AFTER, 17, 15, 2),
        (AFTER, 24, 22, 1),  # 23성 이상은 22성으로 복구한다
        (AFTER, 24, 24, 2),
        (BEFORE, 17, 12, 1),
        (BEFORE, 17, 17, 2),
    ],
)
def test_a_destroyed_item_goes_on_from_the_restored_star(
    monkeypatch, day, broken, then, groups
) -> None:
    records = _run((broken, DESTROY), (then, FAIL), day=day)
    assert len(_items(monkeypatch, records)) == groups


def test_an_attempt_joins_the_latest_of_the_items_that_fit(monkeypatch) -> None:
    items = _items(monkeypatch, _run(16, 16, (17, FAIL)))  # 17성이 된 것이 둘이다
    assert _stars(items) == [(16, 17), (16, 17)]
    assert [item.unfinished_meso for item in items] == [0, cost(200, 17)]


def test_the_star_after_a_destroy_is_not_used(monkeypatch) -> None:
    """넥슨은 파괴된 기록의 after 에 직전 별을 적는다. 다른 값이어도 결과가 같다."""
    items = []
    for after in (17, 12, 0, 25):
        records = _run(16, (17, DESTROY), 17)
        records[1]["after_starforce_count"] = after
        items.append(_items(monkeypatch, records))
    assert all(made == items[0] for made in items)
    assert _stars(items[0]) == [(16, 18)]


def test_the_bonus_is_always_on_since_the_revision(monkeypatch) -> None:
    """전에는 스타캐치를 맞힌 시도만이다. 별마다 과반이고 동률이면 맞힌 쪽으로 센다."""
    caught = {"starcatch_result": "지어낸 성공 글자"}
    old = [
        record(15, FAIL, day="2026-03-18"),
        record(15, day="2026-03-18", **caught),
        record(16, FAIL, day="2026-03-18"),
        record(16, day="2026-03-18", starcatch_result=None),
    ]
    [item] = _items(monkeypatch, old)
    assert item.catch_stars == {15}
    [item] = _items(monkeypatch, [record(15, FAIL, day="2026-03-19"), record(15)])
    assert 15 in item.catch_stars


def test_safeguarded_stars_keep_their_price(monkeypatch) -> None:
    guard = {"destroy_defence": "파괴 방지 적용"}
    records = [record(16, FAIL, **guard), record(16, **guard), record(17)]
    [item] = _items(monkeypatch, records)
    assert item.guard_stars == {16}
    assert item.actual_meso == 2 * cost(200, 16) + cost(200, 17)


@pytest.mark.parametrize(
    ("records", "keep"),
    [
        (_run((17, DESTROY), 17), True),
        (_run((17, DESTROY), 12), False),
        (_run((17, DESTROY), (17, DESTROY), (12, FAIL)), True),  # 동률이면 유지
        (_run((24, DESTROY), 22), True),
        (_run((17, FAIL)), True),  # 파괴를 본 적이 없다
        (_run((17, FAIL), day=BEFORE), False),
    ],
)
def test_how_the_destroyed_item_was_restored(monkeypatch, records, keep) -> None:
    [item] = _items(monkeypatch, [*records])
    assert item.keep is keep


def test_an_item_that_never_broke_follows_the_others(monkeypatch) -> None:
    broke = [*_run((18, DESTROY), 12), *_run((19, DESTROY), 12)]
    for one in broke:
        one["target_item"] = "부서진 장비"
    kept = [record(20, DESTROY, item="유지"), record(20, item="유지")]
    fine = [record(17, item="멀쩡한 장비")]
    old = [record(17, item="개편 전 장비", day=BEFORE)]
    items = _items(monkeypatch, [*old, *broke, *kept, *fine])
    assert [(i.start_star, i.keep) for i in items] == [
        (17, False),
        (18, False),
        (19, False),
        (20, True),
        (17, False),
    ]


def test_superior_gear_and_unknown_results_are_left_out() -> None:
    plain = _run(17, (18, FAIL))
    odd = [
        record(10, item="슈페리얼", superior_item_flag="슈페리얼 장비 해당"),
        record(18, "복구"),
    ]
    alone, both = (
        aggregate_starforce(parse_attempts(records), lambda item: 200)
        for records in (plain, plain + odd)
    )
    assert both == alone and both.matched_count == 2


def test_an_unknown_level_is_reported_once_for_each_name() -> None:
    records = _run(10, 15, 20)
    summary = aggregate_starforce(parse_attempts(records), lambda item: None)
    assert summary.unmatched_items == ("지어낸 모자",)


@pytest.mark.parametrize(
    ("seed", "goals", "names", "score"),
    [
        (1, (17, 18), 1, 18.08),
        (1, (17, 18), 4, 41.34),
        (2, (17, 18), 1, 1.9),
        (3, (17, 20, 22), 4, 44.72),
        (4, (19, 22), 1, 30.52),
        (4, (19, 22), 4, 51.82),
        (5, (23,), 1, 45.78),
    ],
)
def test_old_records_keep_their_values(seed, goals, names, score) -> None:
    """이름이 모두 다르고 개편 전이며 스타캐치를 놓친 기록은 #400 전과 값이 같다."""
    records = player(random.Random(seed), goals, names=names, day=BEFORE)
    summary = aggregate_starforce(parse_attempts(records), lambda item: 200)
    assert summary.luck_score == pytest.approx(score)


def test_an_unfinished_old_climb_keeps_its_value() -> None:
    steps = [(18, FAIL)] * 4
    for records, score in (
        (_run(*[(17, FAIL)] * 6, day=BEFORE), 23.53),
        (_run(17, *steps, day=BEFORE), 76.7),
    ):
        for at, one in enumerate(records):
            one["date_create"] = f"{BEFORE}T00:00:{at:02d}+09:00"
        summary = aggregate_starforce(parse_attempts(records), lambda item: 200)
        assert summary.luck_score == pytest.approx(score)


# 사람마다 20개 안팎의 장비를 목표까지 올렸다. 값이 맞으면 평균이 50이다.
LOW, HIGH = (17, 18), (17, 18, 19, 20, 21, 22)


def _before_and_after(rng: random.Random) -> list[dict]:
    old = player(rng, LOW, names=10, day=BEFORE, catch=0.7)
    return old + player(rng, LOW, names=10, keep=True, prefix="새 ")


@pytest.mark.slow
@pytest.mark.parametrize(
    "make",
    [
        pytest.param(
            lambda rng: player(rng, HIGH, names=10, copies=2, mix=True, day=BEFORE),
            id="같은 이름 둘을 번갈아",
        ),
        pytest.param(
            lambda rng: player(rng, LOW, day=BEFORE, catch=0.7),
            id="개편 전, 스타캐치 70%",
        ),
        pytest.param(lambda rng: player(rng, HIGH), id="개편 뒤, 12성으로 복구"),
        pytest.param(
            lambda rng: player(rng, LOW, keep=True, guard=1.0),
            id="개편 뒤, 별을 유지해 복구, 파괴 방지",
        ),
        pytest.param(_before_and_after, id="개편 전과 뒤가 함께"),
    ],
)
def test_everyone_averages_fifty(make) -> None:
    """씨앗이 정해져 있어 값이 늘 같다."""
    scores = [
        aggregate_starforce(
            parse_attempts(make(random.Random(1000 + seed))), lambda item: 200
        ).luck_score
        for seed in range(120)
    ]
    average = sum(scores) / len(scores)
    print(f"평균 {average:.1f}")
    assert 40 < average < 60
