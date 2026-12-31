"""배포로 봇 두 개가 함께 떠 있어도 썬데이가 한 번만 나간다. 실제 Postgres의 잠금과 표시로 본다 (#380)."""

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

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
    deps = SimpleNamespace(session_factory=sf, nexon=who)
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
