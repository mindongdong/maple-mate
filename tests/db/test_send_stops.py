"""보낼 수 없어 멈춘 소식 채널과 알림 DM 을 실제 Postgres 에서 (#131) — 저장, 대상에서 빠지기, 다시 켜기."""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maple_mate.bot.dm import Delivery
from maple_mate.news import broadcast, daily
from maple_mate.news import service as news
from maple_mate.notification import dm, scheduler
from maple_mate.notification import service as notification
from maple_mate.registration import legacy
from maple_mate.registration import service as registration
from maple_mate.scheduler import service as reminders

from ..news_helpers import CONFIG
from ..test_dm_block import BLOCKED, PASSING, Bot
from ..test_news_exceptions import CLOSED, _Channel
from .helpers import alembic, bot, fetch, insert
from .test_accounts import (
    CIPHER,
    FRIEND,
    ME,
    add_characters,
    add_profile,
    join,
    register_key,
)
from .test_news_guilds import Discord, Nexon
from .test_scheduler_alert import alerts as alerts  # noqa: F401
from .test_scheduler_alert import subscribe

pytestmark = pytest.mark.db

GUILD, OTHER_GUILD = 1, 2
CHANNELS = (
    "SELECT guild_id, channel_id, news_alert, news_stopped_at IS NOT NULL"
    " FROM channel_settings ORDER BY 1, 2"
)
BLOCKS = "SELECT discord_user_id FROM user_dm_block ORDER BY 1"


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_migration_only_adds_and_comes_back(user_db):
    def move(*args: str) -> None:
        run = alembic(user_db, *args)
        assert run.returncode == 0, run.stderr

    move("downgrade", "d2e7b4a9c613")
    seen = datetime(2026, 12, 1, tzinfo=UTC)
    insert(user_db, "user_notification", [{"discord_user_id": ME, "kind": "notice"}])
    insert(
        user_db,
        "channel_settings",
        [
            {"guild_id": 1, "channel_id": 5, "news_alert": True, "notice_alert": True},
            {"guild_id": 2, "channel_id": 6, "news_alert": False, "notice_alert": True},
        ],
    )
    mark = {"discord_user_id": ME, "kind": "starforce", "seen_at": seen}
    insert(user_db, "news_enhance_mark", [mark])

    def rows() -> list[list[str]]:
        tables = ("channel_settings", "user_notification", "news_enhance_mark")
        return [fetch(user_db, f"SELECT t::text FROM {t} t ORDER BY 1") for t in tables]

    before = rows()
    move("upgrade", "e6b1f4d8c729")
    assert fetch(user_db, CHANNELS) == [(1, 5, True, False), (2, 6, False, False)]
    assert fetch(user_db, BLOCKS) == []
    assert rows()[1:] == before[1:]
    insert(user_db, "user_dm_block", [{"discord_user_id": ME}])
    move("downgrade", "d2e7b4a9c613")
    assert rows() == before
    move("upgrade", "head")
    move("check")


# ── 소식 채널 ───────────────────────────────────────────────────────────────


def _on(url: str, *places: tuple[int, int]) -> None:
    insert(
        url,
        "channel_settings",
        [{"guild_id": g, "channel_id": c, "news_alert": True} for g, c in places],
    )


def _remember(url: str, *guilds: int) -> None:
    """서버마다 비교 기억과 보낼 일일 소식 한 줄."""

    async def work(sf):
        now = datetime.now(UTC)
        for guild in guilds:
            entries = {"a": news.Entry(280, 280.1), "b": news.Entry(280, 280.2)}
            pairs = {("a", "b"): news.PairState("b", 0.1)}
            await news.save_state(sf, guild, news.Realm.MAIN, entries, pairs)
            feat = daily.Feat(news.Realm.MAIN, "a", "level", 280)
            await news.add_overflow(sf, guild, [feat], now)

    bot(url, work)


def _memory(url: str) -> list[set[int]]:
    tables = ("news_state", "news_pair_state", "news_pending")
    return [{g for (g,) in fetch(url, f"SELECT guild_id FROM {t}")} for t in tables]


