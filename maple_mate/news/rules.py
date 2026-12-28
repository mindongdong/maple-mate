"""서버 소식 이벤트 판정 (순수 — discord·DB·넥슨 비의존, ADR-0031).

직전 확인(prev)과 이번 확인(cur)의 경험치 진행도(레벨 + 레벨 내 %)를 비교해 이벤트를 만든다.
한 번의 `detect` 호출은 한 서버의 한 realm 이고, 순위는 그 참여자 안에서만 매긴다.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from enum import Enum
from itertools import pairwise

DAY_START_HOUR = 8  # 소식의 하루가 바뀌는 시각이자, 새벽을 쉬고 처음 확인하는 시각
# 이보다 작은 격차 변화는 무시한다(레벨).
MIN_CHANGE = 0.3
APPROACH_RATIO = 0.5  # 기준 격차의 절반 이하로 좁혀지면 추격
WIDEN_RATIO = 1.5  # 기준 격차의 1.5배 이상 벌어지면 벌리기
RECLAIM_DAYS = 7  # 추월당한 지 이 안에 되찾으면 '다시 역전'


def news_day(now: datetime) -> date:
    """소식의 하루. 08:00 전이면 전날이다. now 는 KST. '하루 N건'은 모두 이 날짜로 센다."""
    return (now - timedelta(hours=DAY_START_HOUR)).date()


class Kind(str, Enum):
    """이벤트 종류. 정의 순서 = 발송 우선순위(앞선 것이 카드가 된다)."""

    OVERTAKE = "overtake"
    RECLAIM = "reclaim"
    LEVEL_UP = "level_up"
    APPROACH = "approach"
    WIDEN = "widen"


PRIORITY = {kind: i for i, kind in enumerate(Kind)}


@dataclass(frozen=True)
class Entry:
    """참여 캐릭터 1개의 한 시점. progress = 레벨 + 레벨 내 %/100."""

    level: int
    progress: float


@dataclass(frozen=True)
class PairState:
    """두 캐릭터 사이의 기억. anchor = 이웃이 된 때 또는 마지막 소식 때의 격차.

    이웃이 아닌 동안은 anchor 가 None 이고, 다시 이웃이 되면 그때 격차로 새로 잡는다.
    """

    leader: str
    anchor: float | None
    last_sent: date | None = None
    flipped_on: date | None = None


@dataclass(frozen=True)
class Event:
    """소식 1건. actor = 주인공, others = 상대(앞지른 사람들·쫓기는 사람·뒤처진 사람)."""

    kind: Kind
    actor: str
    others: tuple[str, ...] = ()
    gap: float = 0.0
    previous_gap: float = 0.0
    days: int = 0  # RECLAIM: 빼앗긴 지 며칠
    level: int = 0  # LEVEL_UP


PairKey = tuple[str, str]


def pair_key(a: str, b: str) -> PairKey:
    return (a, b) if a < b else (b, a)


def ranking(
    values: Mapping[str, Entry], before: Mapping[str, Entry] | None = None
) -> list[str]:
    """진행도 내림차순 ocid. 동률이면 직전 순위를 유지한다."""
    before = before or {}

    def key(ocid: str) -> tuple[float, float, str]:
        old = before.get(ocid)
        return (-values[ocid].progress, -(old.progress if old else 0.0), ocid)

    return sorted(values, key=key)


def _gap(a: Entry, b: Entry) -> float:
    return round(abs(a.progress - b.progress), 4)


def detect(
    prev: Mapping[str, Entry],
    cur: Mapping[str, Entry],
    pairs: Mapping[PairKey, PairState],
    *,
    today: date,
    level_from: int,
) -> tuple[list[Event], dict[PairKey, PairState]]:
    """(이벤트, 바뀐·새 쌍 상태). prev 에만 있는 캐릭터는 이번 조회에 실패한 것으로 본다.

    - prev 에 없는 캐릭터(첫 확인)는 이벤트를 만들지 않고 상태만 생긴다.
    - 상대 값이 내려가서 생긴 변화는 이벤트로 보지 않는다(사망 페널티 등).
    - 추격·벌리기는 주인공의 값이 이번 확인에서 올랐을 때만이다.
    - 같은 두 사람의 소식은 하루 1건. 걸러진 추월도 선두 기록은 갱신한다.
    """
    roster = {**prev, **cur}  # 실패한 캐릭터도 순위 자리는 지킨다
    order = ranking(roster, prev)
    neighbors = {pair_key(a, b) for a, b in pairwise(order)}

    changed: dict[PairKey, PairState] = {}
    overtaken: dict[str, list[tuple[str, int | None]]] = {}
    events: list[Event] = []

    for i, ahead in enumerate(order):
        for behind in order[i + 1 :]:
            key = pair_key(ahead, behind)
            state = pairs.get(key)
            if ahead not in cur or behind not in cur:
                continue
            gap = _gap(cur[ahead], cur[behind])
            anchor = gap if key in neighbors else None
            if ahead not in prev or behind not in prev:
                changed[key] = PairState(leader=ahead, anchor=anchor)
                continue

            rose = {o: cur[o].progress > prev[o].progress for o in (ahead, behind)}
            fell = {o: cur[o].progress < prev[o].progress for o in (ahead, behind)}
            leader = (
                state.leader
                if state
                else ranking({o: prev[o] for o in (ahead, behind)})[0]
            )

            if leader != ahead and gap > 0:
                genuine = rose[ahead] or not fell[behind]
                sent_today = state is not None and state.last_sent == today
                if genuine and not sent_today:
                    since = (
                        (today - state.flipped_on).days
                        if state and state.flipped_on
                        else None
                    )
                    overtaken.setdefault(ahead, []).append((behind, since))
                changed[key] = PairState(
                    leader=ahead,
                    anchor=anchor,
                    last_sent=today
                    if genuine
                    else (state.last_sent if state else None),
                    flipped_on=today if genuine else None,
                )
                continue

            if state is None:
                changed[key] = PairState(leader=leader, anchor=anchor)
                continue
            if anchor is None or state.anchor is None:
                # 이웃에서 벗어났거나 새로 이웃이 됐다 → 기준을 지우거나 새로 잡는다.
                if state.anchor != anchor:
                    changed[key] = replace(state, anchor=anchor)
                continue
            if state.last_sent == today:
                continue

            kind: Kind | None = None
            if (
                gap <= state.anchor * APPROACH_RATIO
                and state.anchor - gap >= MIN_CHANGE
                and rose[behind]
            ):
                kind, actor, other = Kind.APPROACH, behind, ahead
            elif (
                gap >= state.anchor * WIDEN_RATIO
                and gap - state.anchor >= MIN_CHANGE
                and rose[ahead]
            ):
                kind, actor, other = Kind.WIDEN, ahead, behind
            if kind is not None:
                events.append(
                    Event(kind, actor, (other,), gap=gap, previous_gap=state.anchor)
                )
                changed[key] = replace(state, anchor=gap, last_sent=today)

    for actor, passed in overtaken.items():
        others = tuple(other for other, _ in passed)
        since = passed[0][1]
        reclaim = len(passed) == 1 and since is not None and 1 <= since <= RECLAIM_DAYS
        events.append(
            Event(
                Kind.RECLAIM if reclaim else Kind.OVERTAKE,
                actor,
                others,
                gap=_gap(cur[actor], cur[others[0]]),
                days=since if reclaim and since else 0,
            )
        )

    events += [
        Event(Kind.LEVEL_UP, ocid, level=cur[ocid].level)
        for ocid in order
        if ocid in cur
        and ocid in prev
        and cur[ocid].level > prev[ocid].level
        and cur[ocid].level >= level_from
    ]
    events.sort(key=lambda e: PRIORITY[e.kind])
    return events, changed


def level_place(values: Collection[Entry], level: int) -> int:
    """그 레벨에 도달한 참여자 수 = 방금 달성한 사람이 몇 번째인지."""
    return sum(1 for e in values if e.level >= level)


def days_until_overtake(gap: float, closing_per_day: float) -> int | None:
    """지금 속도로 뒤집히기까지 며칠(올림). 좁혀지지 않으면 None."""
    if closing_per_day <= 0:
        return None
    days = gap / closing_per_day
    return max(1, int(-(-days // 1)))
