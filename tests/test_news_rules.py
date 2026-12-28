"""서버 소식 이벤트 판정 단위테스트 (ADR-0031, 작업지시서 §2·§9)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from maple_mate.news.rules import (
    Entry,
    Kind,
    PairState,
    days_until_overtake,
    detect,
    level_place,
    news_day,
)
from maple_mate.nexon.client import KST

DAY = date(2027, 1, 8)


def e(progress: float) -> Entry:
    return Entry(level=int(progress), progress=progress)


def run(prev, cur, pairs=None, today=DAY, level_from=999):
    return detect(
        {k: e(v) for k, v in prev.items()},
        {k: e(v) for k, v in cur.items()},
        pairs or {},
        today=today,
        level_from=level_from,
    )


def kinds(events):
    return [(ev.kind, ev.actor, ev.others) for ev in events]


AB = ("a", "b")


def test_a_news_day_changes_at_eight():
    def day(*args):
        return news_day(datetime(*args, tzinfo=KST))

    assert day(2027, 1, 8, 0, 45) == day(2027, 1, 8, 7, 59) == date(2027, 1, 7)
    assert day(2027, 1, 8, 8, 0) == day(2027, 1, 8, 23, 59) == date(2027, 1, 8)
    assert day(2027, 1, 1, 0, 45) == date(2026, 12, 31)


def test_first_check_only_seeds_state():
    events, pairs = run({}, {"a": 288.0, "b": 287.0})
    assert events == []
    assert pairs == {AB: PairState(leader="a", anchor=1.0)}


def test_newcomer_is_silent_even_when_ahead_of_everyone():
    events, pairs = run(
        {"a": 288.0, "b": 287.0},
        {"a": 288.0, "b": 287.0, "c": 295.0},
        {AB: PairState("a", 1.0)},
        level_from=285,
    )
    assert events == []
    # 이웃이 아닌 쌍도 선두는 기억하고, 기준 격차는 비워 둔다.
    assert pairs == {
        ("a", "c"): PairState(leader="c", anchor=7.0),
        ("b", "c"): PairState(leader="c", anchor=None),
    }


def test_overtake():
    events, pairs = run(
        {"a": 288.30, "b": 288.20},
        {"a": 288.30, "b": 288.34},
        {AB: PairState("a", 0.8)},
    )
    assert kinds(events) == [(Kind.OVERTAKE, "b", ("a",))]
    assert events[0].gap == 0.04
    assert pairs[AB] == PairState("b", 0.04, last_sent=DAY, flipped_on=DAY)


def test_tie_keeps_leader_then_overtake_counts():
    state = {AB: PairState("a", 0.1)}
    events, pairs = run({"a": 288.3, "b": 288.2}, {"a": 288.3, "b": 288.3}, state)
    assert events == [] and AB not in pairs
    events, _ = run({"a": 288.3, "b": 288.3}, {"a": 288.3, "b": 288.31}, state)
    assert kinds(events) == [(Kind.OVERTAKE, "b", ("a",))]


def test_drop_of_the_leader_is_not_an_overtake():
    # a 가 사망으로 내려가 순위가 바뀜 — b 는 가만히 있었다.
    events, pairs = run(
        {"a": 288.30, "b": 288.25},
        {"a": 288.20, "b": 288.25},
        {AB: PairState("a", 0.8)},
    )
    assert events == []
    assert pairs[AB].leader == "b" and pairs[AB].last_sent is None


def test_overtake_during_a_failed_check_is_reported_next_time():
    # a 조회가 실패한 회차에 b 가 앞질렀다 → 그 회차는 조용히, a 가 돌아오면 알린다.
    state = {AB: PairState("a", 0.8)}
    events, pairs = run({"a": 288.3, "b": 288.2}, {"b": 288.5}, state)
    assert events == [] and pairs == {}
    events, _ = run({"a": 288.3, "b": 288.5}, {"a": 288.3, "b": 288.5}, state)
    assert kinds(events) == [(Kind.OVERTAKE, "b", ("a",))]


def test_same_pair_once_a_day_but_leader_is_still_tracked():
    state = {AB: PairState("b", 0.04, last_sent=DAY, flipped_on=DAY)}
    events, pairs = run({"a": 288.30, "b": 288.34}, {"a": 288.40, "b": 288.34}, state)
    assert events == []
    assert pairs[AB].leader == "a"


def test_reclaim_within_a_week():
    state = {AB: PairState("b", 0.04, DAY, DAY)}
    later = DAY + timedelta(days=3)
    prev, cur = {"a": 288.45, "b": 288.46}, {"a": 288.52, "b": 288.46}
    events, _ = run(prev, cur, state, today=later)
    assert kinds(events) == [(Kind.RECLAIM, "a", ("b",))]
    assert events[0].days == 3
    events, _ = run(prev, cur, state, today=DAY + timedelta(days=8))
    assert kinds(events) == [(Kind.OVERTAKE, "a", ("b",))]


def test_passing_several_people_is_one_event():
    events, _ = run(
        {"a": 290.0, "b": 289.0, "c": 288.0},
        {"a": 290.0, "b": 289.0, "c": 291.0},
        {AB: PairState("a", 1.0), ("b", "c"): PairState("b", 1.0)},
    )
    assert kinds(events) == [(Kind.OVERTAKE, "c", ("a", "b"))]


def test_approach_at_half_of_the_anchor():
    state = {AB: PairState("a", 1.7)}
    prev = {"a": 287.91, "b": 287.00}
    events, _ = run(prev, {"a": 287.91, "b": 287.05}, state)
    assert events == []  # 0.86 > 0.85
    events, pairs = run(prev, {"a": 287.91, "b": 287.12}, state)
    assert kinds(events) == [(Kind.APPROACH, "b", ("a",))]
    assert (events[0].gap, events[0].previous_gap) == (0.79, 1.7)
    assert pairs[AB] == PairState("a", 0.79, last_sent=DAY)


def test_small_changes_are_ignored():
    # 절반 이하지만 변화가 0.3레벨 미만.
    events, _ = run(
        {"a": 288.5, "b": 288.1}, {"a": 288.5, "b": 288.3}, {AB: PairState("a", 0.4)}
    )
    assert events == []


def test_widen_needs_the_leader_to_grow():
    state = {AB: PairState("a", 1.0)}
    events, _ = run({"a": 289.4, "b": 288.0}, {"a": 289.5, "b": 288.0}, state)
    assert kinds(events) == [(Kind.WIDEN, "a", ("b",))]
    events, _ = run({"a": 289.4, "b": 288.0}, {"a": 289.4, "b": 287.8}, state)
    assert events == []


def test_gap_events_wait_until_tomorrow_when_already_sent_today():
    state = {AB: PairState("a", 1.0, last_sent=DAY)}
    prev, cur = {"a": 289.4, "b": 288.0}, {"a": 289.6, "b": 288.0}
    assert run(prev, cur, state) == ([], {})
    events, _ = run(prev, cur, state, today=DAY + timedelta(days=1))
    assert kinds(events) == [(Kind.WIDEN, "a", ("b",))]


def test_gap_events_only_between_neighbors():
    # a-c 사이에 b 가 있다 → a-c 의 격차 변화는 보지 않는다.
    events, _ = run(
        {"a": 295.0, "b": 290.0, "c": 280.0},
        {"a": 295.0, "b": 290.0, "c": 289.9},
        {("a", "c"): PairState("a", 15.0)},
    )
    assert events == []


def test_becoming_neighbors_resets_the_anchor():
    # 가운데 있던 c 가 앞으로 빠지며 a-b 가 이웃이 됐다 — 옛 기준으로 알리지 않는다.
    events, pairs = run(
        {"a": 290.0, "c": 289.0, "b": 288.0},
        {"a": 290.0, "c": 291.0, "b": 288.1},
        {AB: PairState("a", None), ("a", "c"): PairState("a", 1.0)},
    )
    assert kinds(events) == [(Kind.OVERTAKE, "c", ("a",))]
    assert pairs[AB].anchor == 1.9


def test_level_up_threshold_and_skips():
    def ups(before, after, level_from=285):
        events, _ = run({"a": before}, {"a": after}, level_from=level_from)
        return [ev.level for ev in events]

    assert ups(283.9, 284.1) == []
    assert ups(284.9, 285.1) == [285]
    assert ups(279.9, 280.0, level_from=280) == [280]
    assert ups(284.0, 288.5) == [288]  # 한 번에 여러 레벨 → 하나만
    assert ups(286.1, 286.9) == []


def test_events_are_sorted_by_priority():
    events, _ = run(
        {"a": 290.0, "b": 289.9, "c": 287.0, "d": 285.0},
        {"a": 290.0, "b": 290.1, "c": 287.0, "d": 286.2},
        {
            AB: PairState("a", 0.5),
            ("a", "c"): PairState("a", 3.0),
            ("c", "d"): PairState("c", 2.0),
        },
        level_from=285,
    )
    assert [ev.kind for ev in events] == [
        Kind.OVERTAKE,
        Kind.LEVEL_UP,
        Kind.LEVEL_UP,
        Kind.APPROACH,
    ]


def test_helpers():
    assert level_place([e(290.0), e(288.0), e(285.0)], 288) == 2
    assert days_until_overtake(0.79, 0.08) == 10
    assert days_until_overtake(0.01, 0.5) == 1
    assert days_until_overtake(0.5, 0.0) is None


class _Sim:
    """여러 회차를 이어서 돌린다. 값에 None 을 주면 그 회차 조회 실패."""

    def __init__(self, today=DAY, level_from=999) -> None:
        self.entries, self.pairs = {}, {}
        self.today, self.level_from = today, level_from

    def check(self, **values):
        cur = {k: e(v) for k, v in values.items() if v is not None}
        self.entries = {k: v for k, v in self.entries.items() if k in values}
        self.pairs = {k: v for k, v in self.pairs.items() if set(k) <= set(values)}
        events, changed = detect(
            self.entries, cur, self.pairs, today=self.today, level_from=self.level_from
        )
        self.entries.update(cur)
        self.pairs.update(changed)
        return kinds(events)


def test_a_drop_stays_silent_on_the_following_checks():
    sim = _Sim()
    sim.check(a=289.0, b=288.0)
    assert sim.check(a=288.4, b=288.0) == []  # 앞선 a 가 사망으로 하락
    assert sim.check(a=288.4, b=288.0) == []  # 아무도 움직이지 않은 다음 회차
    sim = _Sim()
    sim.check(a=289.0, b=288.0)
    assert sim.check(a=289.0, b=287.4) == []
    assert sim.check(a=289.0, b=287.4) == []


def test_someone_leaving_from_the_middle_resets_the_anchor():
    sim = _Sim()
    sim.check(a=290.0, b=287.0)
    sim.check(a=290.0, b=287.0, c=289.0)
    sim.check(a=290.0, b=288.6, c=289.6)
    assert sim.check(a=290.0, b=288.6) == []  # c 가 참여 취소
    assert sim.check(a=290.0, b=288.7) == []  # 옛 기준 3.0 으로 추격이 나오면 안 된다
    assert sim.pairs[AB].anchor == 1.4


def test_passing_someone_whose_check_failed_is_reported_later():
    sim = _Sim()
    sim.check(a=290.0, b=289.0, c=288.0)
    assert sim.check(a=None, b=289.0, c=291.0) == [(Kind.OVERTAKE, "c", ("b",))]
    assert sim.check(a=290.0, b=289.0, c=291.0) == [(Kind.OVERTAKE, "c", ("a",))]