def test_stopping_is_only_for_that_channel_and_keeps_the_first_time(user_db):
    _on(user_db, (GUILD, 5), (OTHER_GUILD, 6))
    _remember(user_db, GUILD, OTHER_GUILD)
    times = []
    for _ in range(2):
        bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 5))
        [(at,)] = fetch(
            user_db,
            "SELECT news_stopped_at FROM channel_settings WHERE channel_id = 5",
        )
        times.append(at)
    assert times[0] == times[1] is not None
    assert bot(user_db, news.enabled_channels) == [(OTHER_GUILD, 6)]
    assert bot(user_db, lambda sf: news.is_stopped(sf, GUILD)) is True
    assert bot(user_db, lambda sf: news.is_stopped(sf, OTHER_GUILD)) is False
    # 멈춘 서버의 기억만 지워진다. 켜 둔 설정은 남는다
    assert _memory(user_db) == [{OTHER_GUILD}] * 3
    assert fetch(user_db, CHANNELS)[0] == (GUILD, 5, True, True)


def test_the_memory_stays_while_another_channel_is_on(user_db):
    _on(user_db, (GUILD, 5), (GUILD, 6))
    _remember(user_db, GUILD)
    bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 5))
    assert _memory(user_db) == [{GUILD}] * 3
    assert bot(user_db, news.enabled_channels) == [(GUILD, 6)]
    assert bot(user_db, lambda sf: news.is_stopped(sf, GUILD)) is True


@pytest.mark.parametrize("picked", [5, 7], ids=["같은 채널", "다른 채널"])
def test_picking_a_channel_clears_the_stop(user_db, picked):
    _on(user_db, (GUILD, 5), (OTHER_GUILD, 6))
    for guild, channel in ((GUILD, 5), (OTHER_GUILD, 6)):
        bot(user_db, lambda sf, g=guild, c=channel: news.stop_channel(sf, g, c))
    _remember(user_db, GUILD)  # 돌던 확인이 뒤늦게 저장한 것
    bot(user_db, lambda sf: news.enable_channel(sf, GUILD, picked))
    assert bot(user_db, news.enabled_channels) == [(GUILD, picked)]
    assert bot(user_db, lambda sf: news.is_stopped(sf, GUILD)) is False
    assert bot(user_db, lambda sf: news.is_stopped(sf, OTHER_GUILD)) is True
    assert _memory(user_db) == [set()] * 3  # 다시 첫 확인이다


def test_turning_a_stopped_channel_off_leaves_nothing_to_tell(user_db):
    _on(user_db, (GUILD, 5))
    bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 5))
    assert bot(user_db, lambda sf: news.disable_channel(sf, GUILD)) is True
    assert fetch(user_db, CHANNELS) == [(GUILD, 5, False, False)]
    bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 5))  # 보내는 사이에 껐다
    assert bot(user_db, lambda sf: news.is_stopped(sf, GUILD)) is False


# ── 채널을 고른 적 없는 서버 (#273) ─────────────────────────────────────────


def _unset(url: str) -> bool:
    return bot(url, lambda sf: news.channel_unset(sf, GUILD))


def test_a_server_that_never_picked_is_unset_once_someone_joins(user_db):
    settings = {"guild_id": GUILD, "channel_id": 5, "notice_alert": True}
    insert(user_db, "channel_settings", [settings])  # 공지만 켰다
    _on(user_db, (OTHER_GUILD, 6))
    assert _unset(user_db) is False  # 참여자가 없다
    add_profile(user_db, ME)
    join(user_db, (OTHER_GUILD, ME))
    assert _unset(user_db) is False
    join(user_db, (GUILD, ME))
    assert _unset(user_db) is True
    assert bot(user_db, lambda sf: news.channel_unset(sf, OTHER_GUILD)) is False
    fetch(user_db, "UPDATE user_profile SET key_invalid_at = now() RETURNING 1")
    assert _unset(user_db) is False  # 비교와 소식에 나올 사람이 없다


