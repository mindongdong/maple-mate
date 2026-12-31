"""배포로 봇 두 개가 함께 떠 있어도 썬데이가 한 번만 나간다. 실제 Postgres의 잠금과 표시로 본다 (#380)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import text

from maple_mate import switches
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler

from .helpers import bot, fetch, insert

pytestmark = pytest.mark.db

FRIDAY = datetime(2026, 12, 18, 10, 10, tzinfo=KST)
SUNDAY = {
    "title": "썬데이 메이플",
    "url": "https://maplestory.nexon.com/News/Event/1",
    "date_event_start": "2026-12-20T00:00+09:00",
    "date_event_end": "2026-12-20T23:59+09:00",
}


class _Bot:
    """디스코드와 넥슨. 채널에 보내는 동안 멈춰 있게 할 수 있다."""

    def __init__(self):
        self.sent = 0
        self.unmarked_sundays: set[str] = set()
        self.sending, self.go = asyncio.Event(), asyncio.Event()
        self.go.set()

    async def notice_event(self):
        return [SUNDAY]

    def get_channel(self, channel_id):
        return self

    async def send(self, *, embeds):
        self.sending.set()
        await self.go.wait()
        self.sent += 1


@pytest.fixture
def channel_db(user_db, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return FRIDAY

    monkeypatch.setattr(scheduler, "datetime", Clock)
    row = {"guild_id": 1, "channel_id": 100, "sunday_alert": True}
    insert(
        user_db, "channel_settings", [row | {"notice_alert": False, "exp_alert": False}]
    )
    return user_db


def _run(sf, who: _Bot):
    deps = SimpleNamespace(
        session_factory=sf, nexon=who, unmarked_sundays=who.unmarked_sundays
    )
    return scheduler._run_once("sunday", scheduler.run_sunday_job, who, deps)


def _week(url: str) -> list[tuple]:
    return fetch(
        url, "SELECT last_identifier FROM notice_state WHERE category = 'sunday'"
    )


def test_two_bots_at_the_same_time_send_once(channel_db):
    async def work(sf):
        old, new = _Bot(), _Bot()
        old.go.clear()
        sending = asyncio.create_task(_run(sf, old))
        await asyncio.wait_for(old.sending.wait(), 10)
        await _run(sf, new)  # 옛 봇이 보내는 동안 새 봇의 회차가 온다
        old.go.set()
        await sending
        await _run(sf, new)  # 옛 봇이 끝난 뒤 새 봇의 다음 회차
        return old.sent, new.sent

    assert bot(channel_db, work) == (1, 0)
    assert _week(channel_db) == [("2026-W51",)]


def test_a_week_the_old_bot_sent_is_not_sent_again(channel_db):
    insert(
        channel_db,
        "notice_state",
        [{"category": "sunday", "last_identifier": "2026-W51"}],
    )

    async def work(sf):
        new = _Bot()
        await _run(sf, new)
        return new.sent

    assert bot(channel_db, work) == 0


def test_a_bot_that_dies_before_sending_leaves_the_week_to_the_next(channel_db):
    async def work(sf):
        old, new = _Bot(), _Bot()
        old.go.clear()
        sending = asyncio.create_task(_run(sf, old))
        await asyncio.wait_for(old.sending.wait(), 10)
        sending.cancel()
        await asyncio.gather(sending, return_exceptions=True)
        await _run(sf, new)
        return old.sent, new.sent

    assert bot(channel_db, work) == (0, 1)
    assert _week(channel_db) == [("2026-W51",)]


def test_a_switch_that_was_off_on_the_day_sends_at_the_next_look(
    channel_db, monkeypatch
):
    """매시 본다. 꺼 둔 동안의 회차는 늦은 잡이나 놓친 잡이 아니고, 켠 뒤의 회차가 보낸다 (#156)."""
    clock = {"now": FRIDAY}

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock["now"]

    monkeypatch.setattr(scheduler, "datetime", Clock)
    monkeypatch.setattr(switches, "datetime", Clock)
    clock_since = FRIDAY - timedelta(days=1)

    async def work(sf):
        who = _Bot()
        started = scheduler.start_scheduler(who, SimpleNamespace(session_factory=sf))
        started.pause()

        async def looks() -> tuple[str, bool]:
            runs, now = await scheduler.last_runs(sf), clock["now"]
            states = scheduler.job_states(started, runs, clock_since, now)
            missed = scheduler.missed_jobs(started, runs, now)
            return states["sunday"]["state"], "sunday" in missed

        try:
            await switches.change(sf, "sunday", on=False)
            for hour in range(3):  # 10:10, 11:10, 12:10
                clock["now"] = FRIDAY + timedelta(hours=hour)
                await _run(sf, who)
            clock["now"] += timedelta(minutes=20)
            assert await looks() == ("off", False)
            await switches.change(sf, "sunday", on=True)
            assert (*await looks(), who.sent) == ("ok", False, 0)
            clock["now"] = FRIDAY + timedelta(hours=3)
            await _run(sf, who)
            await _run(sf, who)
        finally:
            scheduler.shutdown(started)
        return who.sent

    assert bot(channel_db, work) == 1


def test_a_week_that_cannot_be_marked_is_sent_once_and_marked_later(channel_db):
    refuse = (
        "CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql"
        " AS $$ BEGIN RAISE EXCEPTION 'no space'; END $$",
        "CREATE TRIGGER refuse BEFORE INSERT OR UPDATE ON notice_state FOR EACH ROW"
        " WHEN (NEW.category = 'sunday') EXECUTE FUNCTION refuse()",
    )

    async def work(sf):
        async with sf() as session:
            for sql in refuse:
                await session.execute(text(sql))
            await session.commit()
        who = _Bot()
        await _run(sf, who)
        await _run(sf, who)
        assert who.sent == 1
        async with sf() as session:
            await session.execute(text("DROP TRIGGER refuse ON notice_state"))
            await session.commit()
        await _run(sf, who)
        return who.sent

    assert bot(channel_db, work) == 1
    assert _week(channel_db) == [("2026-W51",)]
    rows = fetch(channel_db, "SELECT error_type, command, detail FROM error_log")
    assert len(rows) == 2
    assert all(row[:2] == ("internal", "썬데이") for row in rows)
    assert not any("no space" in row[2] or "notice_state" in row[2] for row in rows)
