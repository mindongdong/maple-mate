"""놓친 잡 다시 돌리기 (#157) — 실패한 잡, 재시작, 이미 보낸 알림을 실제 Postgres 에서."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate import switches
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler, service

from .helpers import bot, insert

pytestmark = pytest.mark.db

FRIDAY = datetime(2027, 1, 15, 10, 30, tzinfo=KST)


class _Bots:
    """봇을 한 번 띄워 놓친 잡을 찾는다. 스케줄러의 시계 대신 다음 실행을 당긴 잡만 돌린다."""

    def __init__(self, url: str, monkeypatch) -> None:
        self.url, self.now, self.discord = url, FRIDAY, "ok"
        self.ran: list[str] = []
        self.failing: set[str] = set()
        world = self

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return world.now

        monkeypatch.setattr(scheduler, "datetime", Clock)

    def job(self, job_id: str):
        async def run(bot, deps) -> None:
            self.ran.append(job_id)
            if job_id in self.failing:
                raise RuntimeError("boom")

        return run

    def boot(self, *checks: datetime, only: tuple[str, ...]) -> list[str]:
        """재시작한 봇이 checks 의 시각마다 확인한다. 그사이 돈 잡의 이름을 돌려준다."""
        self.ran = []

        async def go(sf):
            deps = SimpleNamespace(session_factory=sf)
            client = SimpleNamespace(discord_state=lambda: self.discord)
            client.scheduler = started = scheduler.start_scheduler(client, deps)
            started.pause()
            for job in started.get_jobs():
                if job.id not in (*only, "catch_up"):
                    job.remove()
            try:
                for self.now in checks:
                    before = {j.id: j.next_run_time for j in started.get_jobs()}
                    await scheduler._run_once(
                        "catch_up", scheduler.run_catch_up_job, client, deps
                    )
                    for job in started.get_jobs():
                        if job.next_run_time != before[job.id]:
                            run = scheduler._run_once(
                                job.id, self.job(job.id), client, deps
                            )
                            await asyncio.gather(run, return_exceptions=True)
            finally:
                scheduler.shutdown(started)

        bot(self.url, go)
        return self.ran


@pytest.fixture
def bots(user_db, monkeypatch):
    return _Bots(user_db, monkeypatch)


def _later(minutes: int) -> datetime:
    return FRIDAY + timedelta(minutes=minutes)


def test_missed_job_runs_once(bots):
    assert bots.boot(FRIDAY, _later(10), only=("sunday",)) == ["sunday"]
    assert bots.boot(_later(20), only=("sunday",)) == []


def test_failed_job_is_retried_three_times_even_across_restarts(bots):
    """잡이 봇을 죽이면 재시작마다 다시 돌아 Railway 의 재시작 횟수를 다 쓴다."""
    bots.failing = {"exp_snapshot"}
    only = ("exp_snapshot",)
    assert bots.boot(FRIDAY, _later(10), only=only) == ["exp_snapshot"] * 2
    assert bots.boot(_later(20), _later(30), only=only) == ["exp_snapshot"]
    # 다음 날의 예정은 새로 센다
    assert bots.boot(_later(24 * 60), only=only) == ["exp_snapshot"]


def test_nothing_runs_before_discord_is_ready(bots):
    bots.discord = "starting"
    assert bots.boot(FRIDAY, only=("sunday",)) == []
    bots.discord = "ok"
    assert bots.boot(_later(10), only=("sunday",)) == ["sunday"]


def test_switch_is_read_again_before_catching_up(bots, user_db):
    """뜰 때 DB 를 못 읽었으면 꺼 둔 기능이 켜진 것으로 보인다 (#156)."""
    insert(user_db, "notice_state", [{"category": "switch:sunday"}])
    switches._off = {}
    assert bots.boot(FRIDAY, only=("sunday", "exp_snapshot")) == ["exp_snapshot"]


# ── 이미 보낸 알림 ──────────────────────────────────────────────────
# 정시 알림은 test_scheduler_alert.py 의 test_a_bot_that_died_halfway_leaves_only_the_rest 가 본다.


def test_sunday_that_died_while_sending_is_not_sent_again(user_db, monkeypatch):
    insert(
        user_db,
        "channel_settings",
        [{"guild_id": 1, "channel_id": 100 + n, "sunday_alert": True} for n in (1, 2)],
    )
    event = service.SundayEvent(
        title="썬데이", url="", thumbnail_url=None, period_text=""
    )

    async def events(nexon, now):
        return [event]

    monkeypatch.setattr(scheduler.service, "select_sunday_events", events)
    sent: list[int] = []

    class _Channel:
        def __init__(self, channel_id):
            self.id = channel_id

        async def send(self, **kwargs):
            if sent:
                raise asyncio.CancelledError  # 보내다 죽었다
            sent.append(self.id)

    client = SimpleNamespace(get_channel=_Channel)

    async def run(sf):
        deps = SimpleNamespace(session_factory=sf, nexon=None, unmarked_sundays=set())
        job = "sunday", scheduler.run_sunday_job
        with pytest.raises(asyncio.CancelledError):
            await scheduler._run_once(*job, client, deps)
        assert await scheduler.last_runs(sf) == {}  # 놓친 잡이라 다시 돈다
        deps.unmarked_sundays.clear()  # 새로 뜬 봇의 메모리
        await scheduler._run_once(*job, client, deps)

    bot(user_db, run)
    assert len(sent) == 1
