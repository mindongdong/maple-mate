"""정시 스케줄러 알림을 하루에 한 번만 — 다시 돌거나 겹친 잡, 바꾼 시각을 실제 Postgres 에서 (#183)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.database.core import make_engine, make_session_factory
from maple_mate.nexon.client import KST
from maple_mate.notification.scheduler import _run_once
from maple_mate.registration import key_state, service
from maple_mate.scheduler import broadcast, fetch
from maple_mate.scheduler import service as scheduler
from tests.test_key_notice import Bot
from tests.test_scheduler_home import _state

from .helpers import bot, insert
from .helpers import fetch as rows
from .test_accounts import (
    CIPHER,
    FRIEND,
    ME,
    T0,
    add_characters,
    add_profile,
    register_key,
)
from .test_auto_sync import Nexon

pytestmark = pytest.mark.db

_JOB = "scheduler_reminder", broadcast.run_scheduler_reminder_job
_MARKS = (
    "SELECT category FROM notice_state WHERE category LIKE 'scheduler:%' ORDER BY 1"
)
_EVENING = datetime(2026, 12, 28, 21, tzinfo=KST)


def subscribe(url: str, *users: int, hour: int = 21, enabled: bool = True) -> None:
    row = {"hour": hour, "enabled": enabled}
    insert(
        url,
        "user_scheduler_subscription",
        [{"discord_user_id": user, **row} for user in users],
    )


class Alerts:
    """두 사람이 21시 알림을 켰다. 잡은 봇이 쓰는 것과 같은 잠금(`_run_once`)으로 돈다."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.now = _EVENING
        self.bot = Bot()
        answer = _state("핑크빈", daily=2)
        self.nexon = Nexon()
        self.nexon.accounts = {ME: answer, FRIEND: answer}

    async def _job(self) -> None:
        engine = make_engine(self.url)
        deps = SimpleNamespace(
            nexon=self.nexon.client(),
            cipher=CIPHER,
            session_factory=make_session_factory(engine),
        )
        try:
            await _run_once(*_JOB, self.bot, deps)
        finally:
            await engine.dispose()

    def run(self, bots: int = 1) -> list[int]:
        """봇 여럿이 같은 시각의 잡을 함께 시작한다. 이번에 DM 을 받은 사람."""
        before = len(self.bot.dms)

        async def go() -> None:
            await asyncio.gather(*(self._job() for _ in range(bots)))

        asyncio.run(go())
        return [user for user, _ in self.bot.dms[before:]]


@pytest.fixture
def alerts(user_db, monkeypatch):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"o{user}")
    subscribe(user_db, ME, FRIEND)
    alerts = Alerts(user_db)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return alerts.now

    monkeypatch.setattr(broadcast, "datetime", Clock)
    fetch._loaded.clear()
    fetch._today.clear()
    return alerts


# ── 하루 한 번 ──────────────────────────────────────────────────────────────


def test_a_second_run_sends_nothing(alerts):
    """배포로 봇이 둘일 때 한쪽이 끝난 뒤 다른 쪽이 시작하면 잠금만으로는 막지 못한다."""
    assert sorted(alerts.run()) == [ME, FRIEND]
    asked = alerts.nexon.calls.copy()
    fetch._loaded.clear()
    assert alerts.run() == []
    assert alerts.nexon.calls == asked  # 받은 사람은 넥슨에도 다시 묻지 않는다


def test_two_bots_at_once_send_one_each(alerts):
    assert sorted(alerts.run(bots=3)) == [ME, FRIEND]


def test_a_bot_that_died_halfway_leaves_only_the_rest(alerts, monkeypatch):
    send = broadcast.send_alert

    async def die(*args, **kwargs):
        await send(*args, **kwargs)
        raise asyncio.CancelledError

    monkeypatch.setattr(broadcast, "send_alert", die)
    with pytest.raises(asyncio.CancelledError):
        alerts.run()
    monkeypatch.setattr(broadcast, "send_alert", send)
    [(first, _)] = alerts.bot.dms
    assert alerts.run() == [({ME, FRIEND} - {first}).pop()]


def test_a_later_hour_waits_for_the_next_day(alerts):
    alerts.run()
    bot(
        alerts.url,
        lambda sf: scheduler.set_subscription(sf, discord_user_id=ME, hour=23),
    )
    alerts.now = _EVENING.replace(hour=23)
    assert alerts.run() == []
    alerts.now += timedelta(days=1)
    assert alerts.run() == [ME]


