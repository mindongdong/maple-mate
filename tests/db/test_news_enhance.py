"""강화 소식의 저장과 발송을 실제 Postgres 에서 (#125)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.news import broadcast, service
from maple_mate.news.service import Switches
from maple_mate.nexon.client import KST
from maple_mate.registration import service as registration

from ..news_helpers import CONFIG, news_in
from .helpers import alembic, bot, fetch, insert
from .test_accounts import (
    CIPHER,
    add_characters,
    add_legacy_keys,
    add_profile,
    join,
    migrate,
    register_key,
)

pytestmark = pytest.mark.db

NIGHT = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
QUARTER = timedelta(minutes=15)
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102
ENHANCE, BEFORE = "d2e7b4a9c613", "c5a8f1d3b927"
TABLES = (
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
)
MARKS = "SELECT discord_user_id, kind FROM news_enhance_mark ORDER BY 1, 2"
ALL = ("cube", "potential_reset", "starforce")


def save(url, *users, kinds=ALL, at=NIGHT) -> None:
    marks = {uid: dict.fromkeys(kinds, at) for uid in users}
    bot(url, lambda sf: service.save_marks(sf, marks))


def switch(url, guild, user, *, enhance, destroy) -> None:
    fetch(
        url,
        f"UPDATE news_member SET enhance_news = {enhance}, destroy_news = {destroy}"
        f" WHERE guild_id = {guild} AND discord_user_id = {user} RETURNING 1",
    )


def test_revision_only_adds_one_table(user_db):
    add_profile(user_db, ME)
    join(user_db, (GUILD, ME))
    kept = [f"SELECT * FROM {table}" for table in ("user_profile", "news_member")]

    def move(*args):
        run = alembic(user_db, *args)
        assert run.returncode == 0, run.stderr

    move("downgrade", ENHANCE)
    after = {name for (name,) in fetch(user_db, TABLES)}
    rows = [fetch(user_db, sql) for sql in kept]
    move("downgrade", BEFORE)
    before = {name for (name,) in fetch(user_db, TABLES)}
    assert after - before == {"news_enhance_mark"} and before < after
    assert [fetch(user_db, sql) for sql in kept] == rows
    move("upgrade", ENHANCE)
    assert {name for (name,) in fetch(user_db, TABLES)} == after
    assert [fetch(user_db, sql) for sql in kept] == rows
    move("upgrade", "head")
    move("check")


# ── 켜고 끈 것 ──────────────────────────────────────────────────────────────


def test_members_from_before_the_switch_are_off(legacy_db):
    """동의 화면을 보지 않은 사람의 강화는 올리지 않는다. 새로 참여한 사람은 켜져 있다."""
    add_legacy_keys(legacy_db, (GUILD, ME, "one"))
    join(legacy_db, (GUILD, ME))
    migrate(legacy_db, "upgrade", "head")
    register_key(legacy_db, FRIEND, "new")
    bot(legacy_db, lambda sf: service.join(sf, GUILD, FRIEND, achievements=True))
    found = bot(legacy_db, lambda sf: service.enhance_switches(sf, GUILD))
    assert found == {FRIEND: Switches(True, True)}


def test_switches_are_per_server_and_only_for_participants(user_db):
    add_profile(user_db, ME)
    add_profile(user_db, FRIEND, key_invalid_at=NIGHT)  # 죽은 키는 쓰지 않는다
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    switch(user_db, GUILD, ME, enhance=False, destroy=True)
    assert bot(user_db, lambda sf: service.enhance_switches(sf, GUILD)) == {
        ME: Switches(False, True)
    }
    switch(user_db, GUILD, ME, enhance=False, destroy=False)
    assert bot(user_db, lambda sf: service.enhance_switches(sf, GUILD)) == {}
    assert bot(user_db, lambda sf: service.enhance_switches(sf, OTHER_GUILD)) == {
        ME: Switches(True, True)
    }


# ── 어디까지 봤는지 ─────────────────────────────────────────────────────────


def test_marks_never_go_back(user_db):
    add_profile(user_db, ME)
    save(user_db, ME)
    save(user_db, ME, kinds=["cube"], at=NIGHT - QUARTER)
    save(user_db, ME, kinds=["starforce"], at=NIGHT + QUARTER)
    save(user_db)
    marks = bot(user_db, lambda sf: service.load_marks(sf, [ME, FRIEND]))
    assert marks == {
        ME: dict.fromkeys(ALL, NIGHT) | {"starforce": NIGHT + QUARTER},
    }


def test_marks_leave_when_nobody_looks(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
    save(user_db, ME, FRIEND)
    bot(user_db, lambda sf: service.prune_marks(sf, {ME, FRIEND}, {ME}))
    kept = [(ME, kind) for kind in ALL] + [(FRIEND, "starforce")]
    assert fetch(user_db, MARKS) == kept
    bot(user_db, lambda sf: service.prune_marks(sf, set(), set()))
    assert fetch(user_db, MARKS) == []


def test_marks_leave_with_the_key(user_db):
    for user in (ME, FRIEND):
        register_key(user_db, user, f"key-{user}")
        save(user_db, user, kinds=["cube"])
    register_key(user_db, ME, f"key-{ME}")  # 같은 키면 이어서 본다
    assert fetch(user_db, MARKS) == [(ME, "cube"), (FRIEND, "cube")]
    register_key(user_db, ME, "another-account")
    assert fetch(user_db, MARKS) == [(FRIEND, "cube")]
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, FRIEND))
    assert fetch(user_db, MARKS) == []


# ── 잡 ──────────────────────────────────────────────────────────────────────


class Nexon:
    def __init__(self) -> None:
        self.stars: list[dict] = []
        self.keys: list[str] = []

    async def character_basic(self, ocid, date=None, *, fresh=False):
        return {"character_level": 280, "character_exp_rate": "10"}

    async def starforce_history(self, key, day):
        self.keys.append(key)
        rows = self.stars if key == f"key-{ME}" else []
        return [row for row in rows if row["date_create"].startswith(day)]

    async def cube_history(self, key, day):
        return []

    async def potential_history(self, key, day):
        return []

    def star(self, before, after, result, at, item="앱솔랩스 케이프", who="닉me"):
        self.stars.append(
            {
                "before_starforce_count": before,
                "after_starforce_count": after,
                "item_upgrade_result": result,
                "target_item": item,
                "character_name": who,
                "date_create": at.isoformat(),
            }
        )


class Discord:
    def __init__(self) -> None:
        self.sent: list[tuple[int, str]] = []

    def get_guild(self, guild_id):
        def get_member(user):
            return SimpleNamespace(display_name=f"별명{guild_id}-{user}")

        return SimpleNamespace(id=guild_id, chunked=True, get_member=get_member)

    def get_channel(self, channel_id):
        async def send(**message):
            self.sent += [(channel_id, title) for title, _ in news_in(message)]

        return SimpleNamespace(id=channel_id, send=send)


def test_each_server_hears_only_what_was_turned_on(user_db, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아")
    add_characters(user_db, ME, "out", world="스카니아", excluded=True)
    join(user_db, (GUILD, ME), (GUILD, FRIEND), (OTHER_GUILD, ME))
    switch(user_db, GUILD, ME, enhance=True, destroy=False)
    switch(user_db, OTHER_GUILD, ME, enhance=False, destroy=True)
    switch(user_db, GUILD, FRIEND, enhance=False, destroy=False)
    insert(
        user_db,
        "channel_settings",
        [
            {"guild_id": guild, "channel_id": guild, "news_alert": True}
            for guild in (GUILD, OTHER_GUILD)
        ],
    )
    nexon, clock = Nexon(), [NIGHT]

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    monkeypatch.setattr(broadcast, "datetime", Clock)
    monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)

    def run(now) -> list[tuple[int, str]]:
        clock[0], discord = now, Discord()
        bot(
            user_db,
            lambda sf: broadcast.run_news_job(
                discord,
                SimpleNamespace(
                    config=CONFIG, session_factory=sf, nexon=nexon, cipher=CIPHER
                ),
            ),
        )
        return discord.sent

    nexon.star(21, 22, "성공", NIGHT - QUARTER, item="지난 장비")
    assert run(NIGHT) == []  # 처음 볼 때 지난 이력을 쏟아 내지 않는다
    at = NIGHT + timedelta(minutes=5)
    nexon.star(21, 22, "성공", at)
    nexon.star(21, 12, "파괴", at, item="파프니르 해머")
    nexon.star(24, 25, "성공", at, who="닉out")  # 뺀 캐릭터
    assert run(NIGHT + QUARTER) == [
        (GUILD, f"별명{GUILD}-{ME} 님이 22성에 성공했어요"),
        (OTHER_GUILD, f"별명{OTHER_GUILD}-{ME} 님의 21성이 파괴됐어요"),
    ]
    fetch(user_db, "DELETE FROM history_cache RETURNING 1")
    assert run(NIGHT + 2 * QUARTER) == []  # 봇이 다시 떠도 한 번뿐이다
    assert set(nexon.keys) == {f"key-{ME}"}  # 둘 다 끈 친구의 키는 쓰지 않았다
    assert f"key-{ME}" not in caplog.text and "gAAAA" not in caplog.text
    # 둘 다 끄면 표시도 사라진다
    for guild in (GUILD, OTHER_GUILD):
        switch(user_db, guild, ME, enhance=False, destroy=False)
    assert run(NIGHT + 3 * QUARTER) == [] and fetch(user_db, MARKS) == []


def test_no_mark_is_left_for_a_person_who_deleted_the_key_meanwhile(user_db):
    """이력을 받는 사이 키를 삭제했다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    save(user_db, ME, FRIEND, kinds=("starforce",))
    assert fetch(user_db, MARKS) == [(FRIEND, "starforce")]
    save(user_db, ME)
    assert fetch(user_db, MARKS) == [(FRIEND, "starforce")]
