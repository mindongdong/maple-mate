"""지난 날짜의 스케줄러 값 받기 (#191) — 받는 날, 메모리, 하루 몫, 14일 전."""

# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta

import pytest

from maple_mate.nexon.client import KST
from maple_mate.registration import key_state
from maple_mate.scheduler import fetch, week

from .test_scheduler_fetch import ME, error, load, nexon  # noqa: F401

SATURDAY = datetime(2027, 1, 2, 15, 40, tzinfo=KST)
WEDNESDAY = date(2026, 12, 30)


@pytest.fixture
def clock(monkeypatch):
    """clock.at 이 지금이다."""

    class Clock(datetime):
        at = SATURDAY

        @classmethod
        def now(cls, tz=None):
            return cls.at

    monkeypatch.setattr(fetch, "datetime", Clock)
    return Clock


@pytest.fixture
def past(load, clock):
    """past(ocid, this=…, user_id=…) → 날짜마다의 값."""

    async def call(ocid="a", *, this=False, user_id=ME):
        days = week.days(clock.at.date(), this=this)
        got = await fetch.load_past(load.deps, user_id, ocid, days)
        return got if got is None else got.values

    return call


def _asked(nexon) -> list[str]:
    return [what for kind, what in nexon.calls if kind == "past"]


# ── 메이플의 한 주 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("weekday", range(7))  # 목요일부터
def test_last_week_is_always_seven_days(weekday):
    today = date(2026, 12, 31) + timedelta(days=weekday)
    last, this = week.days(today, this=False), week.days(today, this=True)
    assert last == [date(2026, 12, 24) + timedelta(days=i) for i in range(7)]
    assert this == [date(2026, 12, 31) + timedelta(days=i) for i in range(weekday)]
    assert (today - last[0]).days == 7 + weekday <= 13


# ── 부르는 수 ───────────────────────────────────────────────────────────────


async def test_last_week_is_seven_calls_once(past, nexon):
    got = await past()
    assert _asked(nexon) == [f"a 2026-12-{day}" for day in range(24, 31)]
    assert list(got) == week.days(SATURDAY.date(), this=False)
    assert await past() == got and len(_asked(nexon)) == 7
    await past(this=True)
    assert _asked(nexon)[7:] == ["a 2026-12-31", "a 2027-01-01"]
    assert nexon.count("state") == 0  # 오늘의 값은 묻지 않는다


async def test_only_my_characters_are_asked(past, nexon):
    assert await past("남의 것") is None
    assert nexon.calls == [] and fetch._past == {}


async def test_pressing_twice_asks_once(past, nexon):
    await asyncio.gather(past(), past())
    assert len(_asked(nexon)) == 7


async def test_a_failed_day_is_left_out_and_asked_again(past, nexon, caplog):
    nexon.past["2026-12-28"] = error("OPENAPI00011")
    got = await past()
    assert "지난 기록 조회 실패 (ocid=a): 1일" in caplog.text
    assert date(2026, 12, 28) not in got and len(got) == 6
    del nexon.past["2026-12-28"]
    assert len(await past()) == 7
    assert _asked(nexon)[7:] == ["a 2026-12-28"]


@pytest.mark.parametrize("code", ["OPENAPI00003", "OPENAPI00004"])
async def test_a_day_nexon_does_not_cover_has_no_record(past, nexon, code):
    """캐릭터를 만들기 전처럼 조회 대상이 아닌 날. 못 받은 것이 아니고 다시 묻지 않는다."""
    nexon.past["2026-12-24"] = error(code)
    got = await past()
    assert not got[date(2026, 12, 24)].daily_seen
    await past()
    assert len(_asked(nexon)) == 7


@pytest.mark.parametrize("code", ["OPENAPI00003", "OPENAPI00004"])
async def test_yesterday_may_not_be_ready_before_dawn(past, nexon, clock, code):
    """자정이 막 지났으면 어제의 값이 아직 없다는 답이다. 기록 없음이 아니라 못 받은 날이고 다시 묻는다."""
    nexon.past = {"2026-12-30": error(code), "2026-12-24": error(code)}
    clock.at = datetime(2026, 12, 31, 5, 59, tzinfo=KST)
    got = await past()
    assert WEDNESDAY not in got and date(2026, 12, 24) in got
    await past()
    assert _asked(nexon)[7:] == ["a 2026-12-30"]
    clock.at = clock.at.replace(hour=6, minute=0)
    assert not (await past())[WEDNESDAY].weekly_seen
    await past()
    assert len(_asked(nexon)) == 9


async def test_a_dead_key_stops_it(past, nexon, monkeypatch):
    died = []

    async def mark_invalid(session_factory, user_id, api_key_encrypted):
        died.append(user_id)
        return False

    monkeypatch.setattr(key_state, "mark_invalid", mark_invalid)
    nexon.past["2026-12-24"] = error("OPENAPI00005")
    assert await past() == {} and set(died) == {ME}


# ── 하루 몫 ─────────────────────────────────────────────────────────────────


async def test_ten_characters_a_day(past, load, nexon, clock):
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(12)]
    for i in range(10):
        await past(f"o{i}")
    with pytest.raises(fetch.TooMany) as full:
        await past("o10")
    assert full.value.characters and len(_asked(nexon)) == 70
    await past("o3")  # 오늘 본 캐릭터는 이번 주도 본다
    await past("o3", this=True)
    assert len(_asked(nexon)) == 72
    await past("o10", user_id=ME + 1)  # 사람마다 센다
    clock.at += timedelta(days=1)
    await past("o10")


