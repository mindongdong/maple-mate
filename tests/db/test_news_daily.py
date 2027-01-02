"""일일 소식의 저장과 발송을 실제 Postgres 에서 (#126)."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.bot.status import Missing
from maple_mate.news import broadcast, service
from maple_mate.news.daily import Feat
from maple_mate.nexon.client import KST
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm

from ..news_helpers import CONFIG, news_in
from .helpers import alembic, bot, fetch, insert
from .test_accounts import CIPHER, add_characters, add_profile, join, register_key

pytestmark = pytest.mark.db

TEN = datetime(2027, 1, 8, 10, 0, tzinfo=KST)
DAY = timedelta(days=1)
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102
DAILY = "c5a8f1d3b927"
BEFORE = "b4d9e2c7a615"
TABLES = (
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
)
BESTS = "SELECT ocid, kind, value FROM news_best ORDER BY ocid, kind"
PENDING = (
    "SELECT guild_id, ocid, kind, detail->>'value' FROM news_pending"
    " ORDER BY guild_id, ocid, kind"
)
MARK = "SELECT last_identifier FROM notice_state WHERE category = 'news:daily'"


def feat(ocid="me", kind="level", value=287, realm=Realm.MAIN) -> Feat:
    return Feat(realm, ocid, kind, value)


def save(url, values=None, feats=None, *, now=TEN, keep=("me", "friend")) -> None:
    bot(
        url,
        lambda sf: service.save_daily(sf, now, values or {}, feats or {}, keep=keep),
    )


@pytest.fixture
def stored(user_db):
    """me 와 friend 가 저장된 캐릭터다. 저장되지 않은 캐릭터의 소식은 적지 않는다."""
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid)
    return user_db


def take(url, guild=GUILD) -> list[Feat]:
    return bot(url, lambda sf: service.take_pending(sf, guild))


# ── 리비전 ──────────────────────────────────────────────────────────────────


def test_revision_only_adds_three_tables(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "me")
    join(user_db, (GUILD, ME))
    kept = [
        f"SELECT * FROM {table}"
        for table in ("user_profile", "user_character", "news_member")
    ]

    def move(*args):
        run = alembic(user_db, *args)
        assert run.returncode == 0, run.stderr

    move("downgrade", DAILY)
    after = {name for (name,) in fetch(user_db, TABLES)}
    rows = [fetch(user_db, sql) for sql in kept]
    move("downgrade", BEFORE)
    before = {name for (name,) in fetch(user_db, TABLES)}
    assert after - before == {"news_best", "news_pending", "news_card_day"}
    assert before < after and [fetch(user_db, sql) for sql in kept] == rows
    move("upgrade", DAILY)
    assert {name for (name,) in fetch(user_db, TABLES)} == after
    assert [fetch(user_db, sql) for sql in kept] == rows
    move("upgrade", "head")
    move("check")


# ── 저장 ────────────────────────────────────────────────────────────────────


def test_best_only_goes_up_and_leaves_with_the_character(user_db, stored):
    eleven_eok = 1_100_000_000  # Integer 를 넘는다
    save(user_db, {"me": {"level": 287, "power": eleven_eok}, "friend": {"level": 270}})
    save(user_db, {"me": {"level": 288, "power": 5}}, now=TEN + DAY)
    assert fetch(user_db, BESTS) == [
        ("friend", "level", 270),
        ("me", "level", 288),
        ("me", "power", eleven_eok),
    ]
    assert bot(user_db, lambda sf: service.load_bests(sf, ["me"])) == {
        "me": {"level": 288, "power": eleven_eok}
    }
    save(user_db, keep=["me"])
    assert {ocid for ocid, *_ in fetch(user_db, BESTS)} == {"me"}
    save(user_db, keep=[])
    assert fetch(user_db, BESTS) == []


def test_nothing_is_saved_for_a_person_who_deleted_the_key_meanwhile(user_db, stored):
    """넥슨에 묻는 사이 키를 삭제했다. 친구의 것과 오늘 표시는 적는다."""
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    save(
        user_db,
        {"me": {"level": 287}, "friend": {"level": 270}},
        {GUILD: [feat("me"), feat("friend")]},
    )
    assert fetch(user_db, BESTS) == [("friend", "level", 270)]
    assert [ocid for _, ocid, *_ in fetch(user_db, PENDING)] == ["friend"]
    assert fetch(user_db, MARK) == [("2027-01-08",)]


def test_mark_is_the_last_judged_day(user_db):
    assert bot(user_db, service.last_daily) is None
    save(user_db)
    save(user_db, now=TEN + DAY)
    assert bot(user_db, service.last_daily) == (TEN + DAY).date()


def test_everything_is_saved_or_nothing(user_db, stored):
    save(user_db, {"me": {"level": 286}}, {GUILD: [feat(value=286)]})
    everything = [fetch(user_db, sql) for sql in (BESTS, PENDING, MARK)]
    too_long = feat(kind="x" * 17)
    with pytest.raises(Exception, match="too long"):
        save(
            user_db,
            {"me": {"level": 287}},
            {GUILD: [feat(value=287), too_long]},
            now=TEN + DAY,
            keep=["me"],
        )
    assert [fetch(user_db, sql) for sql in (BESTS, PENDING, MARK)] == everything


def test_pending_is_taken_once_and_per_server(user_db, stored):
    mine = [feat(), feat("friend", "union", 9000, Realm.CHALLENGERS)]
    save(user_db, {}, {GUILD: mine, OTHER_GUILD: [feat()]})
    assert sorted(take(user_db), key=lambda f: f.kind) == mine
    assert take(user_db) == []
    assert take(user_db, OTHER_GUILD) == [feat()]


def test_unsent_line_is_replaced_and_dropped_after_two_days(user_db, stored):
    save(user_db, {}, {GUILD: [feat(value=286), feat("friend", "union", 9000)]})
    save(user_db, {}, {GUILD: [feat(value=287)]}, now=TEN + DAY)
    assert fetch(user_db, PENDING) == [
        (GUILD, "friend", "union", "9000"),
        (GUILD, "me", "level", "287"),
    ]
    save(user_db, now=TEN + 2 * DAY)
    assert fetch(user_db, PENDING) == [(GUILD, "me", "level", "287")]


def test_unsent_power_overtakes_wait_together(user_db, stored):
    """상대가 다른 전투력 역전은 새 줄이 대신하지 않는다(#285). 버리는 때는 다른 줄과 같다."""

    def passed(*others) -> Feat:
        return Feat(Realm.MAIN, "me", "power_overtake", others=others)

    save(user_db, {}, {GUILD: [passed("friend"), feat("me", "power", 5)]})
    save(user_db, {}, {GUILD: [passed("a", "b")]}, now=TEN + DAY)
    kinds = [kind for _, _, kind, _ in fetch(user_db, PENDING)]
    assert kinds == ["power", "power_overtake", "power_overtake"]
    save(user_db, now=TEN + 2 * DAY)
    assert take(user_db) == [passed("a", "b")]


def test_the_friend_i_passed_leaves_my_line_with_the_key(user_db):
    register_key(user_db, FRIEND, "key")
    add_characters(user_db, FRIEND, "friend")
    add_profile(user_db, ME)
    add_characters(user_db, ME, "me", "you")

    def passed(ocid, *others) -> Feat:
        return Feat(Realm.MAIN, ocid, "power_overtake", others=others)

    lines = [passed("me", "friend", "other"), passed("you", "friend")]
    save(user_db, {}, {GUILD: lines})
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, FRIEND))
    assert take(user_db) == [passed("me", "other")]


