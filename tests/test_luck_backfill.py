"""강화 운의 지난 1년 기록 미리 받기 (#400)."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from apscheduler.triggers.cron import CronTrigger

from maple_mate.bot.status import Missing
from maple_mate.compare import data, luck_fill, people, warm
from maple_mate.history import luck, service
from maple_mate.history.luck import State
from maple_mate.nexon import client
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler
from maple_mate.registration.realm import Realm

from .compare_helpers import _ERRORS, LUCKY, attempt, files, personal_key
from .test_compare_luck import _press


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

    for module in (warm, luck_fill, data, service, client):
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


async def _start(server, user_id: int = 1, **options) -> None:
    """바로 시작한 것이 끝날 때까지."""
    if task := luck_fill.start(server.deps, user_id, **options):
        await asyncio.wait([task])


async def _progress(server, monkeypatch, user_id: int = 1) -> luck_fill.Progress:
    """DB 의 두 조회를 메모리에 둔 것으로 바꾼다. 진짜 조회는 `tests/db/test_history_store.py` 가 본다."""

    async def ready_keys(session_factory, user_ids):
        return {
            uid: server.cipher.encrypt(personal_key(uid))
            for uid in user_ids
            if uid in server.has_key
        }

    async def count(session_factory, accounts, days):
        stored = [account for account, day in server.stored if day in days]
        return {account: stored.count(account) for account in accounts}

    monkeypatch.setattr(people, "ready_keys", ready_keys)
    monkeypatch.setattr(luck_fill, "count_stored_days", count)
    return (await luck_fill.progress(server.deps, [user_id]))[user_id]


def _asked(server, user_id: int = 1) -> list[str]:
    return [day for key, _, day in server.nexon.history if key == personal_key(user_id)]


def _day(clock, ago: int) -> str:
    return (clock.now.date() - timedelta(days=ago)).isoformat()


@pytest.fixture
def done(monkeypatch) -> list[int]:
    """다 받았다는 신호를 받은 유저."""
    told: list[int] = []

    async def on_done(user_id):
        told.append(user_id)

    monkeypatch.setattr(luck_fill, "on_done", on_done)
    return told


# ── 회차 ────────────────────────────────────────────────────────────────────


async def test_a_year_is_filled_at_once_from_the_latest(empty, clock, done):
    await _run(empty)
    for uid in (1, 2, 3):
        *past, today, yesterday = _asked(empty, uid)
        assert past == [_day(clock, ago) for ago in range(2, 365)]
        assert {today, yesterday} == {_day(clock, 0), _day(clock, 1)}  # 값을 낼 때
        assert isinstance(data._values["luck", uid].value, data.Luck)
    assert {kind for _, kind, _ in empty.nexon.history} == {"starforce"}
    assert sorted(done) == [1, 2, 3]

    # 봇이 다시 떠도 지난 날은 다시 받지 않고, 신호도 다시 오지 않는다
    data._values.clear()
    before = len(_asked(empty))
    clock.now += timedelta(minutes=30)
    await _run(empty)
    assert _asked(empty)[before:] == [_day(clock, 0)]
    assert len(done) == 3


async def test_the_rest_of_a_used_up_share_comes_the_next_day(
    empty, clock, done, monkeypatch
):
    monkeypatch.setattr(luck, "FILL_PER_DAY", 200)
    await _run(empty)
    assert _asked(empty) == [_day(clock, ago) for ago in range(2, 202)]
    assert data._values["luck", 1].value is Missing.LOADING and done == []
    assert await _progress(empty, monkeypatch) == (200, 363, State.LIMITED)

    # 화면이 다시 눌리거나 봇이 다시 떠도 그날은 더 받지 않는다
    await _start(empty)
    luck_fill._paused.clear()
    clock.now += timedelta(hours=11, minutes=35)
    await _run(empty)
    assert len(_asked(empty)) == 200
    assert await _progress(empty, monkeypatch) == (200, 363, State.LIMITED)

    clock.now += timedelta(minutes=30)  # 0시 5분
    assert await _progress(empty, monkeypatch) == (200, 363, State.FILLING)
    await _run(empty)
    asked = Counter(_asked(empty))
    assert set(asked) == {_day(clock, ago) for ago in range(365)}
    assert set(asked.values()) == {1}
    assert isinstance(data._values["luck", 1].value, data.Luck)
    assert sorted(done) == [1, 2, 3]
    assert await _progress(empty, monkeypatch) == (363, 363, State.DONE)


async def test_every_page_counts_toward_the_share(empty, monkeypatch):
    """하루에 1,000번 넘게 강화한 날은 쪽마다 한 번씩 부른다."""
    monkeypatch.setattr(luck, "FILL_PER_DAY", 200)
    calls = 0

    async def starforce_history(api_key, day):
        nonlocal calls
        calls += 3
        return [attempt(17, 18)] * 2500

    monkeypatch.setattr(empty.deps.nexon, "starforce_history", starforce_history)
    await _start(empty)
    # 둘이 함께 받고 있어 마지막 날의 뒤쪽은 넘길 수 있다
    assert 200 <= calls <= 200 + 2 * luck._LANES


async def test_it_stops_when_the_others_used_more_than_their_share(empty, monkeypatch):
    """스케줄러를 아주 여러 번 새로고침한 사람. 남은 100번은 소식과 스케줄러가 쓴다."""
    empty.deps.nexon._called[personal_key(1)] = 850
    await _start(empty)
    assert len(_asked(empty)) == 50
    assert await _progress(empty, monkeypatch) == (50, 363, State.LIMITED)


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
async def test_it_stops_at_once(empty, monkeypatch, stop):
    """강화 운을 끄거나 참여를 취소한다. 이미 부른 것 말고는 더 부르지 않는다."""
    answer = empty.nexon._history

    async def history(request):
        if len(empty.nexon.history) == 30:
            if stop == "off":
                empty.luck_off.add(1)
            else:
                empty.has_key.discard(1)
        return await answer(request)

    monkeypatch.setattr(empty.nexon, "_history", history)
    del empty.targets[Realm.MAIN][1:]
    await _run(empty)
    assert len(_asked(empty)) <= 30 + luck._LANES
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
    assert len(_asked(empty)) <= 5 + luck._LANES and len(kept) == 5


@pytest.mark.parametrize("code", ["OPENAPI00005", "OPENAPI00007"])
async def test_a_refused_key_ends_only_that_person(
    empty, monkeypatch, caplog, done, code
):
    """죽은 키와 하루 한도."""
    monkeypatch.setitem(_ERRORS, "OPENAPI00007", 429)
    empty.nexon.fail[personal_key(1)] = code
    await _run(empty)
    assert len(set(_asked(empty))) == luck._LANES
    assert len(_asked(empty, 2)) == len(_asked(empty, 3)) == 365
    assert code in caplog.text and personal_key(1) not in caplog.text
    assert sorted(done) == [2, 3]
    if code == "OPENAPI00007":
        assert await _progress(empty, monkeypatch) == (0, 363, State.LIMITED)


async def test_everyone_once_if_it_is_on_somewhere(empty, monkeypatch):
    """1번은 두 서버, 2번은 한 서버에서만 켰고 3번은 모두 껐다."""
    other = SimpleNamespace(id=2, chunked=True, get_member=empty.guild.get_member)
    off = {1: {2, 3}, 2: {1, 3}}

    async def luck_off(session_factory, guild_id):
        return off[guild_id]

    monkeypatch.setattr("maple_mate.compare.people.luck_off", luck_off)
    await _run(empty, empty.guild, other)
    assert [len(_asked(empty, uid)) for uid in (1, 2, 3)] == [365, 365, 0]


async def test_people_sharing_a_key_ask_each_day_once(empty, clock, monkeypatch, done):
    """1번과 2번이 같은 키를 등록했다. 하루 몫도 그 키로 한 번이고, 신호는 둘 다 받는다."""
    real = personal_key
    monkeypatch.setattr(
        "tests.compare_helpers.personal_key", lambda uid: real(1 if uid == 2 else uid)
    )
    await asyncio.gather(_start(empty, 1), _start(empty, 2))
    assert _asked(empty, 1) == [_day(clock, ago) for ago in range(2, 365)]
    assert sorted(done) == [1, 2]


async def test_people_who_left_are_not_read(empty):
    del empty.members[2]
    await _run(empty)
    assert _asked(empty, 2) == [] and len(_asked(empty, 3)) == 365


async def test_the_switch_stops_every_call(empty):
    empty.deps.config.luck_backfill = False
    await _run(empty)
    await _start(empty)
    assert empty.nexon.history == [] and data._values == {}


async def test_no_call_is_made_while_a_screen_waits_for_the_year(empty, monkeypatch):
    monkeypatch.setattr(luck, "FILL_PER_DAY", 200)
    await _run(empty)
    calls = len(empty.nexon.history)
    people = await data.participants(empty.deps, empty.guild)
    for player in people[Realm.MAIN]:
        got = await data.refresh(empty.deps, player, "luck")
        assert got.value is Missing.LOADING
    assert len(empty.nexon.history) == calls


# ── 바로 시작하기 ───────────────────────────────────────────────────────────


async def test_pressing_luck_starts_everyone_who_is_short(empty, done):
    """회차를 기다리지 않는다. 누른 사람에게는 바로 답하고, 다 받은 뒤 다시 누르면 순위가 나온다."""
    empty.unfilled = {2, 3}
    empty.nexon.latency = 0.001
    first = await _press(empty, 2)
    assert first.result["embed"].description == "별명2 님은 지난 강화를 받는 중이에요"
    assert set(luck_fill._tasks) == {2, 3}
    await _press(empty, 2, at=60)  # 받는 중에 또 눌러도 겹치지 않는다
    await asyncio.wait(list(luck_fill._tasks.values()))
    assert sorted(done) == [2, 3] and luck_fill._tasks == {}
    for uid in (2, 3):
        assert max(Counter(_asked(empty, uid)).values()) == 1
        assert len(_asked(empty, uid)) == 363
    assert len(_asked(empty, 1)) == 1  # 오늘 것만
    assert files((await _press(empty, 2, at=120)).result)
    assert luck_fill._tasks == {}


async def test_the_round_waits_for_what_has_already_started(empty, clock):
    started = luck_fill.start(empty.deps, 1)
    await asyncio.sleep(0)
    await _run(empty)
    assert started.done() and len(_asked(empty)) == 365
    assert set(Counter(_asked(empty)).values()) == {1}


async def test_who_is_off_or_has_not_joined_is_not_asked(empty):
    empty.luck_off.add(1)
    empty.targets[Realm.MAIN] = empty.targets[Realm.MAIN][:2]
    for uid in (1, 3):
        await _start(empty, uid)
    assert empty.nexon.history == []


async def test_a_failure_is_tried_again_where_it_stopped(
    empty, monkeypatch, done, caplog
):
    """넥슨의 오류 한 번으로 다음 회차까지 기다리지 않는다."""
    monkeypatch.setattr(luck_fill, "_AGAIN", (0.05,))
    answer = empty.nexon._history

    async def history(request):
        broken = len(empty.nexon.history) == 100
        empty.nexon.fail = {personal_key(1): "OPENAPI00001"} if broken else {}
        return await answer(request)

    monkeypatch.setattr(empty.nexon, "_history", history)
    task = luck_fill.start(empty.deps, 1)
    while 1 not in luck_fill._paused:
        await asyncio.sleep(0.001)
    got, _, state = await _progress(empty, monkeypatch)
    assert 99 <= got <= 101 and state is State.RETRYING
    await task
    assert await _progress(empty, monkeypatch) == (363, 363, State.DONE)
    # 실패한 날과, 그때 함께 부르고 있던 날만 다시 묻는다
    assert 364 <= len(_asked(empty)) <= 363 + luck._LANES
    assert done == [1] and "OPENAPI00001" in caplog.text


async def test_a_screen_does_not_restart_what_just_failed(empty, clock, monkeypatch):
    empty.nexon.fail[personal_key(1)] = "OPENAPI00001"
    await _start(empty)
    calls = len(empty.nexon.history)
    await _start(empty)
    assert len(empty.nexon.history) == calls
    clock.now += timedelta(minutes=10)
    assert (await _progress(empty, monkeypatch)).state is State.RETRYING
    empty.nexon.fail.clear()
    await _start(empty)
    assert len(set(_asked(empty))) == 363


async def test_a_person_without_a_key_has_no_progress(empty, monkeypatch):
    await _progress(empty, monkeypatch)
    empty.has_key.clear()
    assert await luck_fill.progress(empty.deps, [1, 2, 3]) == {}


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
