"""한 사람의 최근 7일 강화 요약 (#117) — `/비교` 강화 운 분야의 값.

스타포스는 운, 잠재는 등업 횟수만 낸다. 쓴 메소는 PC방·MVP 할인을 알 수 없어 내지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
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
from .potential_service import aggregate_potential, fetch_potential_records
from .service import (
    DEFAULT_PRESET,
    KST,
    MIN_AGGREGATE_STAR,
    HistoryTarget,
    aggregate_starforce,
    fetch_starforce_records,
    resolve_period,
)

log = logging.getLogger(__name__)


class Summary(NamedTuple):
    top: int  # 화면에 적는 `상위 N%`. 0 은 `1% 미만`, 100 은 `99% 초과`
    tierups: int  # 잠재와 에디셔널 잠재의 등업 횟수


async def summarize(deps: Deps, target: HistoryTarget, now: datetime) -> Summary | None:
    """계정 전체를 합친다. 10성 이상 강화가 없으면 None. target.ocid 는 장비를 볼 캐릭터."""
    today = now.astimezone(KST).date()
    dates = resolve_period(DEFAULT_PRESET, None, None, today)
    try:
        async with asyncio.TaskGroup() as group:  # 하나가 실패하면 나머지도 멈춘다
            stars = group.create_task(
                fetch_starforce_records(deps, target, dates, now=now)
            )
            potential = group.create_task(
                fetch_potential_records(deps, target, dates, now=now)
            )
    except ExceptionGroup as failed:
        raise failed.exceptions[0] from None

    attempts = [a for a in stars.result() if a.before_star >= MIN_AGGREGATE_STAR]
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
    tierups = aggregate_potential(*potential.result()).tierup_total
    return Summary(top_percent(luck.luck_score), tierups)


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
