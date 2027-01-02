"""기존 서버에 한 번 올리는 개편 안내 (#275). 디스코드와 DB 는 가짜다. 표시는 `tests/db/test_renewal_notice.py`."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import core
from maple_mate.news import broadcast, service
from maple_mate.news.service import Place
from maple_mate.nexon.client import KST
from maple_mate.onboarding import renewal_notice as notice
from maple_mate.onboarding import share_notice
from maple_mate.onboarding.welcome import TUTORIAL_URL

from .guild_helpers import refusal
from .test_settings_server import Channel

OPENED = datetime(2027, 1, 2, 13, tzinfo=KST)  # 0.2.0 베타를 처음 켠 때
NOON = OPENED + timedelta(hours=2)
FIRST = (
    "이제 서버의 명령은 `/비교`와 `/일정` 둘이에요. `/비교`로 전투력, 레벨, 강화 운, 아이템을"
    " 한 번에 비교하고, `/일정`으로 보스 약속과 길드 일정을 잡아요"
)
SECOND = "등록한 키와 캐릭터는 그대로예요. 비교에는 참여한 친구만 나오니 아직이라면 참여하기를 눌러 주세요"
SWITCHES = "전부터 참여한 분은 강화, 파괴, 업적 소식이 처음에는 꺼져 있어요. 내 설정의 참여에서 켤 수 있어요"
COUNTED = "앞으로는 업적 소식을 끈 참여자의 업적도 조회해요. 이 서버에서 몇 번째인지 셀 때만 쓰고 이름은 나오지 않아요"
PRIVATE = "참여자만 보던 방식이 없어져 소식이 멈췄어요. 소식을 올릴 채널을 골라 주세요"
NO_NEWS = "소식을 올릴 채널을 고르면 친구들의 소식이 올라와요"


class World:
    """봇이 있는 서버들과 `notice_state` 의 한 줄."""

    def __init__(self) -> None:
        self.known: dict[int, SimpleNamespace] = {}
        self.places: dict[int, list[tuple[Place, int]]] = {}
        self.quiet: set[int] = set()  # `소식 없이 쓰기`를 고른 서버
        self.ready = True
        self.mark: str | None = None
        self.opened = OPENED
        self.now = NOON
        self.up = 3600.0  # 켜진 뒤 지난 초
        self.db_down = False
        self.naps: list[float] = []
        self.told: list[int] = []  # 업적의 문장이 든 안내가 올라갔다고 적은 서버
        self.fetched: list[int] = []
        self.config = SimpleNamespace(
            renewal_notice=True, game_achievements=True, share_notice=False
        )
        self.deps = SimpleNamespace(session_factory="DB", config=self.config)

    def add(self, guild_id: int, *channels, joined=OPENED - timedelta(days=1), **more):
        """channels = (종류, 채널)들. 받은 차례대로 올려 본다."""
        self.places[guild_id] = [(place, c.id) for place, c in channels]
        everything = {c.id: c for _, c in channels if c.id not in more.get("gone", ())}
        me = SimpleNamespace(joined_at=joined)
        for _, channel in channels:
            channel.permissions_for = lambda m, c=channel: Channel.permissions_for(
                c, "메이트"
            )
        guild = self.known[guild_id] = SimpleNamespace(
            id=guild_id,
            me=more.get("me", me),
            unavailable=more.get("unavailable", False),
            channels=everything,
        )
        for _, channel in channels:
            channel.guild = guild
        return [c for _, c in channels]

    # 봇
    def is_ready(self):
        return self.ready

    def get_guild(self, guild_id):
        return self.known.get(guild_id)

    @property
    def guilds(self):
        return list(self.known.values())

    def get_channel(self, channel_id):
        for guild in self.known.values():
            if channel_id in guild.channels:
                return guild.channels[channel_id]
        return None

    async def fetch_channel(self, channel_id):
        self.fetched.append(channel_id)
        raise refusal(404, 10003)

    async def check(self) -> None:
        notice._here.started = notice.time.monotonic() - self.up
        await notice.run(self, self.deps)

    def restart(self) -> None:
        notice._here = notice._Process()


@pytest.fixture
def world(monkeypatch) -> World:
    world = World()

    async def opened(sf):
        if world.db_down:
            raise RuntimeError("DB")
        return None if world.mark else world.opened

    async def close(sf, mark):
        taken, world.mark = world.mark is None, world.mark or mark
        return taken

    async def mark_told(sf, guild_id):
        world.told.append(guild_id)

    async def notice_places(sf):
        return world.places

    async def quiet_guilds(sf):
        return world.quiet

    async def nap(seconds):
        world.naps.append(seconds)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return world.now

    monkeypatch.setattr(notice, "_opened", opened)
    monkeypatch.setattr(notice, "_close", close)
    monkeypatch.setattr(notice, "_mark_told", mark_told)
    monkeypatch.setattr(notice, "_quiet_guilds", quiet_guilds)
    monkeypatch.setattr(service, "notice_places", notice_places)
    monkeypatch.setattr(notice, "datetime", Clock)
    monkeypatch.setattr(notice.asyncio, "sleep", nap)
    monkeypatch.setattr(notice, "_here", notice._Process())
    return world


def _message(channel) -> tuple[list[str], str | None, list]:
    """(줄들, 꼬리말, 메뉴와 버튼)."""
    (message,) = channel.sent
    embed = message["embed"]
    return embed.description.split("\n"), embed.footer.text, message["view"].children


# ── 글 ──────────────────────────────────────────────────────────────────────


async def test_a_server_with_news_gets_four_lines_and_three_buttons(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    await world.check()
    (message,) = channel.sent
    assert set(message) == {"embed", "view"}  # 그림 파일과 멘션이 없다
    embed = message["embed"]
    assert embed.title == "메이트가 새로워졌어요"
    assert embed.thumbnail.url is None and embed.image.url is None
    assert not embed.fields and "@" not in embed.description

    lines, footer, (join, mine, guide) = _message(channel)
    assert lines == [FIRST, SECOND, SWITCHES, COUNTED] and footer is None
    assert (join.label, join.custom_id) == ("참여하기", "mm:start:open")
    assert join.style is discord.ButtonStyle.primary
    assert (mine.label, mine.custom_id) == ("내 설정", "mm:me:home")
    assert (guide.label, guide.url) == ("사용법", TUTORIAL_URL)


async def test_game_achievements_are_only_mentioned_while_they_are_open(world):
    world.config.game_achievements = False
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    await world.check()
    [*_, line] = _message(channel)[0]
    assert line == (
        "전부터 참여한 분은 강화 소식과 파괴 소식이 처음에는 꺼져 있어요."
        " 내 설정의 참여에서 켤 수 있어요"
    )


@pytest.mark.parametrize(
    ("places", "line"),
    [
        ([Place.PRIVATE], PRIVATE),
        ([Place.PRIVATE, Place.NOTICE], PRIVATE),
        ([Place.EXP], NO_NEWS),
        ([Place.NOTICE], NO_NEWS),
        ([Place.SUNDAY], NO_NEWS),
    ],
)
async def test_a_server_without_news_also_gets_the_channel_menu(world, places, line):
    channels = world.add(1, *((p, Channel(100 + i)) for i, p in enumerate(places)))
    await world.check()
    lines, footer, (menu, *buttons) = _message(channels[0])
    assert lines == [FIRST, SECOND, line, COUNTED]
    assert menu.custom_id == "mm:server:news"
    assert footer == "소식 채널은 서버 관리 권한이 있는 분만 정할 수 있어요"
    assert [b.label for b in buttons] == ["참여하기", "내 설정", "사용법"]


@pytest.mark.parametrize(
    "place", [Place.PRIVATE, Place.EXP, Place.NOTICE, Place.SUNDAY]
)
async def test_a_server_that_chose_no_news_is_not_asked_again(world, place):
    """`소식 없이 쓰기`를 고른 서버의 글에는 소식 이야기도 채널 메뉴도 없다 (#348)."""
    world.quiet = {1}
    [quiet] = world.add(1, (place, Channel(100)))
    [other] = world.add(2, (Place.NOTICE, Channel(200)))
    await world.check()
    lines, footer, buttons = _message(quiet)
    assert lines == [FIRST, SECOND, COUNTED] and footer is None
    assert [b.label for b in buttons] == ["참여하기", "내 설정", "사용법"]
    assert _message(other)[0][2] == NO_NEWS  # 다른 서버는 그대로다


async def test_a_server_that_picked_a_channel_again_is_like_the_others(world):
    """채널을 다시 골라도 표시는 남아 있다. 그 채널에 쓸 수 없어 다른 채널에 올려도 같다."""
    world.quiet = {1, 2}
    [news] = world.add(1, (Place.NEWS, Channel(100)))
    _, other = world.add(
        2, (Place.NEWS, Channel(200, "send_messages")), (Place.NOTICE, Channel(201))
    )
    await world.check()
    assert _message(news)[0] == [FIRST, SECOND, SWITCHES, COUNTED]
    lines, _, (menu, *_) = _message(other)
    assert lines[2] == NO_NEWS and menu.custom_id == "mm:server:news"


# ── 때 ──────────────────────────────────────────────────────────────────────


def _off(world):
    world.config.renewal_notice = False


def _just_started(world):
    world.up = 3599


def _early(world):
    world.now = OPENED + timedelta(hours=20, minutes=59)  # 다음 날 09:59


def _late(world):
    world.now = OPENED + timedelta(hours=9)  # 22:00


@pytest.mark.parametrize("hold", [_off, _just_started, _early, _late])
async def test_it_waits_and_stays_open(world, hold):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    hold(world)
    await world.check()
    assert not channel.tried and world.mark is None

    world.config.renewal_notice, world.up, world.now = True, 3600, NOON
    await world.check()
    assert len(channel.sent) == 1


@pytest.mark.parametrize("name", ["compare", "start"])
async def test_it_waits_for_what_it_invites_to(world, turn_off, name):
    """한 번만 가는 글이라, 누르면 쉬는 안내가 나오는 동안에는 올리지 않는다."""
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    turn_off(name)
    await world.check()
    assert not channel.tried and world.mark is None
    turn_off()
    await world.check()
    assert len(channel.sent) == 1


@pytest.mark.parametrize("hour", [10, 21])
async def test_the_first_and_the_last_hour(world, hour):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    world.now = datetime(2027, 1, 3, hour, 45, tzinfo=KST)
    await world.check()
    assert len(channel.sent) == 1


async def test_it_waits_through_the_beta_and_goes_once_with_the_release(world):
    """베타 동안은 꺼 두고 1.0.0 뒤에 켠다. 베타 때 들어온 서버에는 가지 않는다 (#364)."""
    [old] = world.add(1, (Place.NEWS, Channel(100)))
    [new] = world.add(2, (Place.NEWS, Channel(200)), joined=OPENED + timedelta(days=3))
    world.config.renewal_notice = False
    for day in range(9):  # 0.2.1 을 내느라 여러 번 다시 켠다
        world.now = NOON + timedelta(days=day)
        world.restart()
        await world.check()
    assert not old.tried and world.mark is None

    world.restart()
    world.config.renewal_notice, world.up = True, 3599
    await world.check()
    assert not old.tried  # 켠 뒤 다시 1시간을 센다
    world.up = 3600
    for _ in range(2):
        await world.check()
    assert (old.tried, new.tried, world.mark) == (1, 0, "sent")


async def test_the_last_day_is_the_thirtieth(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    world.now = OPENED + timedelta(days=30, hours=-1)
    await world.check()
    assert len(channel.sent) == 1


async def test_after_thirty_days_it_is_closed_without_sending(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    world.now = OPENED + timedelta(days=30)
    world.config.renewal_notice = False
    await world.check()
    assert world.mark is None  # 꺼져 있으면 건드리지 않는다
    world.config.renewal_notice = True
    await world.check()
    assert not channel.tried and world.mark == "closed"


async def test_nothing_runs_before_the_bot_started(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    await notice.run(world, world.deps)
    assert not channel.tried and world.mark is None


# ── 한 번 ───────────────────────────────────────────────────────────────────


async def test_it_is_sent_once_even_after_restarts(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    for _ in range(3):
        await world.check()
        await world.check()
        world.restart()
    assert channel.tried == 1 and world.mark == "sent"


async def test_a_closed_notice_is_not_read_again(world, monkeypatch):
    world.add(1, (Place.NEWS, Channel(100)))
    await world.check()
    monkeypatch.setattr(notice, "_opened", None)  # 부르면 오류 로그가 난다
    await world.check()
    assert notice._here.closed


async def test_the_mark_is_written_before_the_first_message(world):
    """보내는 도중 봇이 꺼지면 남은 서버에는 가지 않고, 받은 서버에 또 가지도 않는다."""
    first, second = Channel(100), Channel(200)
    first.fail = asyncio.CancelledError()  # 봇이 꺼진다
    world.add(1, (Place.NEWS, first))
    world.add(2, (Place.NEWS, second))
    with pytest.raises(asyncio.CancelledError):
        await world.check()
    assert world.mark == "sent"
    world.restart()
    first.fail = None
    await world.check()
    assert (first.tried, second.tried) == (1, 0)


async def test_another_bot_took_it(world, monkeypatch):
    async def taken(sf, mark):
        return False

    monkeypatch.setattr(notice, "_close", taken)
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    await world.check()
    assert not channel.tried


async def test_a_broken_db_is_tried_at_the_next_check(world, caplog):
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    world.db_down = True
    await world.check()
    assert "리뉴얼 안내" in caplog.text and world.mark is None
    world.db_down = False
    await world.check()
    assert len(channel.sent) == 1


@pytest.mark.parametrize("later", [timedelta(), timedelta(days=30)])
async def test_a_bot_that_is_not_ready_does_not_look(world, caplog, later):
    """준비되기 전에는 서버가 안 보인다. 0곳이라고 적지도, 기한이 지났다고 닫지도 않는다 (#348)."""
    caplog.set_level(logging.INFO)
    [channel] = world.add(1, (Place.NEWS, Channel(100)))
    world.now, world.ready = NOON + later, False
    await world.check()
    assert not caplog.records and world.mark is None and not notice._here.counted
    world.now, world.ready = NOON, True
    await world.check()
    assert "올릴 서버 1곳" in caplog.text and len(channel.sent) == 1


async def test_a_server_out_of_sight_holds_everyone(world, caplog):
    """한 서버라도 안 보이면 다음 확인으로 미룬다. 모두 보이면 한 번 올린다 (#348)."""
    channels = [Channel(100), Channel(200)]
    for guild_id, channel in enumerate(channels, start=1):
        world.add(guild_id, (Place.NEWS, channel))
    world.known[2].unavailable = True
    await world.check()
    assert not any(c.tried for c in channels) and world.mark is None
    [warning] = [r for r in caplog.records if r.levelname == "WARNING"]
    assert "1곳이 안 보여" in warning.getMessage()
    world.known[2].unavailable = False
    for _ in range(2):
        await world.check()
    assert [c.tried for c in channels] == [1, 1] and world.mark == "sent"


async def test_no_server_in_sight_does_not_use_up_the_chance(world):
    """디스코드 장애로 모두 안 보이면 다음 확인에서 다시 본다."""
    [channel] = world.add(1, (Place.NEWS, Channel(100)), unavailable=True)
    await world.check()
    assert world.mark is None
    world.known[1].unavailable = False
    await world.check()
    assert len(channel.sent) == 1


# ── 어느 서버 ───────────────────────────────────────────────────────────────


async def test_only_servers_from_before_the_renewal(world):
    old, *others = (Channel(i) for i in range(100, 105))
    world.add(1, (Place.NEWS, old), joined=OPENED - timedelta(seconds=1))
    world.add(2, (Place.NEWS, others[0]), joined=OPENED)
    world.add(3, (Place.NEWS, others[1]), joined=OPENED + timedelta(minutes=30))
    world.add(4, (Place.NEWS, others[2]), joined=None)
    world.add(5, (Place.NEWS, others[3]), me=None)
    world.places[6] = [(Place.NEWS, 999)]  # 봇이 나간 서버
    world.add(7)  # 고른 채널이 없는 서버
    del world.places[7]
    await world.check()
    assert len(old.sent) == 1
    assert not any(channel.tried for channel in others)


async def test_a_server_that_joined_while_it_was_off_does_not_get_it(world):
    """늦게 켜도 처음 켜진 시각이 기준이다."""
    new, old = Channel(100), Channel(200)
    world.add(1, (Place.NEWS, new), joined=OPENED + timedelta(days=2))
    world.add(2, (Place.NEWS, old))
    world.now = OPENED + timedelta(days=5)
    await world.check()
    assert (new.tried, old.tried) == (0, 1)


# ── 어느 채널 ───────────────────────────────────────────────────────────────


async def test_one_channel_a_server_even_with_many(world):
    channels = world.add(1, *((Place.NEWS, Channel(i)) for i in (100, 101, 102)))
    await world.check()
    assert [c.tried for c in channels] == [1, 0, 0]


@pytest.mark.parametrize("denied", ["view_channel", "send_messages", "embed_links"])
async def test_a_channel_without_permission_is_passed_without_trying(world, denied):
    """소식 채널에 쓸 수 없어 다른 채널에 올릴 때는 채널을 다시 고르게 한다."""
    news, other = world.add(
        1, (Place.NEWS, Channel(100, denied)), (Place.NOTICE, Channel(101))
    )
    await world.check()
    assert (news.tried, other.tried) == (0, 1)
    lines, _, (menu, *_) = _message(other)
    assert lines[2] == NO_NEWS and menu.custom_id == "mm:server:news"


async def test_attach_files_is_not_needed(world):
    [channel] = world.add(1, (Place.NEWS, Channel(100, "attach_files")))
    await world.check()
    assert len(channel.sent) == 1


@pytest.mark.parametrize("answer", [refusal(403, 50013), refusal(404, 10003)])
async def test_a_refused_channel_goes_to_the_next(world, answer):
    first, second = world.add(
        1, (Place.NEWS, Channel(100, fail=answer)), (Place.NEWS, Channel(101))
    )
    await world.check()
    assert (first.tried, len(second.sent)) == (1, 1)


async def test_a_deleted_channel_goes_to_the_next(world):
    _, second = world.add(
        1, (Place.NEWS, Channel(100)), (Place.SUNDAY, Channel(101)), gone=[100]
    )
    await world.check()
    assert world.fetched == [100] and len(second.sent) == 1


@pytest.mark.parametrize("answer", [TimeoutError(), refusal(503), OSError()])
async def test_a_message_that_may_have_arrived_is_not_sent_elsewhere(world, answer):
    first, second = world.add(
        1, (Place.NEWS, Channel(100, fail=answer)), (Place.NEWS, Channel(101))
    )
    [next_server] = world.add(2, (Place.NEWS, Channel(200)))
    await world.check()
    assert (first.tried, second.tried) == (1, 0)
    assert len(next_server.sent) == 1  # 한 서버의 실패가 다음 서버를 막지 않는다


async def test_nowhere_to_write_is_only_logged(world, caplog):
    caplog.set_level(logging.INFO)
    world.add(1, (Place.NEWS, Channel(100, "send_messages")))
    [channel] = world.add(2, (Place.NEWS, Channel(200)))
    await world.check()
    assert len(channel.sent) == 1 and world.mark == "sent" and world.told == [2]
    assert "리뉴얼 안내: 서버 2곳 중 1곳" in caplog.text


# ── 많은 서버 ───────────────────────────────────────────────────────────────


async def test_many_servers_are_sent_one_by_one_with_a_pause(world):
    order: list[int] = []

    class Busy(Channel):
        async def send(self, **kwargs):
            assert len(world.naps) == len(order)  # 앞 서버 뒤에 한 번씩 쉬었다
            order.append(self.id)
            await super().send(**kwargs)

    for guild_id in range(1, 301):
        world.add(guild_id, (Place.NEWS, Busy(1000 + guild_id)))
    await world.check()
    assert order == [1000 + i for i in range(1, 301)]
    assert world.naps == [notice.PACE] * 299
    assert notice.PACE >= 1


# ── 로그 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("on", [True, False])
async def test_the_number_of_servers_is_logged_before_it_goes(world, caplog, on):
    """켜기 전에도 몇 곳에 갈지 본다. 한 번 켜질 때 한 줄이다."""
    caplog.set_level(logging.INFO)
    world.config.renewal_notice, world.up = on, 0
    world.add(1, (Place.NEWS, Channel(100)))
    world.add(2, (Place.NEWS, Channel(200)), joined=OPENED + timedelta(hours=1))
    await world.check()
    await world.check()
    [line] = [r.getMessage() for r in caplog.records]
    assert line == f"리뉴얼 안내: 올릴 서버 1곳 ({'켜짐' if on else '꺼짐'})"


# ── 붙는 곳 ─────────────────────────────────────────────────────────────────


async def test_the_news_job_calls_it_and_goes_on(monkeypatch):
    done: list[str] = []

    async def note(name, result=None):
        done.append(name)
        return result

    async def last_daily(sf):
        return None

    monkeypatch.setattr(notice, "_here", notice._Process(started=-86400.0))
    monkeypatch.setattr(notice, "_check", lambda *a: note("안내"))
    monkeypatch.setattr(broadcast, "_remove_boards", lambda *a: note("현황판"))
    monkeypatch.setattr(broadcast, "collect", lambda *a: note("소식", []))
    monkeypatch.setattr(broadcast, "find_enhanced", lambda *a: note("강화", ({}, {})))
    monkeypatch.setattr(broadcast, "find_achieved", lambda *a: note("업적", {}))
    monkeypatch.setattr(service, "fetch_current", lambda *a: note("조회", {}))
    monkeypatch.setattr(service, "last_daily", last_daily)
    monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)
    await broadcast.run_news_job(None, SimpleNamespace(session_factory="DB"))
    assert done == ["현황판", "안내", "소식", "조회", "강화", "업적"]


@pytest.mark.parametrize(
    ("up", "removed"), [(None, 0), (0, 0), (3599, 0), (3600, 1), (90000, 1)]
)
async def test_old_boards_stay_for_the_first_hour(monkeypatch, up, removed):
    """배포한 지 한 시간 안에 되돌리면 옛 참여 현황판이 남아 있다 (#355)."""
    calls = []

    async def remove(*args):
        calls.append(args)
        raise asyncio.CancelledError  # 뒤의 일은 보지 않는다

    async def stop(*args):
        raise asyncio.CancelledError

    if up is not None:
        monkeypatch.setattr(notice, "time", SimpleNamespace(monotonic=lambda: up))
        notice._here.started = 0.0
    monkeypatch.setattr(broadcast, "_remove_boards", remove)
    monkeypatch.setattr(notice, "run", stop)
    with pytest.raises(asyncio.CancelledError):
        await broadcast.run_news_job(None, None)
    assert len(calls) == removed


async def test_the_news_goes_on_when_the_notice_breaks(monkeypatch, caplog):
    async def broken(*args):
        raise RuntimeError("안내")

    monkeypatch.setattr(notice, "_here", notice._Process(started=0.0))
    monkeypatch.setattr(notice, "_check", broken)
    await notice.run(None, None)
    assert "리뉴얼 안내" in caplog.text


@pytest.mark.parametrize("db_down", [True, False])
async def test_starting_the_bot_opens_it_before_the_scheduler(
    world, monkeypatch, db_down
):
    order: list[str] = []
    opened = notice._opened

    async def nothing(*args, **kwargs):
        return []

    async def seen(sf):
        order.append("행")
        return await opened(sf)

    async def hidden(sf):
        order.append("공유 링크 안내")
        if db_down:
            raise OSError
        return 0

    monkeypatch.setattr(notice, "_opened", seen)
    monkeypatch.setattr(share_notice, "_unsent", hidden)
    monkeypatch.setattr(core.emojis, "sync", nothing)
    monkeypatch.setattr(core, "start_scheduler", lambda *a: order.append("스케줄러"))
    bot = core.MapleMateBot(deps=world.deps, dev_guild_id=None)
    monkeypatch.setattr(bot.tree, "sync", nothing)
    world.db_down = db_down
    await bot.setup_hook()
    assert order == ["행", "공유 링크 안내", "스케줄러"]
    assert notice._here.started is not None
