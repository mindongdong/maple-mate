"""잡을 봇 한 대만 실행하게 하는 잠금 (#129). 배포로 봇 두 개가 잠깐 함께 뜰 때를 막는다."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.dialects import postgresql

from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler


def _deps(acquired: bool, events: list):
    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            events.append("unlock")

        async def scalar(self, stmt):
            compiled = stmt.compile()
            events.append((str(compiled), list(compiled.params.values())))
            return acquired

        async def execute(self, stmt):
            events.append(stmt.compile(dialect=postgresql.dialect()).params)

        async def commit(self):
            events.append("commit")

    return SimpleNamespace(session_factory=_Session)


@pytest.mark.parametrize("acquired", [True, False])
async def test_job_runs_only_while_holding_its_lock(acquired):
    events: list = []

    async def job(bot, deps):
        events.append(datetime.now(KST))

    await scheduler._run_once("news", job, object(), _deps(acquired, events))
    sql, params = events.pop(0)
    assert "pg_try_advisory_xact_lock(hashtext(" in sql and params == ["job:news"]
    if not acquired:
        assert events == ["unlock"]
        return
    # 끝난 뒤, 잠금을 놓기 전에 시작한 시각을 적는다 (#154).
    ran_at, saved, *rest = events
    assert saved["category"] == "job:news" and saved["updated_at"] <= ran_at
    assert rest == ["commit", "unlock"]


async def test_failed_job_does_not_update_its_last_run():
    events: list = []

    async def job(bot, deps):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await scheduler._run_once("news", job, object(), _deps(True, events))
    assert events[1:] == ["unlock"]


async def test_every_job_is_locked_by_its_own_id():
    started = scheduler.start_scheduler(object(), object())
    try:
        jobs = started.get_jobs()
        assert {j.id for j in jobs} == {
            "sunday",
            "notice",
            "ops_summary",
            "exp_snapshot",
            "scheduler_reminder",
            "news",
            "compare_warm",
            "catch_up",
            "account_sync",
            "cs_answers",
            "luck_backfill",
            "share_links",
            "plans",
        }
        for job in jobs:
            assert job.func is scheduler._run_once and job.args[0] == job.id
    finally:
        scheduler.shutdown(started)


async def test_characters_are_refreshed_every_morning_apart_from_other_jobs():
    started = scheduler.start_scheduler(object(), object())
    try:
        jobs = {j.id: j.trigger for j in started.get_jobs()}
        at = datetime(2026, 12, 29, 8, 21, tzinfo=KST)
        sync = jobs.pop("account_sync")
        due = sync.get_next_fire_time(None, at)
        assert due == datetime(2026, 12, 30, 8, 20, tzinfo=KST)
        # 분이 아니라 간격으로 돈다
        del jobs["compare_warm"], jobs["catch_up"], jobs["share_links"]
        del jobs["plans"]  # 매분 돈다. 넥슨을 부르지 않는다
        for job_id, trigger in jobs.items():
            assert trigger.get_next_fire_time(None, due) != due, job_id
    finally:
        scheduler.shutdown(started)


async def test_no_job_starts_while_the_bot_is_stopping(monkeypatch):
    """도는 잡을 기다리는 사이에 예정된 잡은 시작하지 않는다 (#365)."""
    ran: list = []

    async def due() -> None:
        ran.append("sunday")

    monkeypatch.setattr(scheduler, "_running", {"news"})
    monkeypatch.setattr(scheduler, "STOP_WAIT", 0.6)
    started = AsyncIOScheduler()
    started.add_job(
        due, "date", run_date=datetime.now(KST) + timedelta(milliseconds=200)
    )
    started.start()
    try:
        await scheduler.finish_jobs(started)
        assert ran == []
    finally:
        scheduler.shutdown(started)


async def test_stopping_does_not_wait_for_a_job_that_resumes(monkeypatch):
    """강화 기록 받기는 몇 분이 걸린다. 기다리면 배포마다 정리할 시간을 거기에 다 쓴다."""
    monkeypatch.setattr(scheduler, "_running", {"luck_backfill"})
    paused: list = []
    stopping = scheduler.finish_jobs(SimpleNamespace(pause=lambda: paused.append(1)))
    await asyncio.wait_for(stopping, 1)
    assert paused == [1]


async def test_stopping_waits_until_the_run_is_recorded():
    """잡이 끝나도 기록을 남기기 전에 끊으면 다음 봇이 같은 잡을 다시 돌린다 (#365)."""
    events: list = []
    deps = _deps(True, events)

    async def slow_commit(self) -> None:
        await asyncio.sleep(0.3)
        events.append("commit")

    deps.session_factory.commit = slow_commit

    async def job(bot, deps) -> None:
        events.append("job")

    run = asyncio.create_task(scheduler._run_once("news", job, object(), deps))
    while "job" not in events:
        await asyncio.sleep(0)
    await scheduler.finish_jobs(SimpleNamespace(pause=lambda: None))
    assert "commit" in events
    await run
