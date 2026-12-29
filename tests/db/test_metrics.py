"""사용 지표의 저장과 읽기를 실제 Postgres 에서 (#133) — 날짜, 항목, 횟수뿐이고 겹쳐 더해도 맞는다."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from maple_mate.metrics import service as metrics
from maple_mate.metrics.service import Item
from maple_mate.nexon.client import KST

from ..guild_helpers import make_bot
from .helpers import alembic, bot, fetch, insert
from .test_accounts import FRIEND, ME, T0, add_profile

pytestmark = pytest.mark.db

ROWS = "SELECT day, item, count FROM usage_metric ORDER BY 1, 2"
COLUMNS = (
    "SELECT table_name, column_name FROM information_schema.columns"
    " WHERE table_schema = 'public'"
)
TODAY = date(2027, 1, 8)
GUILD = 900000000000000011


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.now

    clock = SimpleNamespace(now=datetime(2027, 1, 8, 23, 59, tzinfo=KST))
    monkeypatch.setattr(metrics, "datetime", Clock)
    return clock


def test_the_revision_only_adds_one_table_of_three_columns(user_db):
    def move(*args: str) -> None:
        run = alembic(user_db, *args)
        assert run.returncode == 0, run.stderr

    move("downgrade", "f7c2a5d9e483")  # 그 뒤의 리비전은 보지 않는다
    add_profile(user_db, ME)
    after = set(fetch(user_db, COLUMNS))
    kept = fetch(user_db, "SELECT * FROM user_profile")
    move("downgrade", "e6b1f4d8c729")
    before = set(fetch(user_db, COLUMNS))
    columns = {("usage_metric", name) for name in ("day", "item", "count")}
    assert after - before == columns and before < after
    move("upgrade", "f7c2a5d9e483")
    assert set(fetch(user_db, COLUMNS)) == after
    assert fetch(user_db, "SELECT * FROM user_profile") == kept
    move("upgrade", "head")
    move("check")


def test_counts_add_up_and_values_are_replaced(user_db, clock):
    async def work(sf):
        await asyncio.gather(*(metrics.count(sf, Item.COMPARE) for _ in range(8)))
        await metrics.count(sf, Item.NEWS_SENT, 3)
        for value in (5, 4):
            await metrics.put(sf, Item.GUILDS, value)
        clock.now = datetime(2027, 1, 9, 0, 0, tzinfo=KST)  # KST 자정에 바뀐다
        await metrics.count(sf, Item.COMPARE)

    bot(user_db, work)
    assert fetch(user_db, ROWS) == [
        (TODAY, "compare", 8),
        (TODAY, "guilds", 4),
        (TODAY, "news_sent", 3),
        (date(2027, 1, 9), "compare", 1),
    ]


def test_every_item_fits_and_leaves_no_id(user_db):
    async def work(sf):
        for item in Item:
            await metrics.count(sf, item)

    bot(user_db, work)
    rows = fetch(user_db, ROWS)
    assert {item for _, item, _ in rows} == {item.value for item in Item}
    assert not any(char.isdigit() for _, item, _ in rows for char in item)


def test_the_daily_values(user_db):
    """키를 지웠거나 무효가 된 사람은 등록자가 아니다."""
    add_profile(user_db, ME)
    add_profile(user_db, FRIEND)
    add_profile(user_db, 201, None)
    add_profile(user_db, 202, key_invalid_at=T0)

    async def work(sf):
        ready = make_bot(sf)
        await ready.start_in(GUILD, down=(GUILD + 1,))  # 장애 중인 서버도 있는 서버다
        await metrics.daily(ready, ready.deps)

    bot(user_db, work)
    assert fetch(user_db, ROWS) == [(TODAY, "guilds", 2), (TODAY, "registered", 2)]


def test_a_bot_that_is_not_connected_does_not_write_zero_servers(user_db):
    async def work(sf):
        off = make_bot(sf)
        await off.start_in()
        off._ready.clear()
        await metrics.daily(off, off.deps)

    bot(user_db, work)
    assert fetch(user_db, ROWS) == [(TODAY, "registered", 0)]


def test_leaving_counts_once_without_the_server(user_db):
    async def work(sf):
        gone = make_bot(sf)
        await gone.start_in(GUILD)
        await gone.gateway_delete(
            GUILD, unavailable=True
        )  # 디스코드 장애는 퇴장이 아니다
        await gone.gateway_delete(GUILD)

    bot(user_db, work)
    assert fetch(user_db, ROWS) == [(TODAY, "guild_leave", 1)]
    [(row,)] = fetch(user_db, "SELECT t::text FROM usage_metric t")
    assert str(GUILD) not in row


def test_the_report(user_db):
    days = {
        date(2026, 12, 9): {"compare_card": 100},  # 30일 밖
        date(2026, 12, 10): {"compare_card": 6, "followed_card": 1, "guilds": 7},
        TODAY: {"compare_card": 4, "followed_card": 2, "follow_press": 9, "guilds": 8},
    }
    rows = [
        {"day": day, "item": item, "count": n}
        for day, items in days.items()
        for item, n in items.items()
    ]
    insert(user_db, "usage_metric", rows)
    report = bot(user_db, lambda sf: metrics.report(sf, 30))
    assert (report["since"], report["until"]) == ("2026-12-10", "2027-01-08")
    assert report["follow_ratio"] == 0.3
    total = report["total"]
    assert (total["compare_card"], total["followed_card"]) == (10, 3)
    assert total["follow_press"] == 9 and total["compare"] == 0
    assert "guilds" not in total  # 하루의 값이라 더하지 않는다
    assert report["days"] == {
        "2026-12-10": days[date(2026, 12, 10)],
        "2027-01-08": days[TODAY],
    }
    today = bot(user_db, lambda sf: metrics.report(sf, 1))
    assert today["follow_ratio"] == 0.5 and list(today["days"]) == ["2027-01-08"]


def test_nothing_yet(user_db):
    report = bot(user_db, lambda sf: metrics.report(sf, 30))
    assert report["follow_ratio"] is None and report["days"] == {}