def test_unreadable_lines_are_thrown_away(user_db, stored):
    save(user_db, {}, {GUILD: [feat(value="287"), feat(kind="dojang"), feat("friend")]})
    assert take(user_db) == [feat("friend")]
    assert fetch(user_db, PENDING) == []


def test_turning_the_last_channel_off_drops_the_lines(user_db, stored):
    insert(
        user_db,
        "channel_settings",
        [{"guild_id": GUILD, "channel_id": 5, "news_alert": True}],
    )
    save(user_db, {}, {GUILD: [feat()], OTHER_GUILD: [feat()]})
    assert bot(user_db, lambda sf: service.disable_channel(sf, GUILD, 5))
    assert [guild for guild, *_ in fetch(user_db, PENDING)] == [OTHER_GUILD]


# ── 잡 ──────────────────────────────────────────────────────────────────────


class Nexon:
    def __init__(self) -> None:
        self.level = {"me": 286, "friend": 259}
        self.union_level = 7900

    async def character_basic(self, ocid, date=None, *, fresh=False):
        return {"character_level": self.level[ocid], "character_exp_rate": "10"}

    async def union(self, ocid, date):
        return {"union_level": self.union_level}


class Discord:
    def __init__(self) -> None:
        self.sent: dict[int, list[str]] = {GUILD: [], OTHER_GUILD: []}
        self.broken: set[int] = set()

    def get_guild(self, guild_id):
        def get_member(user):
            return SimpleNamespace(display_name=f"별명{guild_id}-{user}")

        return SimpleNamespace(id=guild_id, chunked=True, get_member=get_member)

    def get_channel(self, channel_id):
        async def send(**message):
            if channel_id in self.broken:
                raise OSError("끊김")
            self.sent[channel_id] += [title for title, _ in news_in(message)]

        return SimpleNamespace(id=channel_id, send=send)


