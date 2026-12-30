"""개편 안내의 표시와 올릴 채널을 실제 Postgres 에서 (#275)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.news import service
from maple_mate.news.service import Place
from maple_mate.nexon.client import KST
from maple_mate.onboarding import renewal_notice as notice

from ..test_settings_server import Channel
from .helpers import alembic, bot, fetch, insert

pytestmark = pytest.mark.db

BEFORE = "a3f8c6d1e520"  # 1.0.0 앞의 리비전
_ROW = (
    "SELECT last_identifier, updated_at FROM notice_state"
    " WHERE category = 'renewal_notice'"
)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(notice, "_here", notice._Process())


class Server:
    """소식 채널이 하나 있는 서버와, 그 서버에 있는 봇."""

    def __init__(self, url: str) -> None:
        self.channel = Channel(100)
        self.channel.permissions_for = lambda me: Channel.permissions_for(
            self.channel, "메이트"
        )
        me = SimpleNamespace(joined_at=datetime(2026, 7, 1, tzinfo=KST))
        self.guild = SimpleNamespace(id=1, me=me, unavailable=False)
        self.channel.guild = self.guild
        self.get_guild = {1: self.guild}.get
        self.get_channel = {100: self.channel}.get
        insert(
            url,
            "channel_settings",
            [{"guild_id": 1, "channel_id": 100, "news_alert": True}],
        )


def _deps(sf, on=True):
    config = SimpleNamespace(renewal_notice=on, game_achievements=True)
    return SimpleNamespace(session_factory=sf, config=config)


@pytest.fixture
def noon(monkeypatch):
    """낮이고 켜진 지 한 시간이 지났다. 날짜는 바꿀 수 있다."""
    today = datetime.now(KST).replace(hour=12)
    clock = SimpleNamespace(now=lambda tz: today + clock.later, later=timedelta())
    monkeypatch.setattr(notice, "datetime", clock)
    monkeypatch.setattr(notice, "HOLD", 0.0)
    return clock


def test_the_first_start_is_kept_through_restarts_and_the_send(user_db, noon):
    server = Server(user_db)
    bot(user_db, lambda sf: notice.start(_deps(sf)))
    [(mark, first)] = fetch(user_db, _ROW)
    assert mark is None

    async def again(sf):
        await notice.start(_deps(sf))
        await notice.run(server, _deps(sf))

    bot(user_db, again)
    assert fetch(user_db, _ROW) == [("sent", first)]
    assert len(server.channel.sent) == 1

    notice._here = notice._Process()  # 다시 켜도, 다시 배포해도
    bot(user_db, again)
    assert server.channel.tried == 1


def test_two_bots_at_once_send_one(user_db, noon, monkeypatch):
    server = Server(user_db)
    bot(user_db, lambda sf: notice.start(_deps(sf)))
    waiting = asyncio.Barrier(5)
    close = notice._close

    async def together(sf, mark):
        await waiting.wait()  # 다섯 모두 열린 행을 읽은 뒤다
        return await close(sf, mark)

    monkeypatch.setattr(notice, "_close", together)

    async def go(sf):
        now = noon.now(KST)
        await asyncio.gather(*(notice._check(server, _deps(sf), now) for _ in range(5)))

    bot(user_db, go)
    assert server.channel.tried == 1


def test_off_keeps_it_open_and_two_weeks_close_it(user_db, noon):
    server = Server(user_db)

    async def go(sf, on):
        await notice.start(_deps(sf))
        await notice.run(server, _deps(sf, on))

    bot(user_db, lambda sf: go(sf, False))
    assert fetch(user_db, _ROW)[0][0] is None
    noon.later = timedelta(days=15)
    bot(user_db, lambda sf: go(sf, True))
    assert fetch(user_db, _ROW)[0][0] == "closed"
    assert not server.channel.tried


def test_the_row_stays_when_the_renewal_is_rolled_back(user_db):
    bot(user_db, lambda sf: notice.start(_deps(sf)))
    bot(user_db, lambda sf: notice._close(sf, "sent"))
    [row] = fetch(user_db, _ROW)
    for step in (("downgrade", BEFORE), ("upgrade", "head")):
        run = alembic(user_db, *step)
        assert run.returncode == 0, run.stderr
        assert fetch(user_db, _ROW) == [row]


def test_places_in_order(user_db):
    def row(guild, channel, *on, stopped=False):
        kinds = ("news_alert", "news_private", "exp_alert", "notice_alert")
        return {
            "guild_id": guild,
            "channel_id": channel,
            "sunday_alert": "sunday_alert" in on,
            "news_stopped_at": datetime.now(KST) if stopped else None,
            **{kind: kind in on for kind in kinds},
        }

    private = ("news_alert", "news_private")
    insert(
        user_db,
        "channel_settings",
        [
            row(1, 10, "sunday_alert"),
            row(1, 11, "notice_alert", "sunday_alert"),
            row(1, 12, "exp_alert"),
            row(1, 13, *private),
            row(1, 15, "news_alert", "notice_alert"),
            row(1, 14, "news_alert"),
            row(2, 20),  # 모두 끈 채널
            row(3, 30, "news_alert", stopped=True),  # 쓸 수 없어 멈춘 채널
            row(4, 40, "news_alert", "exp_alert", stopped=True),
            row(5, 50, "news_private"),  # 참여자만 보다가 끈 채널
        ],
    )
    assert bot(user_db, service.notice_places) == {
        1: [
            (Place.NEWS, 14),
            (Place.NEWS, 15),
            (Place.PRIVATE, 13),
            (Place.EXP, 12),
            (Place.NOTICE, 11),
            (Place.SUNDAY, 10),
        ],
        4: [(Place.EXP, 40)],
    }
