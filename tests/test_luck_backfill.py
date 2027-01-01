"""강화 운의 지난 1년 기록 미리 받기 (#400)."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from apscheduler.triggers.cron import CronTrigger

from maple_mate.bot.status import Missing
from maple_mate.compare import data, warm
from maple_mate.history import service
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler
from maple_mate.registration.realm import Realm

from .compare_helpers import _ERRORS, LUCKY, personal_key


@pytest.fixture
def clock(monkeypatch):
    """`clock.now` 를 바꾸면 날이 바뀐다. 시각은 낮 12시부터다."""
    shown = SimpleNamespace(
        now=datetime.now(KST).replace(hour=12, minute=0, second=0, microsecond=0)
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return shown.now.astimezone(tz)

    for module in (warm, data, service):
        monkeypatch.setattr(module, "datetime", Clock)
    return shown


@pytest.fixture
def empty(server):
    """세 명이 참여했고 지난 기록을 하나도 받지 않았다."""
    server.fill(3)
    server.unfilled = {1, 2, 3}
    for uid in (1, 2, 3):
        server.strengthen(uid, *LUCKY)
    return server


async def _run(server, *guilds) -> None:
    bot = SimpleNamespace(guilds=guilds or [server.guild])
    await warm.run_luck_job(bot, server.deps)


def _asked(server, user_id: int = 1) -> list[str]:
    return [day for key, _, day in server.nexon.history if key == personal_key(user_id)]


def _day(clock, ago: int) -> str:
    return (clock.now.date() - timedelta(days=ago)).isoformat()


async def test_two_hundred_days_a_day_from_the_latest(empty, clock):
    await _run(empty)
    for uid in (1, 2, 3):
        assert _asked(empty, uid) == [_day(clock, ago) for ago in range(2, 202)]
    assert {kind for _, kind, _ in empty.nexon.history} == {"starforce"}

    # 봇이 다시 떠도 그날은 더 받지 않는다
    data._values.clear()
    clock.now += timedelta(hours=11, minutes=35)
    await _run(empty)
    assert len(_asked(empty)) == 200
    assert data._values["luck", 1].value is Missing.LOADING

    clock.now += timedelta(minutes=30)  # 0시 5분
    await _run(empty)
    asked = Counter(_asked(empty))
    assert set(asked) == {_day(clock, ago) for ago in range(365)}
    assert set(asked.values()) == {1}
    assert isinstance(data._values["luck", 1].value, data.Luck)


async def test_a_full_year_is_not_asked_again(server, clock):
    server.fill(2)
    server.strengthen(1, *LUCKY)
    await _run(server)
    assert _asked(server) == _asked(server, 2) == [_day(clock, 0)]
    assert isinstance(data._values["luck", 1].value, data.Luck)
    clock.now += timedelta(minutes=30)
    await _run(server)
    assert _asked(server) == [_day(clock, 0)] * 2  # 오늘 것만 다시 받아 계산해 둔다


@pytest.mark.parametrize("stop", ["off", "leave"])
async def test_it_stops_before_the_next_twenty_days(empty, monkeypatch, stop):
    answer = empty.nexon._history

    async def history(request):
        if len(empty.nexon.history) == 30:
            if stop == "off":
                empty.luck_off.add(1)
            else:
                empty.has_key.discard(1)
        return await answer(request)

    monkeypatch.setattr(empty.nexon, "_history", history)
    monkeypatch.setattr(warm, "_LUCK_AT_ONCE", 1)
    del empty.targets[Realm.MAIN][1:]
    await _run(empty)
    assert len(_asked(empty)) == 40
    assert ("luck", 1) not in data._values


async def test_a_changed_key_is_not_used_again(empty, monkeypatch):
    """받은 것을 적으려는데 키가 바뀌어 있다."""
    store, kept = service._store_records, []

    async def refuse(session_factory, account, day, *args):
        if len(kept) == 5:
            empty.has_key.discard(1)
            return False
        kept.append(day)
        return await store(session_factory, account, day, *args)

    monkeypatch.setattr(service, "_store_records", refuse)
    del empty.targets[Realm.MAIN][1:]
    await _run(empty)
    assert (len(_asked(empty)), len(kept)) == (6, 5)


@pytest.mark.parametrize("code", ["OPENAPI00005", "OPENAPI00007"])
async def test_a_refused_key_ends_only_that_person(empty, monkeypatch, caplog, code):
    """죽은 키와 하루 한도."""
    monkeypatch.setitem(_ERRORS, "OPENAPI00007", 429)
    empty.nexon.fail[personal_key(1)] = code
    await _run(empty)
    assert len(set(_asked(empty))) == 1
    assert len(_asked(empty, 2)) == len(_asked(empty, 3)) == 200
    assert code in caplog.text and personal_key(1) not in caplog.text


async def test_everyone_once_if_it_is_on_somewhere(empty, monkeypatch):
    """1번은 두 서버, 2번은 한 서버에서만 켰고 3번은 모두 껐다."""
    other = SimpleNamespace(id=2, chunked=True, get_member=empty.guild.get_member)
    off = {1: {2, 3}, 2: {1, 3}}

    async def luck_off(session_factory, guild_id):
        return off[guild_id]

    monkeypatch.setattr("maple_mate.compare.people.luck_off", luck_off)
    await _run(empty, empty.guild, other)
    assert [len(_asked(empty, uid)) for uid in (1, 2, 3)] == [200, 200, 0]


async def test_people_sharing_a_key_ask_each_day_once(empty, clock, monkeypatch):
    """1번과 2번이 같은 키를 등록했다. 하루 몫도 그 키로 한 번이다."""
    real = personal_key
    monkeypatch.setattr(
        "tests.compare_helpers.personal_key", lambda uid: real(1 if uid == 2 else uid)
    )
    await _run(empty)
    assert _asked(empty, 1) == [_day(clock, ago) for ago in range(2, 202)]


async def test_people_who_left_are_not_read(empty):
    del empty.members[2]
    await _run(empty)
    assert _asked(empty, 2) == [] and len(_asked(empty, 3)) == 200


async def test_the_switch_stops_every_call(empty):
    empty.deps.config.luck_backfill = False
    await _run(empty)
    assert empty.nexon.history == [] and data._values == {}


async def test_no_call_is_made_while_a_screen_waits_for_the_year(empty):
    await _run(empty)
    calls = len(empty.nexon.history)
    people = await data.participants(empty.deps, empty.guild)
    for player in people[Realm.MAIN]:
        got = await data.refresh(empty.deps, player, "luck")
        assert got.value is Missing.LOADING
    assert len(empty.nexon.history) == calls


async def test_it_keeps_off_the_other_jobs():
    """정시와 04시대, 다른 잡의 분에는 시작하지 않는다. 처음 한 번은 봇이 뜨고 2분 뒤다."""
    started = scheduler.start_scheduler(object(), object())
    try:
        job = started.get_job("luck_backfill")
        wait = job.next_run_time - datetime.now(KST)
        assert timedelta(minutes=1) < wait <= timedelta(minutes=2)
        at, seen = datetime(2027, 1, 2, tzinfo=KST), set()
        while at < datetime(2027, 1, 3, tzinfo=KST):
            at = job.trigger.get_next_fire_time(at, at)
            seen.add((at.hour, at.minute))
            at += timedelta(minutes=1)
        assert {minute for _, minute in seen} == {5, 35}
        assert {hour for hour, _ in seen} == set(range(24)) - {4}
        assert isinstance(job.trigger, CronTrigger)
    finally:
        scheduler.shutdown(started)
