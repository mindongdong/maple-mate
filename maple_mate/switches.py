"""기능 스위치 (#156) — 배포하지 않고 명령, 버튼, 알림을 끄고 켠다. 바꾸는 길은 `api/switches.py` 하나다.

`notice_state` 에 `switch:<이름>` 행이 있으면 꺼진 것이라 재시작해도 남는다. 묻는 쪽은 메모리만 본다.
뜰 때와 1분마다 읽고, 읽지 못하면 마지막으로 읽은 값을 쓴다. 한 번도 읽지 못했으면 모두 켜진 것이다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .nexon.client import KST
from .notification.models import NoticeState

log = logging.getLogger(__name__)

NAMES = (
    *("compare", "scheduler", "plan", "start"),
    *("news", "notice", "sunday", "reminder", "cs"),
)

# 새 명령이나 화면은 여기나 ALWAYS_ON 에 적는다. 잊으면 tests/test_switches.py 가 실패한다.
COMMANDS = {
    "비교": "compare",
    "나와 비교": "compare",
    "스케줄러": "scheduler",
    "일정": "plan",
}
SCREENS = {  # custom_id `mm:<화면>:…` 의 화면
    "compare": "compare",
    "rank": "compare",
    "graph": "compare",
    "pair": "compare",
    "item": "compare",
    "info": "compare",
    "gear": "compare",
    "brag": "compare",
    "invite": "compare",
    "share": "compare",
    "news": "news",
    "start": "start",
    "sch": "scheduler",
    "plan": "plan",
    "cs": "cs",
}
# 일정의 잡은 꺼도 지난 일정을 지운다(`plan/broadcast.py`). 공유 링크를 지우는 잡은 끄지 않는다
JOBS = {
    "news": "news",
    "notice": "notice",
    "sunday": "sunday",
    "scheduler_reminder": "reminder",
    "cs_answers": "cs",
    "luck_backfill": "compare",
}
# 키 삭제, 참여 취소, 알림 끄기, `링크 지우기` 가 여기 있다. 유저가 자기 데이터를 지우는 길은 막지 않는다.
# 일정의 `빠지기` 도 늘 된다(`bot/paused.py`).
ALWAYS_ON = {"메이트 설정", "me", "server", "unshare"}

KEY = "switch:"
EVERY = 60.0
_READ_TIMEOUT = 5.0
_CHANGE_TIMEOUT = 10.0
_IDLE_TIMEOUT = 3.0  # DB 가 다음 명령을 기다리는 시간. 넘으면 바꾸던 것을 버린다


@dataclass(frozen=True)
class Off:
    since: datetime
    note: str  # 운영자의 메모. 유저에게 보여 주지 않는다


_off: Mapping[str, Off] = {}
_changing = asyncio.Lock()
_saving: set[asyncio.Task] = set()  # 끝나기 전에 치워지지 않게 붙잡아 둔다


def is_off(name: str | None) -> bool:
    return name in _off


def state() -> Mapping[str, Off]:
    """꺼진 것만."""
    return _off


async def run(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """봇이 떠 있는 동안 돈다. 배포로 봇 둘이 겹친 동안 다른 봇에서 바꾼 것도 여기서 안다."""
    while True:
        await asyncio.sleep(EVERY)
        await refresh(session_factory)


async def refresh(session_factory: async_sessionmaker[AsyncSession]) -> None:
    global _off
    before = _off
    try:
        async with asyncio.timeout(_READ_TIMEOUT), session_factory() as session:
            found = await _read(session)
    except Exception as exc:  # 스위치 때문에 기능이 멈추면 안 된다
        log.warning("기능 스위치를 읽지 못함: %s", type(exc).__name__)
        return
    if _off is before:  # 읽는 사이 바꿨으면 그 값이 맞다
        _off = found


async def change(
    session_factory: async_sessionmaker[AsyncSession],
    name: str,
    *,
    on: bool,
    note: str = "",
) -> None:
    """저장하고 바로 적용한다. 저장하지 못하거나 시간이 넘으면 예외이고 스위치는 그대로다."""
    global _off
    deadline = time.monotonic() + _CHANGE_TIMEOUT
    await asyncio.wait_for(_changing.acquire(), _CHANGE_TIMEOUT)
    try:
        saving = asyncio.create_task(_save(session_factory, name, on, note, deadline))
        _saving.add(saving)
        saving.add_done_callback(_saved)
        try:
            # DB 가 멈추면 취소한 저장의 연결 정리도 멈춘다. 정리는 기다리지 않는다(api/health.py 와 같다)
            await asyncio.wait({saving}, timeout=deadline - time.monotonic())
            if not saving.done():
                raise TimeoutError("기능 스위치: DB 가 답하지 않음")
            _off = saving.result()
        finally:
            saving.cancel()
    finally:
        _changing.release()
    log.info("기능 스위치: %s %s", name, "켬" if on else "끔")


def _saved(saving: asyncio.Task) -> None:
    _saving.discard(saving)
    if not saving.cancelled():
        saving.exception()  # 답을 이미 보낸 뒤의 정리 오류가 ERROR 로그로 남지 않게 읽어 둔다


async def _save(
    session_factory: async_sessionmaker[AsyncSession],
    name: str,
    on: bool,
    note: str,
    deadline: float,
) -> dict[str, Off]:
    row = NoticeState.category == KEY + name
    async with session_factory() as session:
        # 답을 포기한 뒤에 늦게 닿은 COMMIT 이 적용되지 않게, 그 전에 DB 가 먼저 버린다
        idle = "idle_in_transaction_session_timeout"
        limit = str(int(_IDLE_TIMEOUT * 1000))
        await session.execute(select(func.set_config(idle, limit, True)))
        if not on:  # 이미 꺼져 있으면 메모만 바꾸고 끈 시각은 둔다
            await session.execute(
                pg_insert(NoticeState)
                .values(category=KEY + name, last_identifier=note)
                .on_conflict_do_update(
                    index_elements=["category"], set_={"last_identifier": note}
                )
            )
        elif (await session.execute(delete(NoticeState).where(row))).rowcount:
            await _start_jobs_afresh(session, name)
        found = await _read(session)
        if time.monotonic() + _IDLE_TIMEOUT + 1 > deadline:
            raise TimeoutError("기능 스위치: DB 가 느림")
        await session.commit()
    return found


async def _start_jobs_afresh(session: AsyncSession, name: str) -> None:
    """꺼 둔 동안의 예정을 늦은 것으로 세지 않게, 다시 켠 시각을 마지막 실행으로 적는다."""
    from .notification.scheduler import mark_run  # 순환 import 회피

    for job_id, switch in JOBS.items():
        if switch == name:
            await mark_run(session, job_id, datetime.now(KST))


async def _read(session: AsyncSession) -> dict[str, Off]:
    rows = await session.execute(
        select(
            NoticeState.category, NoticeState.updated_at, NoticeState.last_identifier
        ).where(NoticeState.category.in_([KEY + name for name in NAMES]))
    )
    return {
        category.removeprefix(KEY): Off(at.astimezone(KST), note or "")
        for category, at, note in rows
    }
