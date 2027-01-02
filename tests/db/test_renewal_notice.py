"""개편 안내의 표시와 올릴 채널을 실제 Postgres 에서 (#275)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from maple_mate.bot import texts
from maple_mate.news import broadcast, service
from maple_mate.news.service import Place
from maple_mate.nexon.client import KST
from maple_mate.notification import service as notification
from maple_mate.onboarding import renewal_notice as notice
from maple_mate.settings import server as settings

from ..test_settings_server import GUILD_ID, Channel, Pick, make_guild
from .helpers import alembic, bot, fetch, insert

pytestmark = pytest.mark.db

BEFORE = "a3f8c6d1e520"  # 리뉴얼 앞의 리비전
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
        self.guilds = [self.guild]
        self.is_ready = lambda: True
        self.get_guild = {1: self.guild}.get
        self.get_channel = {100: self.channel}.get
        insert(
            url,
            "channel_settings",
            [{"guild_id": 1, "channel_id": 100, "news_alert": True}],
        )


def _deps(sf, on=True):
    config = SimpleNamespace(
        renewal_notice=on, game_achievements=True, share_notice=False
    )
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

    assert not bot(user_db, lambda sf: notice.told(server, sf))
    bot(user_db, again)
    # 이때부터 업적 소식을 끈 사람도 센다
    assert bot(user_db, lambda sf: notice.told(server, sf)) == {1}
    assert fetch(user_db, _ROW) == [("sent", first)]
    assert len(server.channel.sent) == 1

    notice._here = notice._Process()  # 다시 켜도, 다시 배포해도
    bot(user_db, again)
    assert server.channel.tried == 1


@pytest.mark.parametrize("why", ["쓸 수 없는 채널", "업적 소식을 닫음"])
def test_a_server_that_did_not_read_it_is_not_told(user_db, noon, why):
    """안내는 끝났지만 이 서버에는 업적의 문장이 올라가지 않았다. 나중에 들어간 서버는 새 동의 화면을 봤다."""
    server = Server(user_db)
    if why == "쓸 수 없는 채널":
        server.channel.denied = ("send_messages",)
    later = SimpleNamespace(joined_at=datetime.now(KST) + timedelta(days=1))
    server.guilds.append(SimpleNamespace(id=2, me=later, unavailable=False))

    async def go(sf):
        deps = _deps(sf)
        deps.config.game_achievements = why != "업적 소식을 닫음"
        await notice.start(deps)
        await notice.run(server, deps)
        return await notice.told(server, sf)

    assert bot(user_db, go) == {2}
    assert fetch(user_db, _ROW)[0][0] == "sent"


def test_a_server_without_news_gets_no_menu(user_db, noon):
    """소식을 끈 서버의 공지 채널에는 메뉴 없이 올린다. 채널을 다시 고르면 표시가 남아도 그대로다 (#348)."""
    server = Server(user_db)

    async def go(sf):
        await notification.set_alert_channel(sf, 1, notification.KIND_NOTICE, 100)
        await service.disable_channel(sf, 1)
        await notice.start(_deps(sf))
        await notice.run(server, _deps(sf))

    bot(user_db, go)
    [message] = server.channel.sent
    text = message["embed"].description
    assert texts.RENEWAL_NO_NEWS not in text and texts.SERVER_PICK_AGAIN not in text
    labels = [getattr(item, "label", None) for item in message["view"].children]
    assert labels == ["참여하기", "내 설정", "사용법"]

    async def again(sf):
        await service.enable_channel(sf, 1, 100)
        assert await notice._quiet_guilds(sf) == {1}
        async with sf() as session:
            await session.execute(
                sa.text("DELETE FROM notice_state WHERE category = 'renewal_notice'")
            )
            await session.commit()
        notice._here = notice._Process()
        await notice.start(_deps(sf))
        await notice.run(server, _deps(sf))

    bot(user_db, again)
    assert texts.RENEWAL_SWITCHES[True] in server.channel.sent[1]["embed"].description


@pytest.mark.parametrize("picked", [True, False])
def test_a_late_quiet_keeps_the_channel_picked_since(user_db, picked):
    """남아 있던 안내의 `소식 없이 쓰기`. 그 사이 고른 채널은 켜진 채고 표시도 생기지 않는다 (#348)."""

    async def go(sf):
        if picked:
            await service.enable_channel(sf, GUILD_ID, 100)
        click = Pick(
            make_guild(Channel(100)), custom_id=settings.QUIET_ID, ephemeral=True
        )
        click.client.deps.session_factory = sf
        await settings.handle_component(click)
        assert click.log
        return await service.enabled_channels(sf), await notice._quiet_guilds(sf)

    left = ([(GUILD_ID, 100)], set()) if picked else ([], {GUILD_ID})
    assert bot(user_db, go) == left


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


def test_off_keeps_it_open_and_thirty_days_close_it(user_db, noon):
    server = Server(user_db)

    async def go(sf, on):
        await notice.start(_deps(sf))
        await notice.run(server, _deps(sf, on))

    bot(user_db, lambda sf: go(sf, False))
    assert fetch(user_db, _ROW)[0][0] is None
    noon.later = timedelta(days=31)
    bot(user_db, lambda sf: go(sf, True))
    assert fetch(user_db, _ROW)[0][0] == "closed"
    assert not server.channel.tried


def test_a_beta_with_it_off_does_not_use_up_the_notice(user_db, noon):
    """0.2.0 베타를 꺼진 채로 여러 번 켠 뒤, 1.0.0 에서 켜면 한 번 나간다 (#364)."""
    server = Server(user_db)

    async def go(sf, on):
        await notice.start(_deps(sf, on))
        await notice.run(server, _deps(sf, on))

    for day in (0, 3, 6):
        noon.later = timedelta(days=day)
        notice._here = notice._Process()
        bot(user_db, lambda sf: go(sf, False))
    [(mark, first)] = fetch(user_db, _ROW)
    assert mark is None and not server.channel.tried

    noon.later = timedelta(days=20)  # 1.0.0 이 며칠 밀려도 나간다
    for _ in range(2):
        notice._here = notice._Process()
        bot(user_db, lambda sf: go(sf, True))
    assert fetch(user_db, _ROW) == [("sent", first)]
    assert server.channel.tried == 1


def test_the_row_stays_when_the_renewal_is_rolled_back(user_db):
    bot(user_db, lambda sf: notice.start(_deps(sf)))
    bot(user_db, lambda sf: notice._close(sf, "sent"))
    [row] = fetch(user_db, _ROW)
    for step in (("downgrade", BEFORE), ("upgrade", "head")):
        run = alembic(user_db, *step)
        assert run.returncode == 0, run.stderr
        assert fetch(user_db, _ROW) == [row]


def test_old_boards_wait_an_hour_after_every_start(user_db, monkeypatch):
    """다시 켜도, 되돌렸다 다시 배포해도 켜진 지 한 시간 뒤의 소식 확인부터 지운다 (#355)."""
    row = {"guild_id": 1, "channel_id": 100, "news_board_message_id": 555}
    insert(user_db, "channel_settings", [row])
    board = "SELECT news_board_message_id FROM channel_settings"
    clock = SimpleNamespace(at=0.0, monotonic=lambda: clock.at)
    monkeypatch.setattr(notice, "time", clock)
    deleted = []

    class Message:
        async def delete(self):
            deleted.append(clock.at)

    channel = SimpleNamespace(get_partial_message=lambda message_id: Message())
    client = SimpleNamespace(
        get_partial_messageable=lambda channel_id: channel,
        is_ready=lambda: False,
    )

    def turn_on():
        notice._here = notice._Process()
        bot(user_db, lambda sf: notice.start(_deps(sf)))

    def check(minutes):
        clock.at = minutes * 60
        bot(user_db, lambda sf: broadcast.run_news_job(client, _deps(sf)))
        return fetch(user_db, board) == [(555,)]

    turn_on()
    assert check(45)
    turn_on()  # 45분에 다시 켰다
    assert check(60) and check(104)

    for step in (("downgrade", BEFORE), ("upgrade", "head")):
        run = alembic(user_db, *step)
        assert run.returncode == 0, run.stderr
    turn_on()  # 104분에 다시 배포했다. 처음 켜진 시각의 행은 남아 있다
    assert fetch(user_db, _ROW) and check(105) and check(163)
    assert not deleted
    assert not check(164)
    check(179)
    assert deleted == [164 * 60]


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
