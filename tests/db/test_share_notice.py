"""기존 참여자에게 공유 링크를 알리는 글과, 올라간 서버에서만 나오는 이름을 실제 Postgres 에서 (#369). 디스코드는 가짜다."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from maple_mate.guilds import service as guilds
from maple_mate.news import service as news
from maple_mate.nexon.client import KST
from maple_mate.onboarding import renewal_notice, share_notice
from maple_mate.share import service as share

from ..guild_helpers import refusal
from ..test_settings_server import Channel
from .helpers import ROOT, bot, fetch, insert, on_db
from .test_accounts import join

pytestmark = pytest.mark.db

GUILD, OTHER, NEW = 1, 2, 3
TOLD, ON, OFF, LATER = 101, 102, 103, 104  # 안내 전, 나옴, 본인이 끔, 안내 전
_STATE = "SELECT discord_user_id, share_shown FROM news_member WHERE guild_id = {}"
_MARKS = (
    "SELECT category, last_identifier FROM notice_state"
    " WHERE category LIKE 'share-told:%' ORDER BY 1"
)


class World:
    """소식 채널이 하나씩 있는 서버들과 봇."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.guilds: dict[int, SimpleNamespace] = {}
        self.channels: dict[int, Channel] = {}
        self.ready = True
        self.up = 3600.0  # 켜진 뒤 지난 초
        self.naps: list[float] = []
        self.config = SimpleNamespace(share_links="1", share_notice=True)

    def add(self, guild_id: int, *denied: str, fail=None, **setting) -> Channel:
        channel = Channel(guild_id * 100, *denied, fail=fail)
        channel.permissions_for = lambda _: Channel.permissions_for(channel, "메이트")
        me = SimpleNamespace(joined_at=None)
        guild = SimpleNamespace(id=guild_id, me=me, unavailable=False)
        self.guilds[guild_id] = channel.guild = guild
        self.channels[channel.id] = channel
        row = {"guild_id": guild_id, "channel_id": channel.id, "news_alert": True}
        insert(self.url, "channel_settings", [row | setting])
        return channel

    # 봇
    def is_ready(self) -> bool:
        return self.ready

    def get_guild(self, guild_id: int):
        return self.guilds.get(guild_id)

    def get_channel(self, channel_id: int):
        return self.channels.get(channel_id)

    async def fetch_channel(self, channel_id: int):
        raise refusal(404, 10003)

    def check(self, times: int = 1) -> None:
        """다시 켜진 봇이 소식을 확인한다."""
        here = renewal_notice._Process(started=renewal_notice.time.monotonic())
        here.started -= self.up
        renewal_notice._here = here

        async def go(sf):
            deps = SimpleNamespace(session_factory=sf, config=self.config)
            runs = (share_notice.run(self, deps) for _ in range(times))
            await asyncio.gather(*runs)

        bot(self.url, go)

    def state(self, guild_id: int = GUILD) -> dict[int, bool | None]:
        return dict(fetch(self.url, _STATE.format(guild_id)))


@pytest.fixture
def world(user_db, monkeypatch) -> World:
    world = World(user_db)
    join(user_db, *((GUILD, user) for user in (TOLD, ON, OFF, LATER)), (OTHER, TOLD))
    for user, on in ((ON, "true"), (OFF, "false")):
        _run(user_db, f"UPDATE news_member SET share_shown = {on}", user)

    async def nap(seconds: float) -> None:
        world.naps.append(seconds)

    world.now = datetime(2027, 1, 10, 15, tzinfo=KST)
    clock = SimpleNamespace(now=lambda tz: world.now)
    monkeypatch.setattr(share_notice, "datetime", clock)
    monkeypatch.setattr(share_notice.asyncio, "sleep", nap)
    monkeypatch.setattr(renewal_notice, "_here", renewal_notice._Process())
    return world


def _run(url: str, sql: str, user: int) -> None:
    sql = f"{sql} WHERE discord_user_id = {user}"
    on_db(url, lambda conn: conn.execute(sa.text(sql)))


BEFORE = {TOLD: None, ON: True, OFF: False, LATER: None}
AFTER = {TOLD: True, ON: True, OFF: False, LATER: True}


# ── 글 ──────────────────────────────────────────────────────────────────────


def test_the_words_say_what_comes_out_and_where_to_stop(world):
    channel = world.add(GUILD)
    world.check()
    [message] = channel.sent
    assert set(message) == {"embed", "view"}  # 그림과 멘션이 없다
    embed = message["embed"]
    text = f"{embed.title}\n{embed.description}"
    for word in ("캐릭터 이름", "비교 값", "디스코드가 없어도", "내 설정", "공유 링크"):
        assert word in text, word
    assert f"{share.KEEP.days}일" in text
    assert "@" not in text and len(embed.description.split("\n")) <= 3
    [button] = message["view"].children
    assert (button.label, button.custom_id) == ("내 설정", "mm:me:home")


