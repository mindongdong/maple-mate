"""`/health` — DB·디스코드·넥슨·잡·오류·장애 채널의 상태 (#154, #155).

로그인 없이 열리는 경로다. 정해진 값과 시각만 내보내고 자세한 오류는 로그에만 남긴다.

Railway는 배포 뒤에도 이 경로를 계속 확인해, 2xx가 아니면 봇을 다시 켠다(횟수는 railway.json).
그래서 503은 DB와 디스코드가 한 번도 함께 준비되지 않은 새 배포에만 쓴다. 그 뒤의 고장은 다시 켜도
낫지 않으므로 200에 본문으로 알린다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime

from .. import switches
from ..dependencies import Deps
from ..error_log.watch import ErrorCounter
from ..nexon.client import KST
from ..notification import scheduler

log = logging.getLogger(__name__)

DB_TIMEOUT = 3.0
CACHE_SECONDS = 5.0  # 공개 경로로 DB를 몰아치지 못하게 결과를 다시 쓴다
_OPS_CHANNEL_NEEDS = ("view_channel", "send_messages", "embed_links")


class Health:
    def __init__(self, deps: Deps) -> None:
        self._deps = deps
        self.errors = ErrorCounter()  # main 이 루트 로거에 단다
        self.ops_channel_id = deps.config.admin_channel_id
        self._since = datetime.now(KST)
        self._was_ready = False
        self._lock = asyncio.Lock()
        self._result: tuple[int, dict] | None = None
        self._expires = 0.0
        self._reading: asyncio.Task[dict[str, datetime] | None] | None = None

    async def check(self, bot) -> tuple[int, dict]:
        """(응답 코드, 본문). 동시에 물어도 한 번만 조회한다."""
        async with self._lock:
            if self._result is None or time.monotonic() >= self._expires:
                self._result = await self._look(bot)
                self._expires = time.monotonic() + CACHE_SECONDS
            return self._result

    async def _look(self, bot) -> tuple[int, dict]:
        db, runs = await self._read_db()
        discord = bot.discord_state()
        nexon, checked_at = self._deps.nexon.app_key_result or ("unknown", None)
        jobs = (
            scheduler.job_states(bot.scheduler, runs, self._since, datetime.now(KST))
            if bot.scheduler
            else {}
        )
        errors = self.errors.state()
        # 끊긴 동안에는 채널 목록을 믿을 수 없다
        ops_channel = self._ops_channel(bot) if discord == "ok" else "unknown"

        if db != "ok" or discord != "ok":
            status = "down"
        elif (
            nexon not in ("ok", "unknown")
            or errors != "ok"
            or ops_channel != "ok"
            or any(job["state"] == "late" for job in jobs.values())
        ):
            status = "degraded"
        else:
            status = "ok"
        self._was_ready = self._was_ready or status != "down"
        return 200 if self._was_ready else 503, {
            "status": status,
            "db": db,
            "discord": discord,
            "nexon": {
                "state": nexon,
                "checked_at": checked_at and checked_at.isoformat(timespec="seconds"),
            },
            "jobs": jobs,
            "errors": errors,
            "ops_channel": ops_channel,
            "off": sorted(switches.state()),
        }

    def _ops_channel(self, bot) -> str:
        """봇의 알림과 운영 요약이 가는 채널. 여기에 못 쓰면 봇은 스스로 알릴 수 없다."""
        try:
            channel = bot.get_channel(self.ops_channel_id)
            guild = getattr(channel, "guild", None)
            if guild is None:
                return "missing"
            granted = channel.permissions_for(guild.me)
        except Exception as exc:  # 500이 나가면 Railway가 봇을 다시 켠다
            log.warning("헬스체크: 장애 채널을 확인하지 못함: %s", type(exc).__name__)
            return "unknown"
        allowed = all(getattr(granted, name) for name in _OPS_CHANNEL_NEEDS)
        return "ok" if allowed else "forbidden"

    async def _read_db(self) -> tuple[str, dict[str, datetime] | None]:
        # DB가 멈추면 취소한 조회의 연결 정리도 함께 멈춘다. 그래서 정리를 기다리지 않고 답하고,
        # 끝날 때까지는 새로 조회하지 않는다 — 확인할 때마다 DB 연결을 하나씩 붙잡게 된다.
        if self._reading is not None and not self._reading.done():
            return "timeout", None
        self._reading = asyncio.create_task(self._last_runs())
        done, _ = await asyncio.wait({self._reading}, timeout=DB_TIMEOUT)
        if not done:
            self._reading.cancel()
            log.warning("헬스체크: DB가 %.0f초 안에 답하지 않음", DB_TIMEOUT)
            return "timeout", None
        runs = self._reading.result()
        return ("error" if runs is None else "ok"), runs

    async def _last_runs(self) -> dict[str, datetime] | None:
        try:
            return await scheduler.last_runs(self._deps.session_factory)
        except Exception as exc:  # 원인이 무엇이든 응답은 나가야 한다
            # 오류의 원문에는 DB 의 주소가 있어 이름만 남긴다
            log.warning("헬스체크: DB 조회 실패: %s", type(exc).__name__)
            return None