@pytest.mark.parametrize("off", ["켜짐", "멈춤", "비공개", "고르지 않음"])
def test_turning_the_news_off_is_remembered(user_db, off):
    """`소식 없이 쓰기` 와 서버 설정의 빈 메뉴가 부르는 것이 같다. 표시는 DB 에 있어 다시 켜도 남는다."""
    add_profile(user_db, ME)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME))
    if off != "고르지 않음":
        _on(user_db, (GUILD, 5))
    if off == "멈춤":
        bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 5))
    if off == "비공개":
        fetch(user_db, "UPDATE channel_settings SET news_private = true RETURNING 1")
    assert _unset(user_db) is (off == "고르지 않음")
    for _ in range(2):  # 두 번 눌러도 같다
        bot(user_db, lambda sf: news.disable_channel(sf, GUILD))
        assert _unset(user_db) is False
    assert not bot(user_db, lambda sf: news.is_stopped(sf, GUILD))
    assert not bot(user_db, lambda sf: news.needs_channel(sf, GUILD))
    assert bot(user_db, lambda sf: news.channel_unset(sf, OTHER_GUILD)) is True

    bot(user_db, lambda sf: news.enable_channel(sf, GUILD, 7))
    assert bot(user_db, news.enabled_channels) == [(GUILD, 7)]
    bot(user_db, lambda sf: news.stop_channel(sf, GUILD, 7))  # 다시 고른 뒤 막혔다
    assert bot(user_db, lambda sf: news.is_stopped(sf, GUILD)) is True


def test_the_job_stops_one_server_and_the_other_goes_on(user_db, monkeypatch):
    monkeypatch.setattr(daily, "due", lambda now, last: False)
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아")
    guilds = (GUILD, OTHER_GUILD)
    join(user_db, *((g, u) for g in guilds for u in (ME, FRIEND)))
    _on(user_db, (GUILD, GUILD), (OTHER_GUILD, OTHER_GUILD))
    nexon, discord = Nexon(), Discord()
    places = {g: _Channel(g) for g in guilds}
    discord.get_channel = places.get

    def check() -> list[int]:
        """이번에 서버마다 온 메시지 수."""
        before = [len(places[g].sent) for g in guilds]
        nexon.calls.clear()
        deps = {"nexon": nexon, "cipher": CIPHER, "config": CONFIG}
        bot(
            user_db,
            lambda sf: broadcast.run_news_job(
                discord,
                SimpleNamespace(session_factory=sf, **deps),
            ),
        )
        return [len(places[g].sent) - n for g, n in zip(guilds, before, strict=True)]

    assert check() == [0, 0]
    nexon.rate["me"] = 25.0
    places[GUILD].fail = PASSING["503"]
    assert check() == [0, 1]
    assert fetch(user_db, CHANNELS)[0] == (GUILD, GUILD, True, False)

    yesterday = date.today() - timedelta(days=1)  # 같은 두 사람의 소식은 하루 하나
    monkeypatch.setattr(broadcast, "news_day", lambda now: yesterday)
    nexon.rate["friend"] = 30.0
    places[GUILD].fail = CLOSED["권한 없음"]
    assert check() == [0, 1]
    assert fetch(user_db, CHANNELS)[0] == (GUILD, GUILD, True, True)
    places[GUILD].fail = None
    nexon.rate["me"] = 35.0
    check()
    assert places[GUILD].sent == [] and places[GUILD].tried == 2
    assert {g for (g,) in fetch(user_db, "SELECT guild_id FROM news_state")} == {
        OTHER_GUILD
    }

    bot(user_db, lambda sf: news.enable_channel(sf, GUILD, GUILD))
    assert check()[0] == 0  # 멈춘 동안의 역전은 쏟아지지 않는다
    nexon.rate["friend"] = 40.0
    assert check()[0] == 1


# ── DM ──────────────────────────────────────────────────────────────────────


def _alerts_on(url: str, *users: int) -> None:
    insert(
        url,
        "user_notification",
        [
            {"discord_user_id": u, "kind": k}
            for u in users
            for k in ("notice", "sunday")
        ],
    )
    for user in users:
        add_profile(url, user)
    subscribe(url, *users)


def _receivers(url: str) -> list[list[int]]:
    """공지, 썬데이, 21시 스케줄러 알림을 받을 사람."""

    async def work(sf):
        due = await reminders.subscriptions_at_hour(sf, 21)
        return [
            sorted(await notification.dm_subscriber_users(sf, kind))
            for kind in ("notice", "sunday")
        ] + [sorted(s.discord_user_id for s in due)]

    return bot(url, work)


def _saved(url: str) -> list[tuple]:
    return fetch(
        url, "SELECT discord_user_id, kind FROM user_notification ORDER BY 1, 2"
    ) + fetch(
        url,
        "SELECT discord_user_id, hour, enabled FROM user_scheduler_subscription"
        " ORDER BY 1",
    )


