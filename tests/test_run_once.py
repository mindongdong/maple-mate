"""잡을 봇 한 대만 실행하게 하는 잠금 (#129). 배포로 봇 두 개가 잠깐 함께 뜰 때를 막는다."""

from __future__ import annotations

from datetime import datetime
from types import SimpleNamespace

import pytest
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
            "account_sync",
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
        del jobs["compare_warm"], jobs["share_links"]  # 분이 아니라 간격으로 돈다
        del jobs["plans"]  # 매분 돈다. 넥슨을 부르지 않는다
        for job_id, trigger in jobs.items():
            assert trigger.get_next_fire_time(None, due) != due, job_id
    finally:
        scheduler.shutdown(started)
