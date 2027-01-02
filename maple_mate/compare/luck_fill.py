"""강화 운의 지난 1년 기록을 뒤에서 받는다 (#400, ADR-0040).

참여할 때, 강화 운을 켤 때, 강화 운을 누를 때 `start` 로 바로 시작한다. 봇이 다시 뜨면 `warm.resume_luck` 이,
중간에 멈춘 사람은 `warm.run_luck_job` 이 이어 간다. 저장한 날짜가 진행 상태이고, 메모리에는 멈춘 까닭만 둔다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime, timedelta
from functools import partial
from typing import NamedTuple
from weakref import WeakValueDictionary

from .. import switches
from ..dependencies import Deps
from ..history import luck
from ..history.luck import State
from ..history.service import (
    HistoryTarget,
    account_of,
    count_stored_days,
    get_users_history_targets,
)
from ..nexon.client import KST
from ..nexon.errors import ErrorClass, NexonAPIError, is_dead_key, is_maintenance
from . import data, people

log = logging.getLogger(__name__)

# 지난 기록이 모여 순위에 설 수 있게 된 유저의 id 로 한 번 부른다. 값은 아직 계산하지 않았다
on_done: Callable[[int], Awaitable[object]] | None = None

# 개인 키마다 부르는 간격이 따로라 여러 사람을 함께 받는다. 한 사람이 DB 연결을 많아야 둘 쓴다.
_turn = asyncio.Semaphore(5)
_AGAIN = (10.0, 60.0)  # 받지 못했을 때 다시 받기까지(초). 그 뒤는 다음 회차가 잇는다
_HOLD = timedelta(minutes=1)  # 그러고도 받지 못한 사람을 화면이 다시 시작하기까지

_tasks: dict[int, asyncio.Task[None]] = {}  # 유저 → 지금 받는 일
_paused: dict[int, tuple[State, datetime]] = {}  # 유저 → 멈춘 까닭과 시각
_short: set[int] = (
    set()
)  # 아직 순위에 설 만큼 모이지 않은 유저. 모이면 `on_done` 을 부른다
# 같은 키를 등록한 사람들은 차례로 받는다. 함께 받으면 같은 날짜를 그 키로 여러 번 부른다.
_accounts: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


class Progress(NamedTuple):
    done: int  # 받은 날짜 수
    total: int
    state: State

    @property
    def percent(self) -> int:
        """버림이고 99까지다. 다 받았어도 값을 내기 전이라 `100%` 는 없다."""
        if self.state is State.DONE:
            return 99
        return min(self.done * 100 // self.total, 99)


def start(
    deps: Deps, user_id: int, *, again: bool = False, once: bool = False
) -> asyncio.Task | None:
    """이 유저의 지난 기록을 뒤에서 받기 시작한다. 이미 받는 중이면 그 일을 돌려준다.

    참여하지 않았거나 강화 운을 껐거나 다 받은 사람이면 넥슨을 부르지 않고 끝난다.
    오늘 몫이 다했거나 방금 실패한 사람은 다시 시작하지 않는다. again = 그래도 시작한다. 키를 새로 등록했을 때다.
    once = 넥슨이 아직 멈춰 있으면 한 번만 해 보고 그만둔다. 실패한 호출도 넥슨의 하루 횟수에 들 수 있다.
    """
    if not deps.config.luck_backfill or switches.is_off("compare"):
        return None  # 비교를 꺼 두었으면 쓰는 화면이 없다. 켜면 다음 회차가 잇는다
    if again:  # 앞 키가 멈춘 까닭이다
        _paused.pop(user_id, None)
    if user_id in _tasks:
        return _tasks[user_id]
    if _why(user_id) is not None:
        return None
    task = asyncio.create_task(_run(deps, user_id, once))
    _tasks[user_id] = task
    return task


async def progress(deps: Deps, user_ids: Iterable[int]) -> dict[int, Progress]:
    """유저 → 지난 1년을 얼마나 받았는지. 쓸 수 있는 키가 없는 유저는 빠진다.

    넥슨을 부르지 않는다. 몇 명이든 SELECT 두 번이다. 키로 만드는 계정 이름표가 DB 에 없어 한 번에 잇지 못한다.
    """
    keys = await people.ready_keys(deps.session_factory, user_ids)
    accounts = {
        uid: deps.cipher.account_key(deps.cipher.decrypt(key))
        for uid, key in keys.items()
    }
    if not accounts:
        return {}
    days = luck.past_days(datetime.now(KST))
    stored = await count_stored_days(deps.session_factory, set(accounts.values()), days)
    return {
        uid: Progress(
            done := stored.get(account, 0), len(days), _state(uid, len(days) - done)
        )
        for uid, account in accounts.items()
    }


def _state(user_id: int, missing: int) -> State:
    if luck.is_ready(missing):
        return State.DONE
    return _why(user_id, hold=None) or State.FILLING


def _why(user_id: int, hold: timedelta | None = _HOLD) -> State | None:
    """멈춘 까닭. 한도는 그날만, 실패는 hold 동안만 본다.

    한도가 자정에 풀리는지 알 수 없어, 0시대에 걸린 한도는 실패처럼 다음 회차가 다시 본다.
    """
    state, at = _paused.get(user_id, (None, None))
    now = datetime.now(KST)
    if state is State.LIMITED and (hold is None or at.hour):
        return state if at.date() == now.date() else None
    return state if state and (hold is None or now - at < hold) else None


async def stop() -> None:
    """받는 중인 일을 모두 그만둔다. 봇이 꺼질 때 넥슨과 DB 의 연결을 닫기 전에 부른다."""
    tasks = list(_tasks.values())
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def is_on(deps: Deps, user_id: int) -> bool:
    """강화 운을 켜고 참여한 서버와 살아 있는 키가 있는지."""
    return await _target(deps, user_id) is not None


async def _target(deps: Deps, user_id: int) -> HistoryTarget | None:
    sf = deps.session_factory
    for target in await get_users_history_targets(sf, [user_id]):
        key = target.api_key_encrypted
        if key and await people.luck_on(sf, user_id, key):
            return target
    return None


async def _run(deps: Deps, user_id: int, once: bool) -> None:
    """다 받거나, 오늘 몫이 다하거나, 그만두거나, 이어서 실패할 때까지."""
    try:
        for wait in (None,) if once else (*_AGAIN, None):
            state = await _try(deps, user_id, once=once)
            if state is None or state is State.DONE:
                _paused.pop(user_id, None)
                return
            _paused[user_id] = state, datetime.now(KST)
            if state is State.LIMITED or wait is None:
                return
            await asyncio.sleep(wait)
    finally:
        del _tasks[user_id]


async def _try(deps: Deps, user_id: int, *, once: bool) -> State | None:
    """한 번 이어서 받는다. 받을 수 없게 된 사람이면 None."""
    try:
        while target := await _target(deps, user_id):
            state = await _fill(deps, target, once)
            if state is not None:
                return state
            # 그만뒀거나 키를 바꿨다. 새 키가 있으면 그 키로 처음부터 본다
    except NexonAPIError as exc:
        log.warning("강화 기록 미리 받기 중단 (user=%s): %s", user_id, exc.code)
        if is_dead_key(exc):
            return None
        if is_maintenance(exc):
            return State.MAINTENANCE
        # 이어서 네 번 거절한 것이라 초당 한도는 아니다
        limited = exc.error_class is ErrorClass.RATE_LIMIT
        return State.LIMITED if limited else State.RETRYING
    except Exception as exc:  # 한 사람의 오류가 다음 사람을 막지 않는다
        # DB 오류의 원문에는 계정 식별자와 기록이 들어 있다
        kind = type(exc).__name__
        log.warning("강화 기록 미리 받기 실패 (user=%s): %s", user_id, kind)
        return State.RETRYING
    return None


async def _fill(deps: Deps, target: HistoryTarget, once: bool) -> State | None:
    user_id, now = target.discord_user_id, datetime.now(KST)
    allowed = partial(
        people.luck_on, deps.session_factory, user_id, target.api_key_encrypted
    )
    state, missing = State.DONE, await luck.gaps(deps, target, now)
    if not luck.is_ready(len(missing)):
        _short.add(user_id)
    if missing:
        account = _accounts.setdefault(account_of(deps, target), asyncio.Lock())
        async with account, _turn:
            state = await luck.fill(
                deps,
                target,
                datetime.now(KST),
                allowed,
                stored=lambda: _paused.pop(user_id, None),  # 다시 받기 시작했다
                once=once,
            )
        if state is None:
            return None
        missing = await luck.gaps(deps, target, now)
    if user_id in _short and luck.is_ready(len(missing)):
        _short.discard(user_id)
        data.forget(user_id)  # 앞서 답한 `받는 중` 을 지운다
        if on_done is not None:
            await on_done(user_id)
    return state
