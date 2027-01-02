"""강화 운의 지난 1년 기록 미리 받기 (#400)."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from apscheduler.triggers.cron import CronTrigger

from maple_mate import main
from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.status import Missing
from maple_mate.compare import data, luck_fill, luck_wait, people, warm
from maple_mate.guilds import cleanup
from maple_mate.history import luck, service
from maple_mate.history.luck import State
from maple_mate.nexon import client
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler
from maple_mate.plan import post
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


async def _progress(server, user_id: int = 1) -> luck_fill.Progress:
    return (await luck_fill.progress(server.deps, [user_id]))[user_id]


def _asked(server, user_id: int = 1) -> list[str]:
    return [day for key, _, day in server.nexon.history if key == personal_key(user_id)]


def _day(clock, ago: int) -> str:
    return (clock.now.date() - timedelta(days=ago)).isoformat()


def _break(server, monkeypatch, broken) -> None:
    """broken(날짜) 가 참인 동안 그 날짜의 기록은 넥슨이 늘 오류로 답한다."""
    answer = server.nexon._history

    async def history(request):
        answered = await answer(request)
        if not broken(request.url.params["date"]):
            return answered
        error = {"error": {"name": "OPENAPI00001", "message": "x"}}
        return httpx.Response(500, json=error)

    monkeypatch.setattr(server.nexon, "_history", history)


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
    assert await _progress(empty) == (200, 363, State.LIMITED)

    # 화면이 다시 눌리거나 봇이 다시 떠도 그날은 더 받지 않는다
    await _start(empty)
    luck_fill._paused.clear()
    clock.now += timedelta(hours=11, minutes=35)
    await _run(empty)
    assert len(_asked(empty)) == 200
    assert await _progress(empty) == (200, 363, State.LIMITED)

    clock.now += timedelta(minutes=30)  # 0시 5분
    assert await _progress(empty) == (200, 363, State.FILLING)
    await _run(empty)
    asked = Counter(_asked(empty))
    assert set(asked) == {_day(clock, ago) for ago in range(365)}
    assert set(asked.values()) == {1}
    assert isinstance(data._values["luck", 1].value, data.Luck)
    assert sorted(done) == [1, 2, 3]
    assert await _progress(empty) == (363, 363, State.DONE)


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


async def test_it_stops_when_the_others_used_more_than_their_share(empty):
    """스케줄러를 아주 여러 번 새로고침한 사람. 남은 100번은 소식과 스케줄러가 쓴다."""
    empty.deps.nexon._called[personal_key(1)] = 850
    await _start(empty)
    assert len(_asked(empty)) == 50
    assert await _progress(empty) == (50, 363, State.LIMITED)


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
        assert await _progress(empty) == (0, 363, State.LIMITED)


async def test_a_key_over_its_limit_waits_for_the_next_day(empty, clock, monkeypatch):
    """회차마다 다시 부르지 않는다. 한도가 자정에 풀리는지는 몰라, 0시대에 또 걸리면 다음 회차가 다시 본다."""
    monkeypatch.setitem(_ERRORS, "OPENAPI00007", 429)
    del empty.targets[Realm.MAIN][1:]
    empty.nexon.fail[personal_key(1)] = "OPENAPI00007"
    await _run(empty)
    calls = len(_asked(empty))
    assert calls > 0
    for _ in range(3):
        clock.now += timedelta(minutes=30)
        await _run(empty)
        await _start(empty)
    assert len(_asked(empty)) == calls
    assert await _progress(empty) == (0, 363, State.LIMITED)

    clock.now = clock.now.replace(hour=0, minute=5) + timedelta(days=1)
    await _run(empty)
    assert len(_asked(empty)) > calls
    assert (await _progress(empty)).state is State.LIMITED
    empty.nexon.fail.clear()
    clock.now += timedelta(minutes=30)
    await _run(empty)
    assert await _progress(empty) == (363, 363, State.DONE)


async def test_a_new_key_does_not_wait_for_the_old_one(empty, monkeypatch):
    monkeypatch.setitem(_ERRORS, "OPENAPI00007", 429)
    empty.nexon.fail[personal_key(1)] = "OPENAPI00007"
    await _start(empty)
    empty.nexon.fail.clear()
    await _start(empty, again=True)  # 키를 등록한 화면이 부르는 대로
    assert await _progress(empty) == (363, 363, State.DONE)


async def test_the_calls_of_a_key_start_over_at_midnight(empty, clock):
    nexon, key = empty.deps.nexon, personal_key(1)
    for _ in range(2):
        await nexon.starforce_history(key, _day(clock, 3))
    assert nexon.calls_today(key) == 2
    clock.now += timedelta(hours=12)  # 0시
    assert nexon.calls_today(key) == 0
    await nexon.starforce_history(key, _day(clock, 3))
    assert nexon.calls_today(key) == 1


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
    empty.nexon.latency = 0.02
    first = await _press(empty, 2)
    assert first.result["embed"].description.startswith(texts.LUCK_FILLING)
    assert set(luck_fill._tasks) == {2, 3}
    await _press(empty, 2, at=60)  # 받는 중에 또 눌러도 겹치지 않는다
    await asyncio.wait(list(luck_fill._tasks.values()))
    assert sorted(done) == [2, 3] and luck_fill._tasks == {}
    for uid in (2, 3):
        assert max(Counter(_asked(empty, uid)).values()) == 1
        assert len(_asked(empty, uid)) == 363
    assert len(_asked(empty, 1)) == 1  # 오늘 것만
    [card] = files((await _press(empty, 2, at=120)).result)
    assert card.filename == "compare.webp" and luck_fill._tasks == {}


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
    answer, stopped = empty.nexon._history, asyncio.Event()

    async def history(request):
        broken = len(empty.nexon.history) >= 100 and not stopped.is_set()
        empty.nexon.fail = {personal_key(1): "OPENAPI00001"} if broken else {}
        return await answer(request)

    monkeypatch.setattr(empty.nexon, "_history", history)
    task = luck_fill.start(empty.deps, 1)
    while 1 not in luck_fill._paused:
        await asyncio.sleep(0.001)
    got, _, state = await _progress(empty)
    assert 99 <= got <= 101 and state is State.RETRYING
    stopped.set()
    while (now := await _progress(empty)).done == got:
        assert now.state is State.RETRYING  # 다시 하나를 받기까지는 멈춘 것이다
        await asyncio.sleep(0.001)
    assert now.state is State.FILLING
    await task
    assert await _progress(empty) == (363, 363, State.DONE)
    # 멈추기 전에 실패한 날과, 그때 함께 부르고 있던 날만 다시 묻는다
    assert 364 <= len(_asked(empty)) <= 363 + 6 + luck._LANES
    assert done == [1] and "OPENAPI00001" in caplog.text


@pytest.mark.parametrize(
    ("code", "state"),
    [
        ("OPENAPI00010", State.MAINTENANCE),
        ("OPENAPI00011", State.MAINTENANCE),
        ("OPENAPI00001", State.RETRYING),
    ],
)
async def test_progress_tells_maintenance_from_a_failure(
    empty, monkeypatch, code, state
):
    monkeypatch.setitem(_ERRORS, code, 503)
    empty.nexon.fail[personal_key(1)] = code
    await _start(empty)
    assert await _progress(empty) == (0, 363, state)
    if state is State.MAINTENANCE:  # 다른 날을 불러도 같다
        assert len(_asked(empty)) <= luck._LANES


async def test_a_day_that_always_fails_is_left_out(empty, clock, monkeypatch, done):
    """나머지를 다 받아 순위에 선다. 세 번 실패한 날은 다음 날 다시 묻는다."""
    monkeypatch.setattr(luck_fill, "_AGAIN", (0, 0))
    bad = {_day(clock, ago) for ago in (40, 200)}
    _break(empty, monkeypatch, bad.__contains__)
    await _start(empty)
    assert await _progress(empty) == (361, 363, State.DONE)
    assert done == [1] and luck_fill._paused == {}
    for _ in range(2):
        clock.now += timedelta(minutes=30)
        await _run(empty)
        assert isinstance(data._values["luck", 1].value, data.Luck)
    asked = Counter(_asked(empty))
    assert {day: n for day, n in asked.items() if n > 2} == dict.fromkeys(bad, 3)

    clock.now = clock.now.replace(hour=0, minute=35) + timedelta(days=1)
    bad.clear()
    await _run(empty)
    assert await _progress(empty) == (363, 363, State.DONE)


async def test_one_try_goes_past_a_day_that_always_fails(empty, clock, monkeypatch):
    """화면이 다시 시작한 것은 처음의 둘이 모두 실패해야 그만둔다. 맨 앞의 날짜 하나가 나머지를 막지 않는다."""
    _break(empty, monkeypatch, _day(clock, 2).__eq__)
    await _start(empty, once=True)
    assert await _progress(empty) == (362, 363, State.DONE)


async def test_a_day_that_cannot_be_stored_is_left_out(empty, clock, monkeypatch, done):
    monkeypatch.setattr(luck_fill, "_AGAIN", (0, 0))
    store, bad = service._store_records, clock.now.date() - timedelta(days=40)

    async def refuse(session_factory, account, day, *args):
        if day == bad:
            raise ValueError("비밀")
        return await store(session_factory, account, day, *args)

    monkeypatch.setattr(service, "_store_records", refuse)
    await _start(empty)
    assert await _progress(empty) == (362, 363, State.DONE)
    assert done == [1]


async def test_too_many_failing_days_are_not_done(empty, clock, monkeypatch, done):
    monkeypatch.setattr(luck_fill, "_AGAIN", (0, 0))
    bad = {_day(clock, ago) for ago in range(40, 46)}
    _break(empty, monkeypatch, bad.__contains__)
    for _ in range(3):
        await _run(empty)
        clock.now += timedelta(minutes=30)
    assert (await _progress(empty)).state is State.RETRYING
    assert done == [] and data._values["luck", 1].value is Missing.LOADING
    # 화면이 끝없이 받는 중으로 보이지 않는다
    click = await _press(empty, 1)
    first, bar = click.result["embed"].description.split("\n")
    assert first == texts.LUCK_STOPPED and bar.endswith("**12%**")


async def test_an_outage_leaves_no_day_out(empty, clock, monkeypatch):
    """넥슨이 멈췄으면 몇 날만 불러 보고 그만둔다. 돌아오면 그날 안에 모두 받는다."""
    monkeypatch.setattr(luck_fill, "_AGAIN", (0, 0))
    empty.nexon.fail[personal_key(1)] = "OPENAPI00001"
    for _ in range(3):
        before = len(_asked(empty))
        await _start(empty, again=True)
        assert len(_asked(empty)) - before <= 3 * (6 + luck._LANES)
    empty.nexon.fail.clear()
    await _start(empty, again=True)
    assert await _progress(empty) == (363, 363, State.DONE)


async def test_a_value_does_not_wait_for_a_failing_day(empty, clock, monkeypatch):
    """봇이 다시 떠서 어느 날이 실패하는지 잊었어도 그날만 빼고 값을 낸다. 오늘 것이 실패하면 값도 없다."""
    bad = {_day(clock, 40)}
    _break(empty, monkeypatch, bad.__contains__)
    await _start(empty)
    luck._failures.clear()
    people = await data.participants(empty.deps, empty.guild)
    me = people[Realm.MAIN][0]
    got = await data.refresh(empty.deps, me, "luck")
    assert isinstance(got.value, data.Luck)
    bad.add(_day(clock, 0))
    data._values.clear()
    clock.now += timedelta(minutes=10)
    got = await data.refresh(empty.deps, me, "luck")
    assert got.value is Missing.UNAVAILABLE


async def test_a_screen_does_not_restart_what_just_failed(empty, clock):
    empty.nexon.fail[personal_key(1)] = "OPENAPI00001"
    await _start(empty)
    calls = len(empty.nexon.history)
    await _start(empty)
    assert len(empty.nexon.history) == calls
    clock.now += timedelta(minutes=10)
    assert (await _progress(empty)).state is State.RETRYING
    empty.nexon.fail.clear()
    await _start(empty)
    assert len(set(_asked(empty))) == 363


async def test_a_person_without_a_key_has_no_progress(empty):
    await _progress(empty)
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


# ── 켜지고 꺼질 때 ──────────────────────────────────────────────────────────


@pytest.fixture
def ready_bot(empty, monkeypatch):
    async def nothing(*args):
        pass

    monkeypatch.setattr(cleanup, "sync", nothing)
    monkeypatch.setattr(post, "sync", nothing)
    monkeypatch.setattr(MapleMateBot, "guilds", [empty.guild])
    return MapleMateBot(deps=empty.deps, dev_guild_id=None)


async def test_a_bot_that_is_back_goes_on_at_once(empty, clock, ready_bot):
    """받다 만 사람만 잇고, 기다리지도 값을 계산하지도 않는다. 값은 2분 뒤의 회차가 낸다."""
    for ago in range(2, 365):
        day = clock.now.date() - timedelta(days=ago)
        empty.stored[empty.cipher.account_key(personal_key(3)), day] = clock.now, []
    await ready_bot.on_ready()
    assert set(luck_fill._tasks) == {1, 2} and empty.nexon.history == []
    await asyncio.wait(list(luck_fill._tasks.values()))
    assert [len(_asked(empty, uid)) for uid in (1, 2, 3)] == [363, 363, 0]
    assert data._values == {}
    await ready_bot.on_ready()  # 연결이 끊겼다 다시 붙었다
    assert luck_fill._tasks == {}


async def test_a_bot_without_its_db_still_gets_ready(
    empty, ready_bot, monkeypatch, caplog
):
    async def broken(*args):
        raise OSError("비밀")

    monkeypatch.setattr(people, "participants", broken)
    await ready_bot.on_ready()
    assert "OSError" in caplog.text and "비밀" not in caplog.text
    empty.deps.config.luck_backfill = False
    caplog.clear()
    await ready_bot.on_ready()
    assert caplog.text == ""


async def test_filling_stops_before_the_connection_closes(empty, monkeypatch):
    """강화 기록을 받는 일과, 그동안의 화면을 고치는 일."""
    empty.nexon.latency = 0.02
    order = []

    def running() -> tuple[bool, int]:
        return bool(luck_fill._tasks), len(luck_wait._watches)

    class Bot:
        def __init__(self, **options):
            pass

        async def start(self, token):
            await _press(empty, 1)
            while len(empty.nexon.history) < 10:
                await asyncio.sleep(0.001)
            raise RuntimeError("끊김")

        def is_closed(self):
            return False

        async def close(self):  # 회차를 멈춘다. 뒤에 멈추면 그사이 다시 시작할 수 있다
            order.append(("bot", *running()))

    async def aclose():
        order.append(("nexon", *running()))

    async def dispose():
        order.append(("db", *running()))

    stop = luck_fill.stop

    async def stop_filling():
        # 기다리는 화면이 먼저 끝나야 받는 일을 다시 시작하지 않는다
        order.append(("fill", *running()))
        await stop()

    monkeypatch.setattr(luck_fill, "stop", stop_filling)
    server = SimpleNamespace(serve=asyncio.Event().wait, should_exit=False)
    health = SimpleNamespace(errors=logging.NullHandler())
    app = SimpleNamespace(state=SimpleNamespace(health=health))
    monkeypatch.setattr(empty.deps.nexon, "aclose", aclose)
    engine = SimpleNamespace(dispose=dispose)
    monkeypatch.setattr(main, "build_deps", lambda config: (empty.deps, engine))
    monkeypatch.setattr(main, "MapleMateBot", Bot)
    monkeypatch.setattr(main, "create_app", lambda deps: app)
    monkeypatch.setattr(main, "make_server", lambda app, port: server)
    config = SimpleNamespace(
        operator_token="t" * 32,
        switch_token=None,
        dev_guild_id=None,
        discord_bot_token="x",
    )
    with pytest.raises(RuntimeError, match="끊김"):
        await main.serve(config)
    assert order == [
        ("bot", True, 1),
        ("fill", True, 0),
        ("nexon", False, 0),
        ("db", False, 0),
    ]