# ── 누가 나오게 되나 ────────────────────────────────────────────────────────


def test_only_the_server_that_got_it_is_opened(world):
    """한 번만 나간다. 본인이 끈 것은 안내가 나가도 그대로다."""
    channel = world.add(GUILD)
    assert world.state() == BEFORE
    for _ in range(3):
        world.check()
    assert channel.tried == 1 and world.state() == AFTER
    assert world.state(OTHER) == {TOLD: None}  # 소식 채널이 없는 서버
    assert fetch(world.url, _MARKS) == [("share-told:1", "sent")]
    [(at,)] = fetch(world.url, "SELECT updated_at FROM notice_state")
    assert at is not None


def test_it_waits_while_compare_is_paused(world, turn_off):
    """한 번만 가는 글이다. 비교를 꺼 둔 동안에는 링크를 만들 화면이 없다(#156)."""
    channel = world.add(GUILD)
    turn_off("compare")
    world.check()
    assert channel.tried == 0 and world.state() == BEFORE
    turn_off()
    world.check()
    assert channel.tried == 1 and world.state() == AFTER


def test_many_at_once_send_one(world):
    channel = world.add(GUILD)
    world.check(times=5)
    assert channel.tried == 1 and world.state() == AFTER


def test_a_server_where_everyone_has_read_the_consent_is_left_alone(world):
    channel = world.add(NEW)
    join(world.url, (NEW, ON))
    _run(world.url, "UPDATE news_member SET share_shown = true", ON)
    world.check()
    assert not channel.tried and fetch(world.url, _MARKS) == []


def _share_off(world):
    world.config.share_links = "0"


def _share_close(world):
    world.config.share_links = "close"


def _notice_off(world):
    world.config.share_notice = False


def _just_started(world):
    world.up = 3599


def _early(world):
    world.now = world.now.replace(hour=9, minute=59)


def _late(world):
    world.now = world.now.replace(hour=22)


def _not_ready(world):
    world.ready = False


def _down(world):
    world.guilds[GUILD].unavailable = True


WAITS = [_share_off, _share_close, _notice_off, _just_started]
WAITS += [_early, _late, _not_ready, _down]


@pytest.mark.parametrize("hold", WAITS)
def test_it_waits_and_nobody_is_opened(world, hold):
    channel = world.add(GUILD)
    hold(world)
    world.check()
    assert not channel.tried and world.state() == BEFORE
    assert fetch(world.url, _MARKS) == []


CLOSED = {
    "권한 없음": (("send_messages",), {}),
    "링크 첨부 없음": (("embed_links",), {}),
    "참여자만 보던 채널": ((), {"news_private": True}),
    "멈춘 채널": ((), {"news_stopped_at": datetime(2027, 1, 1, tzinfo=KST)}),
    "공지 채널뿐": ((), {"news_alert": False, "notice_alert": True}),
}


@pytest.mark.parametrize("why", CLOSED)
def test_without_a_news_channel_to_write_in_they_stay_hidden(world, why):
    """채널을 다시 고르면 그때 나간다."""
    denied, setting = CLOSED[why]
    channel = world.add(GUILD, *denied, **setting)
    world.check()
    assert not channel.tried and world.state() == BEFORE
    assert fetch(world.url, _MARKS) == []

    channel.denied = ()
    bot(world.url, lambda sf: news.enable_channel(sf, GUILD, channel.id))
    world.check()
    assert channel.tried == 1 and world.state() == AFTER


@pytest.mark.parametrize("error", [refusal(403, 50001), refusal(404, 10003)])
def test_a_refused_message_opens_nobody_and_goes_again(world, error):
    channel = world.add(GUILD, fail=error)
    other = world.add(OTHER)
    world.check()
    assert channel.tried == 1 and world.state() == BEFORE
    assert other.tried == 1 and world.state(OTHER) == {TOLD: True}

    channel.fail = None
    world.check()
    assert len(channel.sent) == 1 and world.state() == AFTER
    assert other.tried == 1


@pytest.mark.parametrize("error", [TimeoutError(), OSError(), refusal(503)])
def test_a_message_that_may_have_gone_out_is_not_sent_twice(world, error, caplog):
    """올라갔는지 모르면 다시 올리지 않고, 확인하지 못했으니 열지도 않는다."""
    channel = world.add(GUILD, fail=error)
    with caplog.at_level(logging.WARNING):
        world.check()
    assert "guild=1" in caplog.text
    channel.fail = None
    world.check()
    assert channel.tried == 1 and world.state() == BEFORE
    assert fetch(world.url, _MARKS) == [("share-told:1", None)]