def _notice(url: str, sender: Bot) -> int:
    embeds = scheduler.build_event_embeds(
        [notification.SundayEvent("썬데이 메이플", "", None, "오늘")]
    )

    async def work(sf):
        users = await notification.dm_subscriber_users(sf, "notice")
        deps = SimpleNamespace(session_factory=sf)
        return await scheduler._dm_embeds(sender, deps, users, embeds)

    return bot(url, work)


def test_a_blocked_person_is_out_of_every_alert_until_they_resume(user_db):
    _alerts_on(user_db, ME, FRIEND)
    before = _saved(user_db)
    assert _notice(user_db, Bot({ME: BLOCKED["받지 않음"]})) == 1
    assert _receivers(user_db) == [[FRIEND]] * 3
    assert bot(user_db, lambda sf: notification.dm_stopped(sf, ME)) is True
    assert bot(user_db, lambda sf: notification.dm_stopped(sf, FRIEND)) is False
    assert _saved(user_db) == before  # 켜 둔 알림과 시각은 그대로다

    still = Bot({ME: BLOCKED["받지 않음"]})
    assert bot(user_db, lambda sf: dm.resume(still, sf, ME)) is Delivery.BLOCKED
    assert _receivers(user_db) == [[FRIEND]] * 3
    assert bot(user_db, lambda sf: dm.resume(Bot(), sf, ME)) is Delivery.SENT
    assert _receivers(user_db) == [[ME, FRIEND]] * 3
    assert bot(user_db, lambda sf: notification.dm_stopped(sf, ME)) is False


@pytest.mark.parametrize("error", PASSING.values(), ids=PASSING)
def test_a_passing_error_leaves_everyone_on(user_db, error):
    _alerts_on(user_db, ME, FRIEND)
    assert _notice(user_db, Bot({ME: error, FRIEND: error})) == 0
    assert fetch(user_db, BLOCKS) == []
    assert _receivers(user_db) == [[ME, FRIEND]] * 3


def test_another_bot_on_the_same_db_stops_nobody(user_db):
    """구독자와 서버를 함께 쓰지 않는 봇이 돌아도, 제 봇이 돌아오면 모두에게 간다."""
    _alerts_on(user_db, ME, FRIEND)
    refused = dict.fromkeys((ME, FRIEND), BLOCKED["받지 않음"])
    assert _notice(user_db, Bot(refused, guilds=())) == 0
    assert fetch(user_db, BLOCKS) == []
    assert _notice(user_db, Bot()) == 2


def _marks(url: str) -> list[int]:
    """못 보냈다는 표시가 있는 유저."""
    rows = fetch(url, "SELECT category FROM notice_state WHERE category LIKE 'apart:%'")
    return sorted(int(name.removeprefix("apart:")) for (name,) in rows)


def test_someone_without_a_server_is_marked_and_still_tried(user_db):
    """못 보낸 것을 다음에 열 때 알린다. 알림이 가면 표시를 지운다 (#283)."""
    _alerts_on(user_db, ME, FRIEND)
    before = _saved(user_db)
    away = Bot({ME: PASSING["함께 있는 서버 없음"]})
    assert _notice(user_db, away) == 1
    assert _marks(user_db) == [ME]
    sql = "SELECT updated_at FROM notice_state WHERE category LIKE 'apart:%'"
    [(first,)] = fetch(user_db, sql)
    assert _receivers(user_db) == [[ME, FRIEND]] * 3
    assert fetch(user_db, BLOCKS) == [] and _saved(user_db) == before
    assert bot(user_db, lambda sf: notification.was_apart(sf, ME)) is True
    assert bot(user_db, lambda sf: notification.was_apart(sf, FRIEND)) is False

    assert (
        _notice(user_db, away) == 1
    )  # 다음 회차에도 못 갔다. 행은 하나고 시각만 바뀐다
    [(again,)] = fetch(user_db, sql)
    assert again > first
    assert _notice(user_db, Bot()) == 2
    assert _marks(user_db) == []


