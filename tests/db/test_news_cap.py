"""하루 5장 상한과 넘친 소식을 실제 Postgres 에서 (#128) — 함께 부르기, 재시작, 겹친 실행."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.bot.status import Missing
from maple_mate.news import broadcast, service
from maple_mate.news.daily import Feat
from maple_mate.news.rules import CAP_FROM, CARDS_PER_DAY
from maple_mate.nexon.client import KST
from maple_mate.notification.scheduler import _run_once
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm

from ..news_helpers import CONFIG, news_in
from .helpers import bot, fetch, insert
from .test_accounts import CIPHER, add_characters, add_profile, join, register_key

pytestmark = pytest.mark.db

ELEVEN = datetime(2027, 1, 8, 11, 0, tzinfo=KST)
TODAY = ELEVEN.date()
QUARTER, DAY = timedelta(minutes=15), timedelta(days=1)
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102
PENDING = "SELECT ocid, kind, detail FROM news_pending ORDER BY id"
CARDS = "SELECT guild_id, realm, cards FROM news_card_day ORDER BY 1, 2"


def _star(ocid="me", value=22) -> Feat:
    return Feat(Realm.MAIN, ocid, "star", value)


# ── 저장 ────────────────────────────────────────────────────────────────────


def test_cards_never_go_over_the_limit(user_db):
    def take(day=TODAY, guild=GUILD, realm=Realm.MAIN, times=1) -> list[bool]:
        async def go(sf):
            calls = [service.take_card(sf, guild, realm, day, 5) for _ in range(times)]
            return await asyncio.gather(*calls)

        return bot(user_db, go)

    assert sum(take(times=10)) == 5  # 함께 불러도
    assert take() == [False]
    assert fetch(user_db, CARDS) == [(GUILD, "본서버", 5)]
    assert take(guild=OTHER_GUILD) == take(realm=Realm.CHALLENGERS) == [True]
    assert sum(take(TODAY + DAY, times=7)) == 5  # 날이 바뀌면 다시 1부터
    assert {cards for *_, cards in fetch(user_db, CARDS)} == {1, 5}


def test_lines_come_back_as_they_were(user_db):
    feats = [
        _star(),
        _star(),  # 같은 사람의 같은 일도 모두
        Feat(Realm.CHALLENGERS, "me", "legend"),
        Feat(Realm.MAIN, "friend", "overtake", others=("me", "other")),
        Feat(Realm.MAIN, "me", "game", id="어케했스우"),
        Feat(Realm.MAIN, "me", "game", id="꿈깨"),  # 업적은 한 사람에 여러 줄 (#310)
    ]
    bot(user_db, lambda sf: service.add_overflow(sf, GUILD, feats, ELEVEN))
    assert bot(user_db, lambda sf: service.take_pending(sf, OTHER_GUILD)) == []
    taken = bot(user_db, lambda sf: service.take_pending(sf, GUILD))
    assert sorted(taken, key=repr) == sorted(feats, key=repr)
    assert fetch(user_db, PENDING) == []


@pytest.mark.parametrize(
    "detail", ["{}", '{"value": 0, "others": "me"}', '{"value": 0, "id": 3}']
)
def test_unreadable_lines_are_thrown_away(user_db, detail):
    fetch(
        user_db,
        "INSERT INTO news_pending (guild_id, realm, ocid, kind, detail)"
        f" VALUES (1, '본서버', 'me', 'overtake', '{detail}') RETURNING 1",
    )
    assert bot(user_db, lambda sf: service.take_pending(sf, GUILD)) == []


def test_a_missed_day_does_not_lose_the_evening_before(user_db):
    """8일 밤에 넘쳤고 9일은 하루 종일 꺼져 있었다. 10일의 소식에 합친다."""
    night = ELEVEN.replace(hour=23)
    lines = [_star(), Feat(Realm.MAIN, "me", "game", id="꿈깨")]
    bot(user_db, lambda sf: service.add_overflow(sf, GUILD, lines, night))

    def judge(day) -> int:
        now = ELEVEN.replace(hour=10) + day * DAY
        bot(user_db, lambda sf: service.save_daily(sf, now, {}, {}, keep=[]))
        return len(fetch(user_db, PENDING))

    assert (judge(2), judge(3)) == (2, 0)


def test_owner_is_found_only_among_those_asked(user_db):
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, f"{ocid}-alt")
    add_characters(user_db, ME, "out", excluded=True)
    asked = ["me", "me-alt", "out", "friend", "없음"]
    assert bot(user_db, lambda sf: service.owners(sf, [ME], asked)) == {
        "me": ME,
        "me-alt": ME,
    }


def test_lines_leave_with_the_key_and_with_the_channel(user_db):
    register_key(user_db, ME, "key")
    add_characters(user_db, ME, "me")
    both = [_star(), _star("friend")]
    bot(user_db, lambda sf: service.add_overflow(sf, GUILD, both, ELEVEN))
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    assert [ocid for ocid, *_ in fetch(user_db, PENDING)] == ["friend"]
    bot(user_db, lambda sf: service.disable_channel(sf, GUILD))
    assert fetch(user_db, PENDING) == []


def test_the_other_side_of_a_line_leaves_with_the_key(user_db):
    """친구의 순위 줄에 상대로 적힌 캐릭터도 지운다. 상대가 남지 않는 줄은 줄째 지운다."""

    def race(*others, kind="overtake") -> Feat:
        return Feat(Realm.MAIN, "friend", kind, others=others)

    register_key(user_db, ME, "key")
    add_characters(user_db, ME, "me", "me-alt")
    add_characters(user_db, ME, "out", excluded=True)
    feats = [
        race("me", "other", "me-alt"),
        race("other", kind="widen"),
        race("me", kind="approach"),
        race("out", "me", kind="reclaim"),
        _star("friend"),  # 원래 상대가 없는 줄
    ]
    bot(user_db, lambda sf: service.add_overflow(sf, GUILD, feats, ELEVEN))
    bot(user_db, lambda sf: service.add_overflow(sf, OTHER_GUILD, feats[:1], ELEVEN))
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))

    left = bot(user_db, lambda sf: service.take_pending(sf, GUILD))
    assert sorted(left, key=repr) == sorted(
        [race("other"), race("other", kind="widen"), _star("friend")], key=repr
    )
    assert bot(user_db, lambda sf: service.take_pending(sf, OTHER_GUILD)) == [
        race("other")
    ]


KINDS = ("star", "legend", "destroy", "overtake", "level", "game")


@pytest.mark.parametrize(
    ("change", "gone"),
    [
        ({"enhance_news": False}, {"star", "legend"}),
        ({"destroy_news": False}, {"destroy"}),
        ({"achievement_news": False}, {"game"}),
        ({"luck_shown": False}, set()),
        ({"enhance_news": True, "achievement_news": True}, set()),
        (None, {*KINDS}),  # 참여 취소
    ],
)
def test_what_i_switch_off_takes_only_my_lines_here(user_db, change, gone):
    """대표가 아닌 캐릭터와 뺀 캐릭터의 줄도 함께 지운다 (#348)."""
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid)
        join(user_db, (GUILD, user), (OTHER_GUILD, user))
    add_characters(user_db, ME, "alt")
    add_characters(user_db, ME, "out", excluded=True)
    insert(  # 채널이 없으면 취소할 때 서버의 줄을 모두 버린다
        user_db,
        "channel_settings",
        [{"guild_id": GUILD, "channel_id": GUILD, "news_alert": True}],
    )
    ocids = ("me", "alt", "out", "friend")
    lines = {
        (guild, ocid, kind)
        for guild in (GUILD, OTHER_GUILD)
        for ocid in ocids
        for kind in KINDS
    }

    async def work(sf):
        for guild in (GUILD, OTHER_GUILD):
            feats = [Feat(Realm.MAIN, o, kind) for o in ocids for kind in KINDS]
            await service.add_overflow(sf, guild, feats, ELEVEN)
        if change is None:
            await service.leave(sf, GUILD, ME)
        else:
            await service.set_history_news(sf, GUILD, ME, **change)

    bot(user_db, work)
    left = set(fetch(user_db, "SELECT guild_id, ocid, kind FROM news_pending"))
    assert lines - left == {(GUILD, o, kind) for o in ocids[:3] for kind in gone}


