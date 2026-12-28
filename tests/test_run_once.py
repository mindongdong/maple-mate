"""잡을 봇 한 대만 실행하게 하는 잠금 (#129). 배포로 봇 두 개가 잠깐 함께 뜰 때를 막는다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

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

    return SimpleNamespace(session_factory=_Session)


@pytest.mark.parametrize("acquired", [True, False])
async def test_job_runs_only_while_holding_its_lock(acquired):
    events: list = []

    async def job(bot, deps):
        events.append("job")

    await scheduler._run_once("news", job, object(), _deps(acquired, events))
    sql, params = events.pop(0)
    assert "pg_try_advisory_xact_lock(hashtext(" in sql and params == ["job:news"]
    assert events == (["job", "unlock"] if acquired else ["unlock"])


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
        }
        for job in jobs:
            assert job.func is scheduler._run_once and job.args[0] == job.id
    finally:
        scheduler.shutdown(started)