def test_turning_every_alert_off_hides_the_mark(user_db):
    _alerts_on(user_db, ME)
    bot(user_db, lambda sf: notification.mark_apart(sf, ME))

    async def turn_off(sf):
        for kind in ("notice", "sunday"):
            assert await notification.was_apart(sf, ME)
            await notification.unsubscribe_dm(sf, ME, kind)
        await reminders.clear_subscription(sf, discord_user_id=ME)
        assert not await notification.was_apart(sf, ME)
        await reminders.turn_on(sf, ME)
        assert await notification.was_apart(sf, ME)

    bot(user_db, turn_off)


def test_deleting_everything_forgets_the_mark(user_db):
    """키 없이 공지만 켰다가 끈 사람도 표시를 지울 수 있다. 뒤늦게 실패한 알림이 되살리지 않는다."""
    on = [{"discord_user_id": u, "kind": "notice"} for u in (ME, FRIEND)]
    insert(user_db, "user_notification", on)
    for user in (ME, FRIEND):
        bot(user_db, lambda sf, u=user: notification.mark_apart(sf, u))
    bot(user_db, lambda sf: notification.unsubscribe_dm(sf, ME, "notice"))
    assert bot(user_db, lambda sf: registration.has_saved_data(sf, ME)) is True
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    assert _marks(user_db) == [FRIEND]
    bot(user_db, lambda sf: notification.mark_apart(sf, ME))
    assert _marks(user_db) == [FRIEND]
    assert bot(user_db, lambda sf: registration.has_saved_data(sf, ME)) is False


def test_the_first_time_stays(user_db):
    _alerts_on(user_db, ME)
    sql = "SELECT blocked_at FROM user_dm_block"
    bot(user_db, lambda sf: notification.block_dm(sf, ME))
    first = fetch(user_db, sql)
    bot(user_db, lambda sf: notification.block_dm(sf, ME))
    assert fetch(user_db, sql) == first and len(first) == 1


def test_someone_who_turned_everything_off_has_nothing_to_hear(user_db):
    _alerts_on(user_db, ME)
    bot(user_db, lambda sf: notification.block_dm(sf, ME))

    async def turn_off(sf):
        for kind in ("notice", "sunday"):
            assert await notification.dm_stopped(sf, ME)
            await notification.unsubscribe_dm(sf, ME, kind)
        await reminders.clear_subscription(sf, discord_user_id=ME)
        assert not await notification.dm_stopped(sf, ME)
        await reminders.turn_on(sf, ME)  # 다시 켜면 막혀 있다고 말한다
        assert await notification.dm_stopped(sf, ME)

    bot(user_db, turn_off)


def test_deleting_the_key_forgets_the_stop(user_db):
    _alerts_on(user_db, ME, FRIEND)
    for user in (ME, FRIEND):
        bot(user_db, lambda sf, u=user: notification.block_dm(sf, u))
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    assert fetch(user_db, BLOCKS) == [(FRIEND,)]
    # 그 사이 보내고 있던 알림이 뒤늦게 실패해도 ID 가 다시 생기지 않는다
    bot(user_db, lambda sf: notification.block_dm(sf, ME))
    assert fetch(user_db, BLOCKS) == [(FRIEND,)]
    register_key(user_db, ME, "new")
    subscribe(user_db, ME)
    assert _receivers(user_db)[2] == [ME]


# ── 삭제와 겹친 알림 (#348) ─────────────────────────────────────────────────

WAITING = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
_FAIL = (notification.mark_apart, notification.block_dm)


async def _until_blocked(sf, *tasks: asyncio.Task) -> None:
    """모두 끝났거나 잠금을 기다릴 때까지."""
    async with asyncio.timeout(5), sf() as session:
        while (left := sum(not task.done() for task in tasks)) and left > (
            await session.scalar(sa.text(WAITING))
        ):
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("marked", [False, True], ids=["처음", "이미 적힘"])
def test_an_alert_that_fails_while_deleting_leaves_nothing(
    user_db, monkeypatch, marked
):
    """삭제가 모두 지우고 커밋하기 직전에 알림이 실패했다."""
    user = 1_234_567_890_123_456_789  # 디스코드 ID 의 크기
    _alerts_on(user_db, user, FRIEND)
    if marked:
        for fail in _FAIL:
            bot(user_db, lambda sf, f=fail: f(sf, user))
    forget, late = legacy.delete_user, []

    async def go(sf):
        async def last_step(session, user_id):
            await forget(session, user_id)
            late.extend(asyncio.create_task(fail(sf, user)) for fail in _FAIL)
            await _until_blocked(sf, *late)
            assert not any(task.done() for task in late)
            for fail in _FAIL:  # 다른 사람의 알림은 기다리지 않는다
                await asyncio.wait_for(fail(sf, FRIEND), 5)

        monkeypatch.setattr(legacy, "delete_user", last_step)
        await registration.delete_user(sf, CIPHER, user)
        await asyncio.gather(*late)
        assert len(late) == 2
        assert await registration.has_saved_data(sf, user) is False

    bot(user_db, go)
    assert _marks(user_db) == [FRIEND] and fetch(user_db, BLOCKS) == [(FRIEND,)]