async def test_failures_do_not_eat_the_keys_calls(past, nexon):
    """넥슨이 답하지 않는 날 계속 눌러도 하루 1,000번인 키에서 150번까지다."""
    for day in week.days(SATURDAY.date(), this=False):
        nexon.past[day.isoformat()] = error("OPENAPI00011")
    with pytest.raises(fetch.TooMany) as full:
        for _ in range(100):
            assert await past() == {}
    assert not full.value.characters  # 캐릭터 열을 다 본 것이 아니다
    assert 140 <= len(_asked(nexon)) <= 150


async def test_the_last_calls_of_the_day_can_be_used(past, nexon, monkeypatch):
    monkeypatch.setattr(fetch, "CALLS_A_DAY", 7)
    assert len(await past()) == 7
    with pytest.raises(fetch.TooMany):
        await past(this=True)
    assert len(_asked(nexon)) == 7


async def test_changing_characters_does_not_give_the_share_back(past, load, nexon):
    """캐릭터를 뺐다 넣으면 값은 다시 받지만 하루 몫은 그대로다. 키를 바꾸면 새로 센다."""
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(12)]
    for i in range(10):
        await past(f"o{i}")
    fetch.forget(ME, same_key=True)
    assert ME not in fetch._past
    with pytest.raises(fetch.TooMany):
        await past("o10")
    await past("o3")
    assert len(_asked(nexon)) == 77
    fetch.forget(ME)
    await past("o10")


# ── 14일 전 ─────────────────────────────────────────────────────────────────


async def test_fourteen_days_ago_is_never_asked(past, load, nexon, clock, monkeypatch):
    """수요일 23:59:59 에 눌러 차례를 기다리는 사이에 자정이 지났다."""
    clock.at = datetime(2027, 1, 6, 23, 59, 59, tzinfo=KST)
    answer = nexon.scheduler_character_state

    async def midnight(api_key, ocid, date_iso=None):
        got = await answer(api_key, ocid, date_iso)
        clock.at = datetime(2027, 1, 7, tzinfo=KST)
        return got

    monkeypatch.setattr(nexon, "scheduler_character_state", midnight)
    days = [date(2026, 12, 23), *week.days(clock.at.date(), this=False)]
    got = await fetch.load_past(load.deps, ME, "a", days)
    assert "a 2026-12-23" not in _asked(nexon)
    assert date(2026, 12, 23) not in got.values


async def test_waiting_ends_at_the_midnight_that_closes_the_day(
    past, nexon, clock, monkeypatch
):
    clock.at = datetime(2027, 1, 6, 23, 59, 59, 990_000, tzinfo=KST)
    sent = []

    async def queued(api_key, ocid, date_iso=None):
        await asyncio.sleep(0.05)  # 클라이언트가 호출 간격을 기다린다
        sent.append(date_iso)
        return {}

    monkeypatch.setattr(nexon, "scheduler_character_state", queued)
    got = await past()
    assert "2026-12-24" not in sent and len(sent) == 6
    assert date(2026, 12, 24) not in got


# ── 메모리 ──────────────────────────────────────────────────────────────────


async def test_values_last_until_midnight(past, nexon, clock):
    await past()
    clock.at = SATURDAY.replace(hour=23, minute=59)
    await past()
    assert len(_asked(nexon)) == 7
    clock.at = SATURDAY.replace(day=3, hour=0, minute=0)
    await past()
    assert len(_asked(nexon)) == 14
    clock.at += timedelta(days=1)
    fetch.forget_old()
    assert fetch._past == fetch._asked == {}


async def test_the_day_that_just_ended_is_asked_again(past, nexon, clock):
    """수요일의 값이 목요일 0시 직후에 확정되는지 모른다. 새벽에 받은 어제의 값은 10분만 둔다."""
    clock.at = datetime(2026, 12, 31, 0, 1, tzinfo=KST)
    await past()
    clock.at += timedelta(minutes=9)
    await past()
    assert len(_asked(nexon)) == 7
    clock.at += timedelta(minutes=2)
    await past()
    assert _asked(nexon)[7:] == ["a 2026-12-30"]
    clock.at = clock.at.replace(hour=6, minute=30)
    await past()
    clock.at = clock.at.replace(hour=21)
    await past()
    assert _asked(nexon)[8:] == ["a 2026-12-30"]


async def test_deleting_the_key_forgets(past, nexon):
    await past()
    await past(user_id=ME + 1)
    fetch.forget(ME)
    assert set(fetch._past) == {ME + 1} and ME not in fetch._asked


async def test_values_that_arrive_after_forgetting_are_dropped(past, nexon):
    asking = asyncio.create_task(past())
    while not nexon.calls:
        await asyncio.sleep(0)
    fetch.forget(ME)
    await asking
    assert fetch._past == {}


async def test_what_is_left_to_ask(past, clock):
    days = week.days(clock.at.date(), this=False)
    assert fetch.to_ask(ME, "a", days) == days
    await past()
    assert fetch.to_ask(ME, "a", days) == []
    assert fetch.to_ask(ME, "b", days) == days
