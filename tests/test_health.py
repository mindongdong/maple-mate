"""`/health` 상태 점검 (#154). DB·디스코드·넥슨·잡의 고장이 구분돼 나오고 비밀은 나오지 않는다."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from maple_mate.api import health
from maple_mate.api.core import create_app
from maple_mate.bot.core import MapleMateBot
from maple_mate.nexon.client import KST, NexonClient
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.notification import scheduler

SECRET = "postgresql://maple:hunter2@db.internal/maple"


class _Db:
    """세션 흉내. `fail`에 예외를 넣으면 던지고, `delay`만큼 늦게 답한다."""

    def __init__(self, runs: dict[str, datetime] | None = None):
        self.runs, self.fail, self.delay, self.queries = runs or {}, None, 0.0, 0

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def execute(self, stmt):
        self.queries += 1
        await asyncio.sleep(self.delay)
        if self.fail:
            raise self.fail
        return [(f"job:{job_id}", at) for job_id, at in self.runs.items()]


def _app(db: _Db, *, discord: str = "ok", nexon=("ok", datetime.now(KST))):
    deps = SimpleNamespace(
        session_factory=db, nexon=SimpleNamespace(app_key_result=nexon)
    )
    app = create_app(deps)
    app.state.bot = SimpleNamespace(discord_state=lambda: discord, scheduler=None)
    return app


@pytest.fixture(autouse=True)
def _no_cache(monkeypatch):
    monkeypatch.setattr(health, "CACHE_SECONDS", 0)


def test_unready_is_503_until_db_and_discord_are_up_together():
    db = _Db()
    app = _app(db, discord="starting")
    client = TestClient(app)
    first = client.get("/health")
    assert (first.status_code, first.json()["status"]) == (503, "down")
    assert first.json()["discord"] == "starting"

    app.state.bot.discord_state = lambda: "ok"
    db.fail = OSError("refused")
    assert client.get("/health").status_code == 503

    db.fail = None
    ready = client.get("/health")
    assert (ready.status_code, ready.json()["status"]) == (200, "ok")

    # 한 번 준비된 뒤의 고장은 본문으로만 알린다 — 503이면 Railway가 봇을 다시 켜다 멈춘다.
    db.fail = OSError("refused")
    broken = client.get("/health")
    assert (broken.status_code, broken.json()["status"]) == (200, "down")
    db.fail, app.state.bot.discord_state = None, lambda: "disconnected"
    broken = client.get("/health")
    assert (broken.status_code, broken.json()["status"]) == (200, "down")


def test_nexon_maintenance_does_not_block_a_new_deploy():
    now = datetime(2026, 12, 28, 3, 0, tzinfo=KST)
    got = TestClient(_app(_Db(), nexon=("maintenance", now))).get("/health")
    assert (got.status_code, got.json()["status"]) == (200, "degraded")
    assert got.json()["nexon"] == {
        "state": "maintenance",
        "checked_at": "2026-12-28T03:00:00+09:00",
    }


def test_nexon_not_called_yet_is_not_a_failure():
    body = TestClient(_app(_Db(), nexon=None)).get("/health").json()
    assert body["status"] == "ok"
    assert body["nexon"] == {"state": "unknown", "checked_at": None}


def test_db_timeout_and_error_are_told_apart_without_details(monkeypatch):
    monkeypatch.setattr(health, "DB_TIMEOUT", 0.05)
    db = _Db()
    client = TestClient(_app(db))

    db.fail = RuntimeError(f"cannot connect to {SECRET}")
    got = client.get("/health")
    assert got.json()["db"] == "error"
    assert "hunter2" not in got.text and "internal" not in got.text
    assert set(got.json()) == {"status", "db", "discord", "nexon", "jobs"}

    db.fail, db.delay = None, 5
    started = time.monotonic()
    assert client.get("/health").json()["db"] == "timeout"
    assert time.monotonic() - started < 1


def test_a_db_error_leaves_only_its_name_in_the_log(caplog):
    db = _Db()
    db.fail = RuntimeError(f"cannot connect to {SECRET}")
    TestClient(_app(db)).get("/health")
    assert "RuntimeError" in caplog.text and SECRET not in caplog.text


async def test_hung_db_holds_one_connection_and_recovers(monkeypatch):
    """멈춘 DB는 취소한 조회의 연결 정리까지 멈춘다 — 실제 Postgres를 멈춰 확인한 동작이다."""
    monkeypatch.setattr(health, "DB_TIMEOUT", 0.02)
    db, resumed = _Db(), asyncio.Event()

    async def hang(*exc):
        await resumed.wait()

    db.delay = 5
    monkeypatch.setattr(_Db, "__aexit__", hang)
    transport = httpx.ASGITransport(app=_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        for _ in range(3):
            got = await asyncio.wait_for(client.get("/health"), 1)
            assert got.json()["db"] == "timeout"
        assert db.queries == 1

        db.delay = 0
        resumed.set()
        await asyncio.sleep(0.01)
        assert (await client.get("/health")).json()["db"] == "ok"


async def test_simultaneous_requests_query_the_db_once(monkeypatch):
    monkeypatch.setattr(health, "CACHE_SECONDS", 5)
    db = _Db()
    db.delay = 0.01
    transport = httpx.ASGITransport(app=_app(db))
    async with httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        got = await asyncio.gather(*(client.get("/health") for _ in range(20)))
    assert {r.status_code for r in got} == {200} and db.queries == 1


# ── 잡 ──────────────────────────────────────────────────────────────


def _kst(day: int, hour: int, minute: int) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=KST)


@pytest.fixture
async def jobs():
    started = scheduler.start_scheduler(object(), object())
    yield lambda runs, since, now: scheduler.job_states(started, runs, since, now)
    scheduler.shutdown(started)


async def test_news_resting_at_dawn_is_not_late(jobs):
    runs = {"news": _kst(28, 0, 45)}
    since = _kst(27, 0, 0)
    assert jobs(runs, since, _kst(28, 7, 59))["news"] == {
        "state": "ok",
        "last_run": "2026-12-28T00:45:00+09:00",
    }
    assert jobs(runs, since, _kst(28, 9, 0))["news"]["state"] == "ok"
    assert jobs(runs, since, _kst(28, 9, 1))["news"]["state"] == "late"


async def test_job_never_recorded_waits_then_becomes_late(jobs):
    since = _kst(28, 8, 10)  # 다음 소식은 08:15
    assert jobs({}, since, _kst(28, 9, 15))["news"] == {
        "state": "waiting",
        "last_run": None,
    }
    late = jobs({}, since, _kst(28, 9, 16))
    assert late["news"]["state"] == "late"
    assert late["sunday"]["state"] == "waiting"  # 다음 회차는 10:10


async def test_sunday_resting_at_night_is_not_late(jobs):
    """보낸 주와 볼 것이 없는 날에도 회차는 돌고 시각을 남긴다 (#380)."""
    runs, since = {"sunday": _kst(28, 21, 10)}, _kst(27, 0, 0)
    assert jobs(runs, since, _kst(29, 3, 0))["sunday"]["state"] == "ok"
    assert jobs(runs, since, _kst(29, 11, 10))["sunday"]["state"] == "ok"
    assert jobs(runs, since, _kst(29, 11, 11))["sunday"]["state"] == "late"


async def test_jobs_are_unknown_when_the_db_cannot_be_read(jobs):
    states = jobs(None, _kst(1, 0, 0), _kst(28, 9, 0))
    assert len(states) == 10
    assert {tuple(s.values()) for s in states.values()} == {("unknown", None)}


async def test_backup_is_late_an_hour_after_the_next_schedule(jobs):
    """백업은 봇 밖에서 돌고 04:40에 시작한다 (#159)."""
    runs, since = {"db_backup": _kst(27, 4, 41)}, _kst(1, 0, 0)
    assert jobs(runs, since, _kst(28, 5, 39))["db_backup"]["state"] == "ok"
    assert jobs(runs, since, _kst(28, 5, 41))["db_backup"]["state"] == "late"


async def test_backup_never_recorded_is_not_late(jobs):
    """테스트 봇과 로컬에는 백업이 없다."""
    states = jobs({}, _kst(1, 0, 0), _kst(28, 9, 0))
    assert states["db_backup"] == {"state": "waiting", "last_run": None}


async def test_late_job_makes_the_status_degraded():
    app = _app(_Db({"news": datetime.now(KST) - timedelta(days=3)}))
    started = scheduler.start_scheduler(object(), object())
    app.state.bot.scheduler = started
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            body = (await c.get("/health")).json()
    finally:
        scheduler.shutdown(started)
    assert body["status"] == "degraded" and body["jobs"]["news"]["state"] == "late"
    assert body["jobs"]["notice"]["state"] == "waiting"


# ── 디스코드 ────────────────────────────────────────────────────────


async def test_discord_is_disconnected_only_after_a_minute(monkeypatch):
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    clock = [1000.0]
    monkeypatch.setattr(
        "maple_mate.bot.core.time", SimpleNamespace(monotonic=lambda: clock[0])
    )
    assert bot.discord_state() == "starting"
    monkeypatch.setattr(bot, "is_ready", lambda: True)  # 한 번 준비되면 계속 참이다
    assert bot.discord_state() == "ok"

    await bot.on_disconnect()
    clock[0] += 40
    assert bot.discord_state() == "ok"
    await bot.on_disconnect()  # 다시 붙기에 실패할 때마다 또 온다
    clock[0] += 21
    assert bot.discord_state() == "disconnected"

    await bot.on_resumed()
    assert bot.discord_state() == "ok"
    await bot.on_disconnect()
    clock[0] += 61
    await bot.on_connect()
    assert bot.discord_state() == "ok"


# ── 넥슨 ────────────────────────────────────────────────────────────


def _error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"name": code, "message": SECRET}})