def _start(world: World) -> None:
    """봇이 켜진다."""
    bot(world.url, lambda sf: share_notice.start(SimpleNamespace(session_factory=sf)))


def test_a_bot_that_died_before_sending_says_so_when_it_starts(world, caplog):
    """표시만 남은 서버에는 다시 나가지 않는다. 몇 곳인지만 적고 서버 ID 는 적지 않는다."""
    guild = 987654321
    channel = world.add(guild)
    join(world.url, (guild, TOLD))
    _start(world)
    assert caplog.text == ""

    async def dies(**message):
        raise asyncio.CancelledError

    send, channel.send = channel.send, dies
    with pytest.raises(asyncio.CancelledError):
        world.check()
    channel.send = send
    world.check()
    assert not channel.tried and world.state(guild) == {TOLD: None}

    _start(world)
    [record] = caplog.records
    assert record.levelno == logging.WARNING and "1곳" in record.getMessage()
    assert str(guild) not in caplog.text

    # 적어 둔 절차대로 지우면 다음 확인에서 나간다. 방금 적은 표시와 나간 서버의 표시는 남는다
    text = (ROOT / "docs/STATE.md").read_text()
    [sql] = re.findall(r'psql -X -c "(DELETE FROM notice_state [^"]+)"', text)
    world.add(GUILD)
    world.check()
    on_db(world.url, lambda conn: conn.execute(sa.text(sql)))
    marks = [(f"share-told:{GUILD}", "sent"), (f"share-told:{guild}", None)]
    assert fetch(world.url, _MARKS) == marks
    older = "UPDATE notice_state SET updated_at = now() - interval '2 hours'"
    on_db(world.url, lambda conn: conn.execute(sa.text(older)))
    on_db(world.url, lambda conn: conn.execute(sa.text(sql)))
    assert fetch(world.url, _MARKS) == marks[:1]
    world.check()
    assert channel.tried == 1 and world.state(guild) == {TOLD: True}

    caplog.clear()
    _start(world)
    assert caplog.text == ""


def test_a_mark_with_nobody_waiting_is_not_worth_a_warning(world, caplog):
    """그 서버의 사람이 모두 스스로 정했다."""
    world.add(GUILD, fail=TimeoutError())
    world.check()
    for user in (TOLD, LATER):
        _run(world.url, "UPDATE news_member SET share_shown = false", user)
    caplog.clear()
    _start(world)
    assert caplog.text == ""


def test_servers_are_told_one_by_one(world):
    channels = [world.add(GUILD), world.add(OTHER)]
    world.check()
    assert [c.tried for c in channels] == [1, 1]
    assert world.naps == [renewal_notice.PACE]


def test_a_server_invited_again_starts_over(world):
    world.add(GUILD)
    world.check()

    async def leave(sf):
        await guilds.forget(sf, 7, GUILD, signalled=True, still_gone=lambda: True)

    bot(world.url, leave)
    assert fetch(world.url, _MARKS) == [] and world.state() == {}


def test_off_while_it_goes_out_stays_off(world):
    """글이 올라가는 사이에 끈 사람은 열지 않는다."""
    channel = world.add(GUILD)
    send = channel.send

    async def slow(**message):
        await send(**message)
        await asyncio.to_thread(
            _run, world.url, "UPDATE news_member SET share_shown = false", TOLD
        )

    channel.send = slow
    world.check()
    assert world.state() == AFTER | {TOLD: False}


def test_it_is_part_of_the_news_check(world, monkeypatch):
    from maple_mate.news import broadcast

    called = []

    async def run(bot, deps):
        called.append(bot)
        raise StopAsyncIteration  # 소식은 보지 않는다

    monkeypatch.setattr(share_notice, "run", run)
    with pytest.raises(StopAsyncIteration):
        asyncio.run(broadcast.run_news_job("봇", SimpleNamespace()))
    assert called == ["봇"]


def test_a_broken_check_does_not_stop_the_news(world, caplog):
    world.add(GUILD)
    renewal_notice._here = renewal_notice._Process(started=-1e9)
    deps = SimpleNamespace(session_factory=None, config=world.config)
    asyncio.run(share_notice.run(world, deps))
    assert "공유 링크 안내" in caplog.text


def test_the_next_day_is_no_different(world):
    """며칠 뒤에 소식 채널을 고른 서버에도 나간다."""
    world.check()
    world.now += timedelta(days=9)
    channel = world.add(GUILD)
    world.check()
    assert channel.tried == 1 and world.state() == AFTER