@pytest.mark.parametrize("hidden", [False, True], ids=["모두", "스케줄러에서만 뺌"])
def test_daily_news_reaches_every_server_once(user_db, monkeypatch, hidden):
    """스케줄러에서만 뺀 캐릭터의 소식도 그대로 올라온다 (#190)."""
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아", scheduler_hidden=hidden)
    join(user_db, (GUILD, ME), (GUILD, FRIEND), (OTHER_GUILD, ME))
    insert(
        user_db,
        "channel_settings",
        [
            {"guild_id": guild, "channel_id": guild, "news_alert": True}
            for guild in (GUILD, OTHER_GUILD)
        ],
    )
    nexon, discord, clock = Nexon(), Discord(), [TEN]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    power = {}

    async def powers(deps, player, kind):
        got = Missing.UNAVAILABLE
        if player.ocid in power:
            got = broadcast.compare_data.Power(power[player.ocid], None, None, True)
        return broadcast.compare_data.Got(got, TEN)

    monkeypatch.setattr(broadcast, "datetime", Clock)
    monkeypatch.setattr(broadcast.compare_data, "refresh", powers)

    def run(now) -> dict[int, list[str]]:
        clock[0] = now
        discord.sent = {GUILD: [], OTHER_GUILD: []}
        deps = {"nexon": nexon, "cipher": None, "config": CONFIG}
        bot(
            user_db,
            lambda sf: broadcast.run_news_job(
                discord,
                SimpleNamespace(session_factory=sf, **deps),
            ),
        )
        return discord.sent

    quiet = {GUILD: [], OTHER_GUILD: []}
    assert run(TEN) == quiet  # 첫 확인
    nexon.level, nexon.union_level = {"me": 287, "friend": 260}, 8100
    assert run(TEN + timedelta(minutes=15)) == quiet  # 오늘은 끝났다
    discord.broken = {OTHER_GUILD}
    tomorrow = TEN + DAY + timedelta(hours=3)  # 10시에는 꺼져 있었다
    assert run(tomorrow) == {
        GUILD: ["친구 2명이 새 기록을 세웠어요"],
        OTHER_GUILD: [],
    }
    discord.broken = set()
    assert run(tomorrow + timedelta(minutes=15)) == quiet  # 실패한 발송도 다시 안 한다
    nexon.level["me"] = 288
    assert run(TEN + 2 * DAY) == {
        GUILD: [f"별명{GUILD}-{ME} 님 Lv.288 달성!"],
        OTHER_GUILD: [f"별명{OTHER_GUILD}-{ME} 님 Lv.288 달성!"],
    }
    power |= {"me": 400_000_000, "friend": 450_000_000}
    assert run(TEN + 3 * DAY) == quiet  # 전투력은 첫 확인
    power["me"] = 460_000_000
    assert run(TEN + 4 * DAY) == {  # 친구가 없는 서버에는 나오지 않는다
        GUILD: [f"별명{GUILD}-{ME} 님이 별명{GUILD}-{FRIEND} 님의 전투력을 앞질렀어요"],
        OTHER_GUILD: [],
    }
    assert run(TEN + 5 * DAY) == quiet
