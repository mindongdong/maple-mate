"""한 사람의 최근 1년 강화 요약 (#117, #400) — `/비교` 강화 운 분야의 값.

스타포스의 운과 강화 횟수만 낸다. 쓴 메소는 PC방·MVP 할인을 알 수 없어 내지 않는다. 지난 기록은 화면을 열 때
받지 않고 `compare/luck_fill.py` 가 `fill` 로 뒤에서 받는다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from datetime import date, datetime, time
from enum import Enum, auto
from typing import NamedTuple

from ..dependencies import Deps
from ..error_log import service as error_log
from ..nexon.client import HISTORY_PAGE, PERSONAL_KEY_PER_DAY
from ..nexon.errors import ErrorClass, NexonAPIError, is_dead_key, is_maintenance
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
    account_of,
    aggregate_starforce,
    calls_since,
    fetch_day,
    fetch_starforce_records,
    resolve_period,
    stored_attempts,
    stored_days,
)

log = logging.getLogger(__name__)

# 1년에서 이만큼까지 비어 있으면 값을 낼 때 받는다. 오늘, 자정 직후의 어제, 봇이 쉰 날이다.
GAPS_AT_ONCE = 7
# 미리 받기가 한 사람의 개인 키로 하루에 부르는 수. 1년 치를 한 번에 받고도 소식, 업적, 스케줄러의 몫 600번이
# 남는다(ADR-0040). 그 기능들이 몫보다 더 썼으면 모두 합쳐 900번에서 멈춘다.
FILL_PER_DAY = 400
_SPARE = 100
# 한 사람의 날짜를 둘씩 함께 받는다. 답이 0.2초보다 늦어도 넥슨의 초당 한도에 맞춘 간격(0.2초)을 채운다.
_LANES = 2
# 하루에 이만큼 실패한 날짜는 그날 다시 부르지 않는다. 늘 실패하는 날짜 하나가 한 해를 붙잡지 않게 한다.
_GIVE_UP = 3
_failures: dict[date, Counter[tuple[str, date]]] = {}  # 오늘 → (계정, 날짜) → 실패한 수

# 1년 치를 읽고 계산하는 것은 한 번에 두 사람까지. 스무 명을 한꺼번에 읽으면 메모리가 200MB 쯤 튄다.
_turn = asyncio.Semaphore(2)

# 값을 내려고 넥슨의 답을 기다리는 유저. 기다리던 쪽이 그만두어도 남아, 늦은 것이 넥슨인지 계산인지 화면이 안다.
# 다음에 값을 낼 때 다시 정해진다.
asking: set[int] = set()


class StillFilling(Exception):
    """지난 1년의 기록을 아직 다 받지 못했다."""


class State(Enum):
    """지난 1년의 기록을 받는 일이 어디까지 왔는지."""

    FILLING = auto()
    LIMITED = auto()  # 개인 키의 하루 몫이 다해 다음 날 잇는다
    RETRYING = auto()  # 받지 못해 조금 뒤 다시 받는다
    MAINTENANCE = auto()  # 넥슨이 점검 중이라 조금 뒤 다시 받는다
    DONE = auto()


class Summary(NamedTuple):
    top: int  # 화면에 적는 `상위 N%`. 0 은 `1% 미만`, 100 은 `99% 초과`
    tries: int  # 운을 낸 시도 수. 10성 이상이고 장비 레벨을 아는 것만 센다
    wins: int  # 그 가운데 별이 오른 수


@contextmanager
def _asking(target: HistoryTarget) -> Iterator[None]:
    asking.add(target.discord_user_id)
    try:
        yield
    except Exception:  # 기다리다 끊긴 것(CancelledError)은 지우지 않는다
        asking.discard(target.discord_user_id)
        raise
    asking.discard(target.discord_user_id)


async def summarize(deps: Deps, target: HistoryTarget, now: datetime) -> Summary | None:
    """계정 전체를 합친다. 10성 이상 강화가 없으면 None. target.ocid 는 장비를 볼 캐릭터.

    지난 기록을 다 받지 못했으면 넥슨을 부르지 않고 StillFilling. 늘 실패하는 지난 날은 `is_ready` 까지 빼고 낸다.
    """
    dates, past = _year(now), set(past_days(now))
    stored = await stored_days(deps, target, dates, now)
    gaps = [day for day in dates if day not in stored]
    if len(gaps) > GAPS_AT_ONCE:
        raise StillFilling
    recent = [day for day in gaps if day not in past]
    with _asking(target):
        await fetch_starforce_records(deps, target, recent, now=now)
        await _fetch_past(deps, target, [day for day in gaps if day in past], now)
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


def past_days(now: datetime) -> list[date]:
    """미리 받아 둘 날짜. 오늘과 어제는 값을 낼 때 받는다."""
    return _year(now)[:-2]


def is_ready(missing: int) -> bool:
    """`past_days` 에서 이만큼 비어 있어도 값을 낼 수 있는지. 나머지는 `summarize` 가 그 자리에서 받는다."""
    return missing <= GAPS_AT_ONCE - 2


async def gaps(deps: Deps, target: HistoryTarget, now: datetime) -> list[date]:
    """아직 받지 않은 지난 날짜. 최근부터다."""
    days = past_days(now)
    stored = await stored_days(deps, target, days, now)
    return [day for day in reversed(days) if day not in stored]


def _failures_of(now: datetime) -> Counter[tuple[str, date]]:
    """오늘(KST) 실패한 수. 날이 바뀌면 잊는다."""
    today = now.astimezone(KST).date()
    if today not in _failures:
        _failures.clear()
        _failures[today] = Counter()
    return _failures[today]


def _fails_every_day(exc: Exception) -> bool:
    """다른 날짜를 불러도 같은 오류인지. 죽은 키, 한도, 점검이다."""
    if is_dead_key(exc) or is_maintenance(exc):
        return True
    return isinstance(exc, NexonAPIError) and exc.error_class is ErrorClass.RATE_LIMIT


def _log_failure(target: HistoryTarget, exc: Exception) -> None:
    # DB 오류의 원문에는 계정 식별자와 기록이 들어 있다
    kind = exc.code if isinstance(exc, NexonAPIError) else type(exc).__name__
    log.warning("강화 기록 하루치 실패 (user=%s): %s", target.discord_user_id, kind)


async def _fetch_past(
    deps: Deps, target: HistoryTarget, days: list[date], now: datetime
) -> None:
    """값을 내기 전에 비어 있는 지난 날을 받는다. 실패한 날이 `is_ready` 를 넘으면 그 오류를 올린다."""
    account, failures = account_of(deps, target), _failures_of(now)
    todo = [day for day in days if failures[account, day] < _GIVE_UP]
    left = len(days) - len(todo)
    for day in todo:
        try:
            _, kept = await fetch_day(deps, target, day, now)
        except Exception as exc:
            left += 1
            if _fails_every_day(exc) or not is_ready(left):
                raise
            _log_failure(target, exc)
            failures[account, day] += 1
        else:
            if not kept:
                return


async def fill(
    deps: Deps,
    target: HistoryTarget,
    now: datetime,
    allowed: Callable[[], Awaitable[bool]],
    stored: Callable[[], object] = lambda: None,
    *,
    once: bool = False,
) -> State | None:
    """지난 1년에서 비어 있는 날을 최근부터 오늘 몫까지 받는다. 다 받았으면 DONE, 몫이 다했으면 LIMITED,
    실패한 날이 있으면 RETRYING. 오늘 되풀이해 실패한 날은 부르지 않고, 그런 날만 `is_ready` 안으로 남으면 DONE.

    저장한 날짜가 곧 진행 상태라, 봇이 다시 떠도 이어서 받고 오늘 몫을 넘지 않는다. 하루치를 부를 때마다 먼저
    allowed 를 보고, 거짓이거나 그 사이 키가 바뀌었으면 멈추고 None. 저장할 때마다 stored 를 부른다. 모든 날짜에 걸리는 오류와, `is_ready` 를
    넘게 실패했을 때의 마지막 오류는 그대로 올린다. 넥슨이 멈춘 것이라 어느 날짜의 탓으로 세지 않는다.
    once = 하나도 받지 못하고 둘이 실패하면 바로 그만둔다. 넥슨이 돌아왔는지만 볼 때다.
    """
    missing = await gaps(deps, target, now)
    account, failures = account_of(deps, target), _failures_of(now)
    given_up = [day for day in missing if failures[account, day] >= _GIVE_UP]
    if len(given_up) == len(missing):
        return State.DONE if is_ready(len(missing)) else State.RETRYING
    midnight = datetime.combine(now.astimezone(KST), time(), KST)
    used = await calls_since(deps, target, past_days(now), midnight)
    api_key = deps.cipher.decrypt(target.api_key_encrypted)
    todo = (day for day in missing if day not in given_up)
    failed, state, came = [], State.DONE, False

    async def lane() -> None:
        nonlocal used, state, came
        for day in todo:
            if state is not State.DONE:
                return
            called = deps.nexon.calls_today(api_key)
            if used >= FILL_PER_DAY or called >= PERSONAL_KEY_PER_DAY - _SPARE:
                state = State.LIMITED
                return
            used += 1
            if not await allowed():
                state = None
                return
            try:
                page, kept = await fetch_day(deps, target, day, now)
            except Exception as exc:
                failed.append(day)
                still_down = once and not came and len(failed) > 1
                if _fails_every_day(exc) or not is_ready(len(failed)) or still_down:
                    raise
                _log_failure(target, exc)
                continue
            came = True
            used += max(len(page) - 1, 0) // HISTORY_PAGE
            if kept:
                stored()
            else:
                state = None

    try:
        async with asyncio.TaskGroup() as group:
            for _ in range(_LANES):
                group.create_task(lane())
    except ExceptionGroup as stopped:
        raise stopped.exceptions[0] from None
    failures.update((account, day) for day in failed)
    if state is not State.DONE or not failed:
        return state
    if any(failures[account, day] < _GIVE_UP for day in failed):
        return State.RETRYING
    return State.DONE if is_ready(len(given_up) + len(failed)) else State.RETRYING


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
        with _asking(target):
            equipped = await fetch_equipped_levels(deps.nexon, target.ocid)
    except NexonAPIError as exc:
        log.debug("장착 레벨 조회 실패: %s", exc)
        return learned
    finally:
        deps.nexon.forget(target.ocid)  # 응답이 한 명에 약 0.7MB
    await learn_equipment_levels(deps.session_factory, equipped)
    return learned | equipped
