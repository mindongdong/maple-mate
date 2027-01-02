"""서버 퇴장의 신호와 확인 (#149). DB 는 가짜고, 지우는 범위는 tests/db/test_guild_cleanup.py 가 본다."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest

from maple_mate.guilds import cleanup, service
from maple_mate.metrics import service as metrics
from maple_mate.onboarding import welcome

from .guild_helpers import BOT, MISSING_ACCESS, NOT_GONE, UNKNOWN_GUILD, make_bot

HERE, GONE, DOWN = 1, 2, 3


@pytest.fixture
def db(monkeypatch):
    """marks = 이 봇이 있다고 적은 서버, forgotten = (지우기로 넘긴 서버, 퇴장 신호)."""
    state = SimpleNamespace(marks=set(), forgotten=[])

    async def mark(sf, bot_id, guild_ids):
        assert (sf, bot_id) == ("DB", BOT)
        state.marks |= set(guild_ids)

    async def marked(sf, bot_id):
        assert (sf, bot_id) == ("DB", BOT)
        return set(state.marks)

    async def forget(sf, bot_id, guild_id, *, signalled, still_gone):
        assert (sf, bot_id) == ("DB", BOT)
        assert still_gone()
        state.forgotten.append((guild_id, signalled))
        return 1 if signalled else None

    for function in (mark, marked, forget):
        monkeypatch.setattr(service, function.__name__, function)

    async def count(sf, item):  # 사용 지표는 test_metrics.py 가 본다
        pass

    monkeypatch.setattr(metrics, "count", count)
    return state


# ── 퇴장 신호 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("answer", [UNKNOWN_GUILD, MISSING_ACCESS])
async def test_a_confirmed_leave_forgets_that_guild(db, answer):
    bot = make_bot("DB")
    await bot.start_in(HERE, GONE)
    bot.answer = answer
    await bot.gateway_delete(GONE)
    assert (bot.asked, db.forgotten) == ([GONE], [(GONE, True)])


@pytest.mark.parametrize("answer", NOT_GONE.values(), ids=NOT_GONE)
async def test_an_unconfirmed_leave_keeps_everything(db, answer, caplog):
    caplog.set_level(logging.INFO, cleanup.__name__)
    bot = make_bot("DB")
    await bot.start_in(GONE)
    bot.answer = answer
    await bot.gateway_delete(GONE)
    assert (bot.asked, db.forgotten) == ([GONE], [])
    assert len(caplog.records) == 1


async def test_an_outage_is_not_a_leave(db):
    bot = make_bot("DB")
    await bot.start_in(DOWN)
    await bot.gateway_delete(DOWN, unavailable=True)
    assert (bot.asked, db.forgotten) == ([], [])
    assert bot.get_guild(DOWN) is not None  # 캐시에 남아 `sync`도 있는 서버로 본다


async def test_a_guild_that_invited_the_bot_back_is_kept(db):
    bot = make_bot("DB")
    await bot.start_in(GONE)
    bot.meanwhile = lambda: bot.invite(GONE)  # 답은 "없다"인데 그 사이 들어왔다
    await bot.gateway_delete(GONE)
    assert (bot.asked, db.forgotten) == ([GONE], [])


# ── 꺼져 있던 동안 ──────────────────────────────────────────────────────────


async def test_sync_forgets_only_marked_guilds_that_are_really_gone(db):
    db.marks = {HERE, GONE, DOWN}
    bot = make_bot("DB")
    await bot.start_in(HERE, down=(DOWN,))
    await bot.on_ready()
    assert (bot.asked, db.forgotten) == ([GONE], [(GONE, False)])


async def test_sync_marks_every_guild_even_during_an_outage(db):
    bot = make_bot("DB")
    await bot.start_in(HERE, down=(DOWN,))
    await bot.on_ready()
    assert db.marks == {HERE, DOWN}
    assert (bot.asked, db.forgotten) == ([], [])


async def test_sync_waits_until_the_bot_is_ready(db):
    db.marks = {GONE}
    bot = make_bot("DB")
    await bot.start_in(HERE)
    bot._ready.clear()
    await cleanup.sync(bot, bot.deps)
    assert (db.marks, bot.asked, db.forgotten) == ({GONE}, [], [])


async def test_one_unclear_guild_does_not_stop_the_others(db, monkeypatch):
    db.marks = {GONE, 4, 5}

    async def gone(bot, guild_id):
        if guild_id == 4:
            raise TimeoutError
        return True

    monkeypatch.setattr(cleanup, "gone", gone)
    bot = make_bot("DB")
    await bot.start_in(HERE)
    await cleanup.sync(bot, bot.deps)
    assert sorted(db.forgotten) == [(GONE, False), (5, False)]


async def test_an_invite_marks_the_guild_and_is_welcomed(db, monkeypatch):
    welcomed = []

    async def post(deps, guild):
        welcomed.append(guild.id)

    monkeypatch.setattr(welcome, "post", post)
    bot = make_bot("DB")
    await bot.start_in(HERE)
    await bot.on_guild_join(SimpleNamespace(id=GONE))
    assert (db.marks, welcomed) == ({GONE}, [GONE])


async def test_a_broken_db_stops_nothing(caplog):
    """DB 가 고장 나도 봇이 뜨고 환영한다. 로그에는 서버 ID 와 오류 종류만 남는다."""
    bot = make_bot("DB")
    await bot.start_in(HERE, GONE)
    await bot.on_ready()
    await cleanup.joined(bot, bot.deps, HERE)
    await bot.gateway_delete(GONE)
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 5 and all("TypeError" in w for w in warnings)