@pytest.mark.parametrize("fail", _FAIL, ids=lambda f: f.__name__)
def test_deleting_waits_for_an_alert_being_written(user_db, fail):
    """알림이 먼저 적고 있으면 삭제가 기다렸다가 그것까지 지운다."""
    _alerts_on(user_db, ME)

    async def go(sf):
        written, finish = asyncio.Event(), asyncio.Event()

        class Slow(AsyncSession):
            async def commit(self):
                written.set()
                await finish.wait()
                await super().commit()

        slow = async_sessionmaker(sf.kw["bind"], class_=Slow)
        marking = asyncio.create_task(fail(slow, ME))
        await asyncio.wait_for(written.wait(), 5)
        deleting = asyncio.create_task(registration.delete_user(sf, CIPHER, ME))
        await _until_blocked(sf, deleting)
        assert not deleting.done()
        finish.set()
        await asyncio.gather(marking, deleting)
        assert await registration.has_saved_data(sf, ME) is False

    bot(user_db, go)
    assert _marks(user_db) == [] and fetch(user_db, BLOCKS) == []


def test_deleting_and_alerts_at_once_never_deadlock(user_db):
    """교착이면 Postgres 가 한쪽을 오류로 끊어 gather 가 실패한다."""

    async def go(sf):
        for _ in range(30):
            for user in (ME, FRIEND):
                await reminders.turn_on(sf, user)
                for kind in ("notice", "sunday"):
                    await notification.subscribe_dm(sf, user, kind)
            jobs = [
                work(sf, user)
                for user in (ME, FRIEND)
                for work in (
                    *_FAIL,
                    notification.clear_apart,
                    lambda sf, user: registration.delete_user(sf, CIPHER, user),
                    notification.unblock_dm,
                    *_FAIL,
                )
            ]
            random.shuffle(jobs)
            await asyncio.wait_for(asyncio.gather(*jobs), 10)
            for user in (ME, FRIEND):
                assert await registration.has_saved_data(sf, user) is False

    bot(user_db, go)


def test_the_reminder_stops_and_does_not_ask_nexon(alerts):  # noqa: F811
    alerts.bot = Bot({ME: BLOCKED["받지 않음"]})
    assert alerts.run() == [FRIEND]
    asked = alerts.nexon.calls[ME, "scheduler/character-state"]
    for _ in range(2):
        alerts.now += timedelta(days=1)
        assert alerts.run() == [FRIEND]
    assert alerts.nexon.calls[ME, "scheduler/character-state"] == asked == 1
    assert alerts.bot.tried.count(ME) == 1


def test_resuming_waits_for_the_next_reminder(alerts):  # noqa: F811
    alerts.bot = Bot({ME: BLOCKED["받지 않음"]})
    assert alerts.run() == [FRIEND]
    alerts.bot.errors.clear()
    bot(alerts.url, lambda sf: dm.resume(alerts.bot, sf, ME))
    assert alerts.run() == []  # 놓친 오늘 것을 뒤늦게 보내지 않는다
    alerts.now += timedelta(days=1)
    assert sorted(alerts.run()) == [ME, FRIEND]
    assert alerts.run() == []


def test_an_outage_of_discord_does_not_stop_the_reminder(alerts):  # noqa: F811
    alerts.bot = Bot(dict.fromkeys((ME, FRIEND), PASSING["503"]))
    assert alerts.run() == []
    alerts.bot.errors.clear()
    assert alerts.run() == []  # 갔는지 알 수 없어 오늘은 다시 보내지 않는다
    alerts.now += timedelta(days=1)
    assert sorted(alerts.run()) == [ME, FRIEND]
