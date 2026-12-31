"""강화 이력의 저장을 실제 Postgres 에서 — 받는 사이 키를 지우거나 바꾼 사람 (#374)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maple_mate.history.potential_service import fetch_potential_records
from maple_mate.history.service import (
    KST,
    HistoryTarget,
    _store_records,
    fetch_starforce_records,
)
from maple_mate.registration import service as registration

from .helpers import bot, fetch
from .test_accounts import CIPHER, add_history, cached, register_key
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
