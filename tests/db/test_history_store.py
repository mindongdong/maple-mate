"""강화 이력의 저장을 실제 Postgres 에서 — 키를 지우거나 바꾼 사람 (#374), 1년 치 미리 받기 (#400)."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maple_mate.compare import luck_fill, people
from maple_mate.history import luck
from maple_mate.history.cache import SETTLE_DELAY, is_cache_fresh
from maple_mate.history.potential_service import fetch_potential_records
from maple_mate.history.service import (
    KST,
    HistoryTarget,
    _store_records,
    calls_since,
    count_stored_days,
    fetch_starforce_records,
    stored_attempts,
)
from maple_mate.registration import service as registration

from .helpers import bot, fetch
from .test_accounts import (
    CIPHER,
    add_characters,
    add_history,
    cached,
    join,
    register_key,
)
from .test_accounts import Nexon as KeyCheck

pytestmark = pytest.mark.db

NOW = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
DAY = NOW.date() - timedelta(days=3)  # 한 번 저장하면 다시 받지 않는 지난 날짜
ME, FRIEND = 101, 102
KINDS = {"starforce", "cube", "potential_reset"}


class Nexon(KeyCheck):
    """`during` 의 종류를 받는 사이에 그 일을 한 번 한다."""

    def __init__(self, during=None):
        super().__init__()
        self.during = during or {}
        self.calls: list[str] = []

    async def _history(self, kind):
        self.calls.append(kind)
        if happen := self.during.pop(kind, None):
            async with asyncio.timeout(5):  # 넥슨을 부르는 동안에는 잠그지 않는다
                await happen()
        return []

    async def starforce_history(self, key, day):
        return await self._history("starforce")

    async def cube_history(self, key, day):
        return await self._history("cube")

    async def potential_history(self, key, day):
        return await self._history("potential_reset")


def _target(url: str, user: int = ME) -> HistoryTarget:
    [(key,)] = fetch(
        url, f"SELECT api_key_encrypted FROM user_profile WHERE discord_user_id={user}"
    )
    return HistoryTarget(None, user, "닉", "o", key)


async def _look(sf, nexon: Nexon, target: HistoryTarget) -> None:
    deps = SimpleNamespace(session_factory=sf, nexon=nexon, cipher=CIPHER)
    await fetch_starforce_records(deps, target, [DAY], now=NOW)
    await fetch_potential_records(deps, target, [DAY], now=NOW)


def _delete(sf, user: int = ME):
    return registration.delete_user(sf, CIPHER, user)


def _replace(sf, user: int = ME):
    return registration.register_key(
        nexon=KeyCheck(),
        cipher=CIPHER,
        session_factory=sf,
        discord_user_id=user,
        api_key="another",
    )


def stored(url: str, key: str) -> set[str]:
    name = CIPHER.account_key(key)
    rows = fetch(url, f"SELECT type FROM history_cache WHERE account_key = '{name}'")
    return {kind for (kind,) in rows}


def test_history_is_kept_and_read_again(user_db):
    register_key(user_db, ME, "mine")
    target, nexon = _target(user_db), Nexon()
    for _ in range(2):
        bot(user_db, lambda sf: _look(sf, nexon, target))
    assert stored(user_db, "mine") == KINDS
    assert sorted(nexon.calls) == sorted(KINDS)  # 두 번째는 저장한 것을 읽었다


@pytest.mark.parametrize("change", [_delete, _replace])
@pytest.mark.parametrize("kind", sorted(KINDS))
def test_nothing_is_stored_once_the_key_is_gone(user_db, kind, change):
    register_key(user_db, ME, "mine")
    target = _target(user_db)
    bot(
        user_db,
        lambda sf: _look(sf, Nexon({kind: lambda: change(sf)}), target),
    )
    assert fetch(user_db, "SELECT count(*) FROM history_cache") == [(0,)]


def test_a_friend_with_the_same_key_keeps_the_history(user_db):
    """이력은 유저가 아니라 키로 저장한다. 한 사람이 지워도 남은 사람의 것은 그대로다."""
    for user in (ME, FRIEND):
        register_key(user_db, user, "same")
    mine, theirs = _target(user_db), _target(user_db, FRIEND)
    bot(user_db, lambda sf: _look(sf, Nexon({"cube": lambda: _delete(sf)}), mine))
    assert stored(user_db, "same") == {"starforce"}
    nexon = Nexon()
    bot(user_db, lambda sf: _look(sf, nexon, theirs))
    assert nexon.calls == ["cube", "potential_reset"]
    assert stored(user_db, "same") == KINDS


def test_storing_waits_for_a_deletion_under_way(user_db):
    register_key(user_db, ME, "mine")
    target = _target(user_db)

    async def work(sf):
        async with sf() as deleting:
            await deleting.execute(
                sa.text(f"DELETE FROM user_profile WHERE discord_user_id = {ME}")
            )
            account = CIPHER.account_key("mine")
            storing = asyncio.create_task(
                _store_records(sf, account, DAY, [], NOW, target)
            )
            done, _ = await asyncio.wait([storing], timeout=0.5)
            assert not done
            await deleting.commit()
        await storing

    bot(user_db, work)
    assert stored(user_db, "mine") == set()


@pytest.mark.parametrize("second", [_delete, _replace])
@pytest.mark.parametrize("first", [_delete, _replace])
def test_two_people_letting_go_of_one_key_leave_no_history(user_db, first, second):
    """같은 키를 쓰던 두 사람이 겹쳐서 지우거나 바꿔도 그 키의 이력은 남지 않는다."""
    for user in (ME, FRIEND):
        register_key(user_db, user, "same")
    add_history(user_db, "same")

    async def work(sf):
        written, finish = asyncio.Event(), asyncio.Event()

        class Slow(AsyncSession):
            async def commit(self):
                written.set()
                await finish.wait()
                await super().commit()

        slow = async_sessionmaker(sf.kw["bind"], class_=Slow)
        mine = asyncio.create_task(first(slow))
        await asyncio.wait_for(written.wait(), 5)
        theirs = asyncio.create_task(second(sf, FRIEND))
        await asyncio.wait([theirs], timeout=0.5)
        finish.set()
        await asyncio.gather(mine, theirs)

    bot(user_db, work)
    assert cached(user_db, "same") == set()


# ── 지난 1년 미리 받기 (#400) ───────────────────────────────────────────────


class Year(KeyCheck):
    """부른 (키, 날짜)를 적는다. `at` 번째를 받는 사이에 change 를 한 번 한다."""

    def __init__(self, at: int = -1, change=None):
        super().__init__()
        self.at, self.change = at, change
        self.asked: list[tuple[str, date]] = []
        self.changed = 0

    @property
    def days(self) -> list[date]:
        return [day for _, day in self.asked]

    @property
    def later(self) -> list[str]:
        """바꾼 뒤에 부른 키."""
        return [key for key, _ in self.asked[self.changed :]]

    def calls_today(self, key):
        return 0

    async def starforce_history(self, key, day):
        self.asked.append((key, date.fromisoformat(day)))
        if len(self.asked) == self.at:
            await self.change()
            self.changed = len(self.asked)
        return [{"before_starforce_count": 17, "target_item": day}]


def _deps(sf, nexon: Year) -> SimpleNamespace:
    config = SimpleNamespace(luck_backfill=True)
    return SimpleNamespace(
        session_factory=sf, nexon=nexon, cipher=CIPHER, config=config
    )


async def _fill(sf, nexon: Year, target: HistoryTarget, now: datetime = NOW):
    def allowed():
        return people.luck_on(sf, target.discord_user_id, target.api_key_encrypted)

    return await luck.fill(_deps(sf, nexon), target, now, allowed)


def _ago(*days: int) -> set[date]:
    return {NOW.date() - timedelta(days=day) for day in days}


def test_a_used_up_share_survives_a_restart(user_db, monkeypatch):
    monkeypatch.setattr(luck, "FILL_PER_DAY", 200)
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    target, nexon = _target(user_db), Year()
    later = NOW + timedelta(hours=2)
    next_day = NOW + timedelta(hours=3, minutes=5)  # 0시 5분
    got = [
        (bot(user_db, lambda sf: _fill(sf, nexon, target, now)), len(nexon.days))
        for now in (NOW, later, next_day, next_day)
    ]
    limited, done = luck.State.LIMITED, luck.State.DONE
    assert got == [(limited, 200), (limited, 200), (done, 363), (done, 363)]
    assert set(nexon.days[:200]) == _ago(*range(2, 202))
    assert set(nexon.days) == _ago(*range(1, 364))  # 다음 날의 그저께부터 364일 전까지


def test_a_year_comes_in_one_day(user_db):
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    target, nexon = _target(user_db), Year()
    assert bot(user_db, lambda sf: _fill(sf, nexon, target)) is luck.State.DONE
    assert len(nexon.days) == 363 and set(nexon.days) == _ago(*range(2, 365))


def test_pages_of_a_day_are_counted_after_a_restart(user_db):
    """기록 0개와 1,000개는 한 번, 1,001개는 두 번, 2,500개는 세 번 부른 날이다."""
    register_key(user_db, ME, "mine")
    target = _target(user_db)
    midnight = NOW.replace(hour=0)
    days = sorted(_ago(*range(2, 8)))

    async def work(sf):
        account = CIPHER.account_key("mine")
        for day, records in zip(days, (0, 1000, 1001, 2500), strict=False):
            await _store_records(sf, account, day, [{}] * records, NOW, target)
        before = midnight - timedelta(seconds=1)  # 어제 받은 날은 세지 않는다
        await _store_records(sf, account, days[4], [{}] * 5000, before, target)
        return await calls_since(_deps(sf, Year()), target, days, midnight)

    assert bot(user_db, work) == 1 + 1 + 2 + 3


def test_progress_of_many_people(user_db, monkeypatch):
    """몇 명이든 SELECT 두 번. 날이 끝나기 전에 받은 날짜는 세지 않고, 같은 키는 같이 나아간다."""
    monkeypatch.setattr(luck_fill, "datetime", SimpleNamespace(now=lambda tz: NOW))
    people_keys = {ME: "mine", FRIEND: "theirs", 103: "theirs", 104: "dead"}
    for user, key in people_keys.items():
        register_key(user_db, user, key)
    fetch(
        user_db,
        "UPDATE user_profile SET key_invalid_at = now() WHERE discord_user_id = 104"
        " RETURNING 1",
    )
    target = _target(user_db)
    settled = datetime.combine(DAY + timedelta(days=1), datetime.min.time(), KST)
    settled += SETTLE_DELAY

    async def work(sf):
        account = CIPHER.account_key("mine")
        days = sorted(_ago(*range(4, 14)))
        for day in days:
            await _store_records(sf, account, day, [], NOW, target)
        for at in (settled - timedelta(seconds=1), settled):
            await _store_records(sf, account, DAY, [], at, target)
            counted = await count_stored_days(sf, [account], luck.past_days(NOW))
            assert counted == {account: 10 + is_cache_fresh(DAY, at, NOW)}
            assert is_cache_fresh(DAY, at, NOW) is (at == settled)
        seen = []
        engine = sf.kw["bind"].sync_engine
        sa.event.listen(engine, "before_cursor_execute", lambda *a: seen.append(a[2]))
        deps = _deps(sf, Year())
        got = await luck_fill.progress(deps, [*people_keys, 105])
        return got, [sql for sql in seen if "FROM" in sql]

    got, selects = bot(user_db, work)
    nothing = (0, 363, luck.State.FILLING)
    assert got == {ME: (11, 363, luck.State.FILLING), FRIEND: nothing, 103: nothing}
    assert len(selects) == 2


def test_a_day_the_db_refuses_does_not_hold_the_year(user_db, caplog):
    """Postgres 가 담지 못하는 글자가 든 날. 세 번 해 보고 그날만 뺀다."""
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    target = _target(user_db)
    (bad,) = _ago(40)

    class Broken(Year):
        async def starforce_history(self, key, day):
            page = await super().starforce_history(key, day)
            return [{"target_item": "\0"}] if day == bad.isoformat() else page

    nexon = Broken()
    luck._failures.clear()
    got = [bot(user_db, lambda sf: _fill(sf, nexon, target)) for _ in range(4)]
    assert got == [luck.State.RETRYING] * 2 + [luck.State.DONE] * 2
    assert nexon.days.count(bad) == 3 and len(nexon.days) == 363 + 2
    days = {day for (day,) in fetch(user_db, "SELECT date FROM history_cache")}
    assert days == _ago(*range(2, 365)) - {bad}
    assert CIPHER.account_key("mine") not in caplog.text


def test_a_new_key_is_filled_from_the_start(user_db):
    """받는 사이 키를 바꿨다. 앞 키로는 더 부르지 않고 새 키로 1년을 받는다."""
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    add_characters(user_db, ME, "o")

    async def work(sf):
        nexon = Year(at=30, change=lambda: _replace(sf))
        await luck_fill.start(_deps(sf, nexon), ME)
        return Counter(nexon.later)

    asked = bot(user_db, work)
    assert asked.pop("mine", 0) < luck._LANES and asked == {"another": 363}
    assert stored(user_db, "mine") == set()


def test_a_year_is_read_with_one_select(user_db):
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    target = _target(user_db)
    bot(user_db, lambda sf: _fill(sf, Year(), target))
    days = sorted(_ago(*range(365)))

    async def read(sf):
        seen = []
        engine = sf.kw["bind"].sync_engine
        sa.event.listen(engine, "before_cursor_execute", lambda *a: seen.append(a[2]))
        deps = SimpleNamespace(session_factory=sf, cipher=CIPHER)
        attempts = await stored_attempts(deps, target, days, NOW)
        return [sql for sql in seen if "history_cache" in sql], attempts

    selects, attempts = bot(user_db, read)
    assert len(selects) == 1
    assert [a.target_item for a in attempts] == [
        str(d) for d in days if d in _ago(*range(2, 365))
    ]


@pytest.mark.parametrize("change", [_delete, _replace])
def test_filling_ends_when_the_key_is_gone(user_db, change):
    """그 뒤로는 넥슨을 부르지도 저장하지도 않고, 앞서 받은 것도 키와 함께 지워진다."""
    register_key(user_db, ME, "mine")
    join(user_db, (1, ME))
    target = _target(user_db)

    async def work(sf):
        nexon = Year(at=30, change=lambda: change(sf))
        await _fill(sf, nexon, target)
        return nexon.later

    # 바꾸기 직전에 확인을 마친 것 하나까지만 부른다
    assert len(bot(user_db, work)) < luck._LANES
    assert stored(user_db, "mine") == stored(user_db, "another") == set()


def test_who_is_filled(user_db):
    """한 서버에서라도 켜고 참여했고, 키가 그대로이고 살아 있는 사람."""
    register_key(user_db, ME, "mine")
    target = _target(user_db)

    def on(key: str = target.api_key_encrypted) -> bool:
        return bot(user_db, lambda sf: people.luck_on(sf, ME, key))

    def change(sql: str) -> None:
        fetch(user_db, f"{sql} RETURNING 1")

    assert not on()
    join(user_db, (1, ME), (2, ME))
    assert on() and not on("바뀐 키")
    change("UPDATE news_member SET luck_shown = false WHERE guild_id = 1")
    assert on()
    change("UPDATE news_member SET luck_shown = false WHERE guild_id = 2")
    assert not on()
    change("UPDATE news_member SET luck_shown = true")
    change("UPDATE user_profile SET key_invalid_at = now()")
    assert not on()