@pytest.mark.parametrize(
    ("response", "state"),
    [
        (httpx.Response(200, json={"ocid": "x"}), "ok"),
        (_error(400, "OPENAPI00004"), "ok"),  # 없는 닉네임
        (_error(400, "OPENAPI00009"), "ok"),
        (_error(503, "OPENAPI00010"), "maintenance"),
        (_error(503, "OPENAPI00011"), "maintenance"),
        (_error(400, "OPENAPI00005"), "rejected"),
        (_error(429, "OPENAPI00007"), "limited"),
        (_error(500, "OPENAPI00001"), "unavailable"),
        (httpx.Response(502, text="<html>"), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (None, "unavailable"),
    ],
)
async def test_nexon_state_follows_the_last_app_key_call(response, state):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["x-nxopen-api-key"] == "personal":
            return _error(400, "OPENAPI00005")
        if response is None:
            raise httpx.ConnectError(SECRET)
        return response

    client = NexonClient(
        "app", throttle=0, retry_wait=0, transport=httpx.MockTransport(handler)
    )
    async with client:
        assert client.app_key_result is None
        try:
            await client.get_ocid("손가락")
        except (NexonAPIError, ValueError):
            pass
        result = client.app_key_result
        assert result[0] == state

        assert await client.verify_personal_key("personal") is False
        assert client.app_key_result is result  # 개인 키의 실패는 앱 키와 무관하다


async def test_cancelled_nexon_call_is_not_a_failure():
    async def handler(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200, json={})

    transport = httpx.MockTransport(handler)
    async with NexonClient("app", throttle=0, transport=transport) as client:
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(client.get_ocid("손가락"), 0.02)
        assert client.app_key_result is None
