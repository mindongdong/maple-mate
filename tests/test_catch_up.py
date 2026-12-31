"""놓친 잡 다시 돌리기 (#157) — 예정 시각이 지났는데 성공 기록이 없는 잡을 유예 시간 안에서만 고른다."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate import switches
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler


def _at(day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(2027, 1, day, hour, minute, tzinfo=KST)  # 1월 15일이 금요일


RAN_THURSDAY = {
    "sunday": _at(8, 10, 10),
    "exp_snapshot": _at(14, 10),
    "account_sync": _at(14, 8, 20),
    "scheduler_reminder": _at(15, 9),
    "news": _at(15, 9, 45),
}


@pytest.fixture
async def missed():
    started = scheduler.start_scheduler(object(), object())
    yield lambda runs, now: scheduler.missed_jobs(started, runs, now)
    scheduler.shutdown(started)


async def test_job_missed_while_the_bot_was_down_is_picked(missed):
    due = {
        "sunday": _at(15, 10, 10),
        "exp_snapshot": _at(15, 10),
        "scheduler_reminder": _at(15, 10),
        "news": _at(15, 10, 15),
    }
    assert missed(RAN_THURSDAY, _at(15, 10, 20)) == due
    # 기록이 한 번도 없는 잡도 같다
    assert missed({}, _at(15, 10, 20)) == due


async def test_job_that_ran_is_not_picked(missed):
    # 기록은 시작한 시각이라 예정보다 조금 늦다
    ran = {job_id: _at(15, 10, 15) for job_id in RAN_THURSDAY}
    assert missed(ran, _at(15, 10, 20)) == {}


async def test_job_that_is_just_due_is_left_to_the_scheduler(missed):
    assert "sunday" not in missed(RAN_THURSDAY, _at(15, 10, 10) + timedelta(seconds=30))


@pytest.mark.parametrize(
    ("job_id", "last_chance", "too_late"),
    [
        ("sunday", _at(15, 21, 59), _at(15, 22, 1)),
        ("exp_snapshot", _at(15, 23, 58), _at(16, 0, 0)),
        ("account_sync", _at(15, 9, 19), _at(15, 9, 21)),
        ("scheduler_reminder", _at(15, 21, 29), _at(15, 21, 31)),
        ("news", _at(15, 21, 9), _at(15, 21, 11)),
    ],
)
async def test_job_is_picked_only_within_its_grace(
    missed, job_id, last_chance, too_late
):
    assert job_id in missed({}, last_chance)
    assert job_id not in missed({}, too_late)


async def test_jobs_without_a_grace_wait_for_their_next_turn(missed):
    for minute in range(2, 60, 7):
        picked = missed({}, _at(15, 9, minute))
        assert not picked.keys() & {"notice", "ops_summary", "compare_warm", "catch_up"}


async def test_switched_off_job_is_not_picked(missed, monkeypatch):
    monkeypatch.setattr(switches, "_off", {"sunday": object(), "reminder": object()})
    assert set(missed({}, _at(15, 10, 20))) == {"exp_snapshot", "news"}


async def test_running_job_is_not_picked(missed):
    running, done = asyncio.Event(), asyncio.Event()

    class _Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def scalar(self, stmt):
            return True

        async def execute(self, stmt):
            pass

        async def commit(self):
            pass

    async def job(bot, deps):
        running.set()
        await done.wait()
        raise RuntimeError("boom")

    deps = SimpleNamespace(session_factory=_Session)
    task = asyncio.create_task(scheduler._run_once("exp_snapshot", job, object(), deps))
    await running.wait()
    assert "exp_snapshot" not in missed({}, _at(15, 10, 30))
    done.set()
    with pytest.raises(RuntimeError):
        await task
    assert "exp_snapshot" in missed({}, _at(15, 10, 30))