# ── 잡 ──────────────────────────────────────────────────────────────────────


class Nexon:
    def __init__(self) -> None:
        self.stars: list[dict] = []

    async def character_basic(self, ocid, date=None, *, fresh=False):
        return {"character_level": 250, "character_exp_rate": "10"}

    async def starforce_history(self, key, day):
        user = key.removeprefix("key-")
        return [
            row
            for row in self.stars
            if row["user"] == user and row["date_create"].startswith(day)
        ]

    async def _nothing(self, *args):
        return []

    cube_history = potential_history = _nothing

    async def union(self, *args):
        return {}

    def success(self, user, who, at) -> None:
        self.stars.append(
            {
                "user": str(user),
                "before_starforce_count": 21,
                "after_starforce_count": 22,
                "item_upgrade_result": "성공",
                "target_item": f"장비 {at}",
                "character_name": who,
                "date_create": at.isoformat(),
            }
        )


class Discord:
    """발송은 잠깐 걸린다 — 겹친 실행이 끼어들 틈이 있다."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def get_guild(self, guild_id):
        def get_member(user):
            return SimpleNamespace(display_name=f"별명{user}")

        return SimpleNamespace(id=guild_id, chunked=True, get_member=get_member)

    def get_channel(self, channel_id):
        async def send(**message):
            await asyncio.sleep(0.05)
            self.sent += ["\n".join(news) for news in news_in(message)]

        return SimpleNamespace(id=channel_id, send=send)


@pytest.fixture
def town(user_db, monkeypatch):
    """열 명이 참여한 서버. `run(시각)` 이 봇 둘을 함께 새로 띄워 잡을 한 번씩 돌리고 온 글을 준다."""
    users = range(ME, ME + CAP_FROM)
    for user in users:
        add_profile(user_db, user)
        add_characters(user_db, user, f"o{user}", world="스카니아")
        join(user_db, (GUILD, user))
    # 레벨이 낮아 대표가 되지 않는 캐릭터
    add_characters(user_db, FRIEND, "alt", world="스카니아", level=200)
    insert(
        user_db,
        "channel_settings",
        [{"guild_id": GUILD, "channel_id": GUILD, "news_alert": True}],
    )
    nexon, clock = Nexon(), [ELEVEN]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    async def no_power(deps, player, kind):
        return broadcast.compare_data.Got(Missing.UNAVAILABLE, clock[0])

    async def no_card(draw, *args, **kwargs):
        return None

    monkeypatch.setattr(broadcast, "datetime", Clock)
    monkeypatch.setattr(broadcast.compare_data, "refresh", no_power)
    monkeypatch.setattr("maple_mate.news.messages._render", no_card)

    def run(now) -> list[str]:
        clock[0], discord = now, Discord()

        async def go(sf):
            deps = SimpleNamespace(
                config=CONFIG, session_factory=sf, nexon=nexon, cipher=CIPHER
            )
            job = "news", broadcast.run_news_job, discord, deps
            await asyncio.gather(_run_once(*job), _run_once(*job))

        bot(user_db, go)
        return discord.sent

    return SimpleNamespace(run=run, nexon=nexon, url=user_db)


def test_spilled_news_arrive_once_across_restarts_and_two_bots(town):
    now = ELEVEN
    assert town.run(now) == []
    for _ in range(CARDS_PER_DAY):
        now += QUARTER
        town.nexon.success(ME, f"닉o{ME}", now - QUARTER / 3)
        assert len(town.run(now)) == 1
    for who in (f"닉o{FRIEND}", "닉alt"):  # 대표와 부캐
        now += QUARTER
        town.nexon.success(FRIEND, who, now - QUARTER / 3)
        assert town.run(now) == []
    assert [ocid for ocid, *_ in fetch(town.url, PENDING)] == [f"o{FRIEND}", "alt"]
    assert fetch(town.url, CARDS) == [(GUILD, "본서버", CARDS_PER_DAY)]

    ten = ELEVEN.replace(hour=10) + DAY
    [daily] = town.run(ten)
    title, line = daily.split("\n")
    assert title == "친구 1명의 소식을 모았어요"
    assert line == f"별명{FRIEND} 님: 22성 성공 2번"
    assert town.run(ten + QUARTER) == town.run(ten + DAY) == []
    assert fetch(town.url, PENDING) == []


@pytest.mark.parametrize("how", ["껐다", "취소했다", "키를 지웠다", "캐릭터를 뺐다"])
def test_nothing_goes_out_after_a_change_of_mind(town, how):
    now = ELEVEN
    town.run(now)
    for _ in range(CARDS_PER_DAY + 1):
        now += QUARTER
        town.nexon.success(FRIEND, "닉alt", now - QUARTER / 3)
        town.run(now)
    assert len(fetch(town.url, PENDING)) == 1

    async def change(sf):
        match how:
            case "껐다":
                await service.set_history_news(sf, GUILD, FRIEND, enhance_news=False)
            case "취소했다":
                await service.leave(sf, GUILD, FRIEND)
            case "키를 지웠다":
                await registration.delete_user(sf, CIPHER, FRIEND)
            case "캐릭터를 뺐다":
                chars = ["alt"], [f"o{FRIEND}"]
                offered = [*chars[0], *chars[1]]
                assert await registration.show_characters(sf, FRIEND, offered, chars[1])

    bot(town.url, change)
    assert town.run(ELEVEN.replace(hour=10) + DAY) == []
    assert fetch(town.url, PENDING) == []


@pytest.mark.parametrize("how", ["껐다 켰다", "취소하고 다시 참여했다"])
def test_coming_back_before_ten_does_not_bring_back_what_was_caught(
    town, monkeypatch, how
):
    """전에 이룬 것은 올리지 않는다고 동의 화면에 적혀 있다 (#348)."""
    config = SimpleNamespace(
        card_motion=True, game_achievements=True, share_links="0", share_notice=False
    )
    monkeypatch.setitem(globals(), "CONFIG", config)
    feats = [Feat(Realm.MAIN, f"o{user}", "game", id="꿈깨") for user in (ME, FRIEND)]

    async def change(sf):
        for user in (ME, FRIEND):
            await service.set_history_news(sf, GUILD, user, achievement_news=True)
        await service.add_overflow(sf, GUILD, feats, ELEVEN)
        if how == "껐다 켰다":
            for on in (False, True):
                await service.set_history_news(sf, GUILD, FRIEND, achievement_news=on)
        else:
            await service.leave(sf, GUILD, FRIEND)
            await service.join(sf, GUILD, FRIEND, achievements=True)

    bot(town.url, change)
    [daily] = town.run(ELEVEN.replace(hour=10) + DAY)
    assert daily.startswith(f"별명{ME} 님") and f"별명{FRIEND}" not in daily
