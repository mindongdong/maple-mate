"""기능 스위치의 저장 (#156) — 재시작, 다시 켠 잡의 시각, DB 가 끊긴 동안을 실제 Postgres 에서."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from maple_mate import switches
from maple_mate.database.core import make_engine, make_session_factory
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler

from .helpers import bot, insert
from .helpers import fetch as rows

pytestmark = pytest.mark.db

LONG_AGO = datetime.now(KST) - timedelta(days=9)


def _change(url: str, name: str, **kwargs) -> None:
    bot(url, lambda sf: switches.change(sf, name, **kwargs))


def _restart(url: str) -> None:
    """봇이 다시 떴다. 메모리는 비어 있고 DB 만 남았다."""
    switches._off = {}
    bot(url, switches.refresh)


def test_switch_survives_a_restart(user_db):
    _change(user_db, "compare", on=False, note="점검")
    before = switches.state()
    _restart(user_db)
    assert switches.state() == before and before["compare"].note == "점검"

    _change(user_db, "compare", on=True)
    assert switches.state() == {}
    _restart(user_db)
    assert switches.state() == {}
    # 스위치의 행은 없고, 함께 꺼졌던 잡에 켠 시각만 남는다
    left = rows(user_db, "SELECT category FROM notice_state")
    assert left == [("job:luck_backfill",)]


def test_new_note_keeps_the_time_it_was_turned_off(user_db):
    _change(user_db, "news", on=False, note="확인 중")
    since = switches.state()["news"].since
    _change(user_db, "news", on=False, note="내일 다시 켬")
    assert switches.state()["news"] == switches.Off(since, "내일 다시 켬")


def test_turned_on_job_is_not_late(user_db):
    insert(user_db, "notice_state", [{"category": "job:news", "updated_at": LONG_AGO}])
    _change(user_db, "news", on=True)  # 이미 켜져 있으면 시각을 바꾸지 않는다
    assert bot(user_db, scheduler.last_runs) == {"news": LONG_AGO}

    _change(user_db, "news", on=False)
    assert bot(user_db, scheduler.last_runs) == {"news": LONG_AGO}
    _change(user_db, "news", on=True)
    ran = bot(user_db, scheduler.last_runs)["news"]
    assert datetime.now(KST) - ran < timedelta(minutes=1)


def test_changes_at_once_are_all_kept(user_db):
    async def both(sf):
        await asyncio.gather(
            *(switches.change(sf, name, on=False) for name in switches.NAMES)
        )

    bot(user_db, both)
    assert switches.state().keys() == set(switches.NAMES)
    _restart(user_db)
    assert switches.state().keys() == set(switches.NAMES)


def test_other_rows_and_unknown_switches_are_ignored(user_db):
    names = "guild:1", "sunday", "job:news", "switch:없는기능", "scheduler:9"
    insert(user_db, "notice_state", [{"category": name} for name in names])
    _restart(user_db)
    assert switches.state() == {}


def test_a_failed_change_leaves_the_switch_as_it_was(user_db):
    _change(user_db, "news", on=False)
    rows_before = rows(user_db, "SELECT category FROM notice_state")

    def broken():
        raise OSError("refused")

    with pytest.raises(OSError):
        asyncio.run(switches.change(broken, "news", on=True))
    assert switches.is_off("news")
    assert rows(user_db, "SELECT category FROM notice_state") == rows_before


def test_a_change_the_db_kept_waiting_is_not_applied_later(user_db, monkeypatch):
    async def blocked(sf):
        async with sf() as other:
            await other.execute(sa.text("LOCK TABLE notice_state"))
            monkeypatch.setattr(switches, "_CHANGE_TIMEOUT", 0.5)
            for name in "news", "notice":
                with pytest.raises(TimeoutError):
                    await switches.change(sf, name, on=False)
        await asyncio.gather(*switches._saving, return_exceptions=True)
        monkeypatch.undo()
        await switches.change(sf, "sunday", on=False)

    bot(user_db, blocked)
    assert switches.state().keys() == {"sunday"}
    assert rows(user_db, "SELECT category FROM notice_state") == [("switch:sunday",)]


def test_a_commit_that_arrives_after_giving_up_is_thrown_away(user_db, monkeypatch):
    """COMMIT 이 길에서 늦었다. 답을 포기한 뒤에 닿아도 DB 가 이미 버린 뒤다."""
    monkeypatch.setattr(switches, "_CHANGE_TIMEOUT", 3.0)
    monkeypatch.setattr(switches, "_IDLE_TIMEOUT", 0.5)
    url = sa.make_url(user_db)
    held, ending = [], []

    async def pump(reader, writer, given_up=None):
        while data := await reader.read(65536):
            if given_up and b"COMMIT" in data:
                held.append(data)
                await given_up.wait()
            try:
                writer.write(data)
                await writer.drain()
            except ConnectionError:
                break
        writer.close()

    async def scenario():
        given_up = asyncio.Event()

        async def relay(reader, writer):
            db_reader, db_writer = await asyncio.open_connection(
                url.host, url.port or 5432
            )
            ending.append(asyncio.create_task(pump(db_reader, writer)))
            ending.append(asyncio.create_task(pump(reader, db_writer, given_up)))

        async with await asyncio.start_server(relay, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            slow = url.set(host="127.0.0.1", port=port, query={"ssl": "disable"})
            engine = make_engine(slow.render_as_string(hide_password=False))
            try:
                with pytest.raises((TimeoutError, DBAPIError)):
                    await switches.change(
                        make_session_factory(engine), "news", on=False
                    )
                given_up.set()
                await asyncio.wait_for(asyncio.gather(*ending), 10)
            finally:
                await engine.dispose()

    asyncio.run(scenario())
    assert len(held) == 1 and not switches.is_off("news")
    assert rows(user_db, "SELECT category FROM notice_state") == []


def test_another_bot_sees_the_change_without_a_restart(user_db):
    """배포로 봇 둘이 겹친 동안 앞 봇에서 끈 것을 새 봇이 다음 읽기에 안다."""
    _change(user_db, "news", on=False)
    switches._off = {}

    async def watched(sf):
        task = asyncio.create_task(switches.run(sf))
        try:
            async with asyncio.timeout(5):
                while not switches.is_off("news"):
                    await asyncio.sleep(0.01)
        finally:
            task.cancel()

    every, switches.EVERY = switches.EVERY, 0.01
    try:
        bot(user_db, watched)
    finally:
        switches.EVERY = every


def test_a_read_that_began_before_a_change_does_not_undo_it(user_db, monkeypatch):
    read = switches._read

    async def slow(session):
        found = await read(session)
        if not found:
            await asyncio.sleep(0.2)  # 그 사이 끈다
        return found

    async def race(sf):
        reading = asyncio.create_task(switches.refresh(sf))
        await asyncio.sleep(0.05)
        await switches.change(sf, "news", on=False)
        await reading

    monkeypatch.setattr(switches, "_read", slow)
    bot(user_db, race)
    assert switches.is_off("news")