def test_the_day_changes_at_midnight_in_korea(alerts):
    alerts.run()
    bot(
        alerts.url,
        lambda sf: scheduler.set_subscription(sf, discord_user_id=ME, hour=0),
    )
    alerts.now = datetime(2026, 12, 29, tzinfo=KST)
    assert alerts.run() == [ME]


def test_an_outage_notice_is_the_one_of_the_day(alerts):
    """장애 안내를 보낸 날에는 넥슨이 돌아와도 알림이 더 가지 않는다 (#186)."""
    working = alerts.nexon.accounts
    alerts.nexon.accounts = dict.fromkeys(working, "OPENAPI00011")
    assert sorted(alerts.run()) == [ME, FRIEND]
    alerts.nexon.accounts = working
    assert alerts.run() == []
    alerts.now += timedelta(days=1)
    assert sorted(alerts.run()) == [ME, FRIEND]


def test_a_blocked_dm_is_knocked_on_once(alerts):
    """막힌 것을 알면 다음 날에도 두드리지 않는다. 다시 켜기는 test_send_stops 가 본다 (#131)."""
    knocks, blocked = [], Bot(ME, FRIEND)

    def get_user(user):
        knocks.append(user)
        return blocked.get_user(user)

    alerts.bot = SimpleNamespace(get_user=get_user, dms=blocked.dms)
    for _ in range(3):
        alerts.run()
    assert sorted(knocks) == [ME, FRIEND]
    alerts.now += timedelta(days=1)
    alerts.run()
    assert len(knocks) == 2


# ── 받지 않는 사람 ──────────────────────────────────────────────────────────


def test_off_and_unusable_keys_are_not_asked(user_db, alerts):
    off, no_key, dead, no_profile = range(201, 205)
    add_profile(user_db, off)
    add_profile(user_db, no_key, None)
    add_profile(user_db, dead, key_invalid_at=T0)
    subscribe(user_db, off, enabled=False)
    subscribe(user_db, no_key, dead, no_profile)
    for user in (off, no_key, dead):
        add_characters(user_db, user, f"o{user}")
    assert sorted(alerts.run()) == [ME, FRIEND]
    assert {user for user, _ in alerts.nexon.calls} <= {ME, FRIEND}

    register_key(user_db, dead, f"new-{dead}")  # 새 키를 넣으면 다시 온다
    alerts.nexon.accounts[dead] = _state("별사탕", daily=1)
    assert alerts.run() == [dead]


@pytest.mark.parametrize("leave", ["turn off", "delete"])
def test_leaving_while_waiting_for_the_turn(alerts, leave):
    """그 시각의 구독을 읽은 뒤에 끄거나 키를 지웠다."""

    async def hook():
        engine = make_engine(alerts.url)
        sf = make_session_factory(engine)
        for user in (ME, FRIEND):
            if leave == "delete":
                await service.delete_user(sf, CIPHER, user)
            else:
                await scheduler.clear_subscription(sf, discord_user_id=user)
        await engine.dispose()

    alerts.nexon.before_answer = hook
    assert alerts.run() == [] and rows(alerts.url, _MARKS) == []


def test_a_key_that_dies_on_the_way(alerts, monkeypatch):
    monkeypatch.setattr(key_state, "on_dead", None)
    alerts.nexon.accounts[ME] = "OPENAPI00005"
    assert alerts.run() == [FRIEND]
    before = alerts.nexon.calls[ME, "scheduler/character-state"]
    alerts.now += timedelta(days=1)
    assert alerts.run() == [FRIEND]
    assert alerts.nexon.calls[ME, "scheduler/character-state"] == before == 1


# ── 보냈다는 표시 ───────────────────────────────────────────────────────────


def test_the_marks_are_gone_the_next_day(alerts):
    alerts.run()
    assert rows(alerts.url, _MARKS) == [(f"scheduler:{u}",) for u in (ME, FRIEND)]
    alerts.now = datetime(2026, 12, 29, tzinfo=KST)  # 0시에 받을 사람이 없어도 지운다
    alerts.run()
    assert rows(alerts.url, _MARKS) == []


def test_deleting_the_key_deletes_the_mark(alerts):
    alerts.run()
    bot(alerts.url, lambda sf: service.delete_user(sf, CIPHER, ME))
    assert rows(alerts.url, _MARKS) == [(f"scheduler:{FRIEND}",)]


def test_the_longest_id_fits(alerts):
    now = _EVENING
    longest = 2**63 - 1
    subscribe(alerts.url, longest)
    mark = scheduler.mark_alerted
    assert bot(alerts.url, lambda sf: mark(sf, longest, now)) is True
    assert bot(alerts.url, lambda sf: mark(sf, longest, now)) is False
