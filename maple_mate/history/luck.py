"""한 사람의 최근 1년 강화 요약 (#117, #400) — `/비교` 강화 운 분야의 값.

스타포스의 운과 강화 횟수만 낸다. 쓴 메소는 PC방·MVP 할인을 알 수 없어 내지 않는다. 지난 기록은 화면을 열 때
받지 않고 `compare/warm.py` 의 잡이 `fill` 로 미리 받는다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import date, datetime, time
from typing import NamedTuple

from ..dependencies import Deps
from ..error_log import service as error_log
from ..nexon.errors import NexonAPIError
from .equipment_level import (
    EXCLUDED_ITEMS,
    fetch_equipped_levels,
    learn_equipment_levels,
    load_learned_levels,
    match_level,
)
from .service import (
    KST,
    MIN_AGGREGATE_STAR,
    HistoryTarget,
    aggregate_starforce,
    fetch_starforce_records,
    resolve_period,
    stored_attempts,
    stored_days,
)

log = logging.getLogger(__name__)

# 이보다 적으면 순위에 세우지 않는다. 3번까지는 절반 넘게 같은 숫자를 받기도 한다(ADR-0016).
MIN_TRIES = 5

# 1년에서 이만큼까지 비어 있으면 값을 낼 때 받는다. 오늘, 자정 직후의 어제, 봇이 쉰 날이다.
GAPS_AT_ONCE = 7
# 미리 받기가 한 사람의 개인 키로 하루에 받는 날짜 수. 하루 1,000번 가운데 소식과 스케줄러의 몫을 남긴다.
FILL_PER_DAY = 200
_FILL_STEP = 20  # 이만큼마다 아직 받아도 되는지 다시 본다

# 1년 치를 읽고 계산하는 것은 한 번에 두 사람까지. 스무 명을 한꺼번에 읽으면 메모리가 200MB 쯤 튄다.
_turn = asyncio.Semaphore(2)


class StillFilling(Exception):
    """지난 1년의 기록을 아직 다 받지 못했다."""


class Summary(NamedTuple):
    top: int  # 화면에 적는 `상위 N%`. 0 은 `1% 미만`, 100 은 `99% 초과`
    tries: int  # 운을 낸 시도 수. 10성 이상이고 장비 레벨을 아는 것만 센다
    wins: int  # 그 가운데 별이 오른 수


async def summarize(deps: Deps, target: HistoryTarget, now: datetime) -> Summary | None:
    """계정 전체를 합친다. 10성 이상 강화가 없으면 None. target.ocid 는 장비를 볼 캐릭터.

    지난 기록을 다 받지 못했으면 넥슨을 부르지 않고 StillFilling.
    """
    dates = _year(now)
    stored = await stored_days(deps, target, dates, now)
    gaps = [day for day in dates if day not in stored]
    if len(gaps) > GAPS_AT_ONCE:
        raise StillFilling
    await fetch_starforce_records(deps, target, gaps, now=now)
    async with _turn:
        records = await stored_attempts(deps, target, dates, now)
        attempts = [a for a in records if a.before_star >= MIN_AGGREGATE_STAR]
        if not attempts:
            return None
        items = {a.target_item for a in attempts} - EXCLUDED_ITEMS
        levels = await _levels(deps, target, items)
        luck = await asyncio.to_thread(
            aggregate_starforce, attempts, lambda item: match_level(item, levels)
        )
    for item in luck.unmatched_items:  # 레벨 표를 채울 수 있게 알린다
        await error_log.record(
            deps.session_factory,
            error_type="unmatched_equipment",
            command="비교",
            guild_id=target.guild_id,
            discord_user_id=target.discord_user_id,
            target_ocid=target.ocid,
            detail=item[:500],
        )
    if luck.luck_score is None:
        return None
    return Summary(top_percent(luck.luck_score), luck.matched_count, luck.success_count)


def _year(now: datetime) -> list[date]:
    return resolve_period("최근1년", None, None, now.astimezone(KST).date())


async def fill(
    deps: Deps,
    target: HistoryTarget,
    now: datetime,
    allowed: Callable[[], Awaitable[bool]],
) -> int:
    """지난 1년에서 비어 있는 날을 최근부터 오늘 몫까지 받는다. 받은 날짜 수를 돌려준다.

    오늘과 어제는 값을 낼 때 받는다. 저장한 날짜가 곧 진행 상태라, 봇이 다시 떠도 이어서 받고 오늘 몫을 넘지
    않는다. allowed 가 거짓이면 멈춘다. 넥슨 오류는 그대로 올린다.
    """
    days = _year(now)[:-2]
    stored = await stored_days(deps, target, days, now)
    midnight = datetime.combine(now.astimezone(KST), time(), KST)
    left = FILL_PER_DAY - sum(at >= midnight for at in stored.values())
    gaps = [day for day in reversed(days) if day not in stored][: max(left, 0)]
    for start in range(0, len(gaps), _FILL_STEP):
        if not await allowed():
            return start
        step = gaps[start : start + _FILL_STEP]
        await fetch_starforce_records(deps, target, step, now=now)
    return len(gaps)


def top_percent(score: float) -> int:
    """행운 백분위(높을수록 운이 좋다) → `상위 N%` 의 정수. 양 끝은 0 과 100 (ADR-0016)."""
    top = 100 - score
    if top < 1:
        return 0
    return 100 if top > 99 else round(top)


async def _levels(deps: Deps, target: HistoryTarget, items: set[str]) -> dict[str, int]:
    """장비 이름 → 레벨. 지금 낀 장비는 표에 없는 것이 있을 때만 넥슨에 묻는다."""
    learned = await load_learned_levels(deps.session_factory)
    if all(match_level(item, learned) is not None for item in items):
        return learned
    try:
        equipped = await fetch_equipped_levels(deps.nexon, target.ocid)
    except NexonAPIError as exc:
        log.debug("장착 레벨 조회 실패: %s", exc)
        return learned
    finally:
        deps.nexon.forget(target.ocid)  # 응답이 한 명에 약 0.7MB
    await learn_equipment_levels(deps.session_factory, equipped)
    return learned | equipped
