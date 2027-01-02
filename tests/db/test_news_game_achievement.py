"""메이플 업적의 저장과 조회를 실제 Postgres 에서 (#309)."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.history.service import HistoryTarget
from maple_mate.news import broadcast, commands, service
from maple_mate.news.game_achievements import ACHIEVEMENTS, Saved
from maple_mate.nexon.client import KST
from maple_mate.registration import service as registration

from ..card_helpers import texts as drawn_texts
from ..compare_helpers import FakeNexon
from .helpers import alembic, bot, fetch, insert
from .test_account_merge import seed
from .test_account_migration import ok, upgrade
from .test_accounts import (
    CIPHER,
    add_characters,
    add_profile,
    join,
    register_key,
)
from .test_news_enhance import Discord

pytestmark = pytest.mark.db

NIGHT = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
QUARTER = timedelta(minutes=15)
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102
BEFORE, HERE = "a8d3b6e0f594", "b3f6d8a2c471"
COLUMNS = (
    "SELECT table_name, column_name, is_nullable FROM information_schema.columns"
    " WHERE table_schema = 'public'"
)
SAVED = "SELECT discord_user_id, accounts FROM news_game_achievement ORDER BY 1"
ON = "SELECT guild_id, discord_user_id, achievement_news FROM news_member ORDER BY 1, 2"
DONE = Saved(1, {"숙적": True, "꿈깨": False})


def _target(url: str, user: int) -> HistoryTarget:
    [(key,)] = fetch(
        url, f"SELECT api_key_encrypted FROM user_profile WHERE discord_user_id={user}"
    )
    return HistoryTarget(None, user, "닉", "o", key)


def save(url: str, user: int, saved: Saved = DONE, target=None) -> bool:
    target = target or _target(url, user)
    return bot(url, lambda sf: service.save_achievements(sf, target, saved, NIGHT))


def switch(url: str, guild: int, user: int, on: bool) -> None:
    bot(
        url,
        lambda sf: service.set_history_news(sf, guild, user, achievement_news=on),
    )


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_revision_adds_a_table_and_a_switch_and_takes_only_them_back(user_db):
    def move(*args: str) -> None:
        ok(alembic(user_db, *args))

    add_profile(user_db, ME)
    join(user_db, (GUILD, ME))
    move("downgrade", HERE)  # 그 뒤의 리비전은 보지 않는다
    after = set(fetch(user_db, COLUMNS))
    move("downgrade", BEFORE)
    before = set(fetch(user_db, COLUMNS))
    member = "SELECT guild_id, enhance_news, destroy_news, created_at FROM news_member"
    kept = fetch(user_db, member), fetch(user_db, "SELECT * FROM user_profile")
    table = "news_game_achievement"
    added = ("discord_user_id", "accounts", "states", "checked_at")
    assert after - before == {
        ("news_member", "achievement_news", "NO"),
        *((table, column, "NO") for column in added),
    }
    assert before < after
    move("upgrade", HERE)
    assert set(fetch(user_db, COLUMNS)) == after
    assert fetch(user_db, ON) == [(GUILD, ME, False)]
    assert fetch(user_db, SAVED) == []
    assert kept == (
        fetch(user_db, member),
        fetch(user_db, "SELECT * FROM user_profile"),
    )
    move("upgrade", "head")
    move("check")


def test_everyone_from_before_starts_off_and_new_ones_start_on(legacy_db):
    """이관된 참여자는 업적이 적힌 동의 화면을 보지 않았다."""
    seed(legacy_db)
    ok(upgrade(legacy_db))
    assert {on for *_, on in fetch(legacy_db, ON)} == {False}
    before = fetch(legacy_db, ON)

    async def work(sf):
        for user, achievements in ((901, True), (902, False)):
            await service.join(sf, 90, user, achievements=achievements)
        for guild, user, _ in before:  # 이미 참여 중인 사람이 다시 눌러도 그대로다
            await service.join(sf, guild, user, achievements=True)

    bot(legacy_db, work)
    assert set(fetch(legacy_db, ON)) == {*before, (90, 901, True), (90, 902, False)}


# ── 켜고 끈 것과 저장 ───────────────────────────────────────────────────────


def test_switches_are_per_server_and_only_for_participants(user_db):
    add_profile(user_db, ME)
    add_profile(user_db, FRIEND, key_invalid_at=NIGHT)  # 죽은 키는 쓰지 않는다
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    switch(user_db, GUILD, ME, True)
    switch(user_db, GUILD, FRIEND, True)

    def members(guild):
        return bot(user_db, lambda sf: service.achievement_members(sf, guild))

    # 소식을 끈 사람도 몇 번째인지 셀 때는 든다
    assert members(GUILD) == {ME: True} and members(OTHER_GUILD) == {ME: False}


def test_saved_states_come_back_and_leave_when_nobody_looks(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        assert save(user_db, user)
    later = Saved(2, {**DONE.states, "꿈깨": True})
    assert save(user_db, ME, later)
    load = lambda sf: service.load_achievements(sf, [ME, FRIEND, 103])  # noqa: E731
    assert bot(user_db, load) == {ME: later, FRIEND: DONE}
    bot(user_db, lambda sf: service.prune_achievements(sf, {ME}))
    assert fetch(user_db, SAVED) == [(ME, 2)]
    bot(user_db, lambda sf: service.prune_achievements(sf, set()))
    assert fetch(user_db, SAVED) == []


def test_states_leave_with_the_key(user_db):
    for user in (ME, FRIEND):
        register_key(user_db, user, f"key-{user}")
        save(user_db, user)
    register_key(user_db, ME, f"key-{ME}")  # 같은 키면 이어서 본다
    assert fetch(user_db, SAVED) == [(ME, 1), (FRIEND, 1)]
    register_key(user_db, ME, "another-account")
    assert fetch(user_db, SAVED) == [(FRIEND, 1)]
    bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, FRIEND))
    assert fetch(user_db, SAVED) == []


@pytest.mark.parametrize("how", ["바꿨다", "지웠다"])
def test_a_key_that_changed_while_asking_leaves_nothing_of_the_old_account(
    user_db, how
):
    register_key(user_db, ME, "old")
    asked = _target(user_db, ME)
    if how == "바꿨다":
        register_key(user_db, ME, "new")
    else:
        bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
    assert save(user_db, ME, target=asked) is False
    assert fetch(user_db, SAVED) == []


# ── 잡 ──────────────────────────────────────────────────────────────────────


class Nexon:
    def __init__(self) -> None:
        self.done = {f"key-{user}": ["숙적"] for user in (ME, FRIEND)}
        self.keys: list[str] = []

    async def character_basic(self, ocid, date=None, *, fresh=False):
        return {"character_level": 280, "character_exp_rate": "10"}

    async def user_achievement(self, key):
        self.keys.append(key)
        listed = [
            {"achievement_name": name, "achievement_description": "설명"}
            for name in [*self.done[key], "목록에 없는 업적"]
        ]
        return {"account_list": [{"account_id": "계정", "achievement_achieve": listed}]}


def test_a_check_from_the_key_to_the_table(user_db, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    for user, ocid in ((ME, "me"), (FRIEND, "friend")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아")
        for guild in (GUILD, OTHER_GUILD):
            join(user_db, (guild, user))
            for name in ("enhance_news", "destroy_news"):
                off = {name: False}
                bot(
                    user_db,
                    lambda sf: service.set_history_news(sf, guild, user, **off),
                )
    for guild in (GUILD, OTHER_GUILD):
        switch(user_db, guild, ME, True)
    channels = [
        {"guild_id": guild, "channel_id": guild, "news_alert": True}
        for guild in (GUILD, OTHER_GUILD)
    ]
    insert(user_db, "channel_settings", channels)
    nexon, clock, found = Nexon(), [NIGHT], []
    config = SimpleNamespace(
        card_motion=True, game_achievements=True, share_links="0", share_notice=False
    )

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0]

    real = broadcast.find_achieved

    async def find(*args):
        found.append(await real(*args))
        return found[-1]

    monkeypatch.setattr(broadcast, "datetime", Clock)
    monkeypatch.setattr(broadcast, "find_achieved", find)
    monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)

    def run() -> dict[int, dict[int, list[str]]]:
        clock[0] += QUARTER
        nexon.keys.clear()

        async def work(sf):
            deps = SimpleNamespace(
                session_factory=sf, nexon=nexon, cipher=CIPHER, config=config
            )
            await broadcast.run_news_job(Discord(), deps)

        bot(user_db, work)
        return {
            guild: {user: [a.name for a in new] for user, new in by_user.items()}
            for guild, by_user in found[-1].items()
            if by_user
        }

    assert run() == run() == {}
    assert nexon.keys == [
        f"key-{ME}"
    ]  # 두 서버에 있어도 한 번, 끈 친구의 키는 쓰지 않는다
    nexon.done[f"key-{ME}"].append("꿈 깨")
    assert run() == {GUILD: {ME: ["꿈 깨"]}, OTHER_GUILD: {ME: ["꿈 깨"]}}
    assert run() == {}
    [(accounts, states, at)] = fetch(
        user_db, "SELECT accounts, states, checked_at FROM news_game_achievement"
    )
    assert (accounts, at) == (1, clock[0])
    assert states.keys() == {item.id for item in ACHIEVEMENTS}  # 목록에 있는 것만
    assert {key for key, done in states.items() if done} == {"숙적", "꿈깨"}
    for hidden in (f"key-{ME}", "gAAAA", "꿈 깨", "꿈깨", "계정:"):
        assert hidden not in caplog.text
    # 한 서버라도 켜져 있으면 남고, 모두 끄면 지운다
    switch(user_db, GUILD, ME, False)
    assert run() == {} and fetch(user_db, SAVED) == [(ME, 1)]
    switch(user_db, OTHER_GUILD, ME, False)
    assert run() == {} and nexon.keys == [] and fetch(user_db, SAVED) == []
    # 닫으면 켠 사람의 것도 지우고 묻지 않는다
    switch(user_db, GUILD, ME, True)
    run()
    assert fetch(user_db, SAVED) == [(ME, 0)]
    config.game_achievements = False
    assert run() == {} and nexon.keys == [] and fetch(user_db, SAVED) == []


# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────

MAGNUS = next(item for item in ACHIEVEMENTS if item.how == "첫 격파")
WENT = {201: "서준", 202: "지우", 203: "하늘"}  # 이뤘고 이 서버에서 켠 친구
HIDDEN = {
    211: "끈친구",
    212: "떠난친구",
    213: "처음적는친구",
    214: "아직인친구",
    215: "다른서버친구",
    216: "죽은키친구",
    217: "안참여한친구",
}


def _aim(url: str, monkeypatch, user: int = ME) -> tuple[list[str], str]:
    """(카드에 그린 글, 카드 밑 글)."""
    drawn = drawn_texts(monkeypatch)
    names = {ME: "나", **WENT, **HIDDEN}
    del names[212]

    def get_member(uid):
        return SimpleNamespace(display_name=names[uid]) if uid in names else None

    guild = SimpleNamespace(id=GUILD, chunked=True, get_member=get_member)
    who = SimpleNamespace(id=user)
    press = SimpleNamespace(guild=guild, guild_id=GUILD, user=who)

    async def work(sf):
        async with FakeNexon().client() as nexon:
            deps = SimpleNamespace(
                session_factory=sf,
                nexon=nexon,
                cipher=CIPHER,
                config=SimpleNamespace(game_achievements=True),
            )
            return await commands._aim_screen(deps, press)

    screen = bot(url, work)
    return [word for word, *_ in drawn if word], screen["embed"].description


def _seed_friends(url: str, *users: int) -> None:
    for user in users:
        add_profile(url, user, key_invalid_at=NIGHT if user == 216 else None)
        add_characters(url, user, f"o{user}", world="스카니아")
        if user != 217:
            guild = OTHER_GUILD if user == 215 else GUILD
            join(url, (guild, user))
            switch(url, guild, user, user != 211)
        states = {item.id: False for item in ACHIEVEMENTS}
        states[MAGNUS.id] = user not in (ME, 214)
        save(url, user, Saved(0 if user == 213 else 1, states))


def test_only_friends_who_show_theirs_are_named(user_db, monkeypatch):
    _seed_friends(user_db, ME, *WENT, *HIDDEN)
    drawn, note = _aim(user_db, monkeypatch)
    assert drawn[:5] == [
        "같이 노릴 업적",
        *("하드 매그너스", "첫 격파", "먼저 가 본 친구"),
        "서준 · 지우 외 1명",
    ]
    assert drawn.count("아직 아무도 안 가 봤어요") == 2
    assert not any(name in word for name in HIDDEN.values() for word in (*drawn, note))


def test_hidden_friends_look_like_nobody_went(user_db, monkeypatch):
    _seed_friends(user_db, ME, *HIDDEN)
    drawn, note = _aim(user_db, monkeypatch)
    assert drawn.count("아직 아무도 안 가 봤어요") == 3
    assert "먼저 가 본 친구" not in drawn
    assert not any(name in word for name in HIDDEN.values() for word in (*drawn, note))


def test_someone_who_turned_it_off_sees_nobody(user_db, monkeypatch):
    _seed_friends(user_db, *WENT, 211)
    drawn, said = _aim(user_db, monkeypatch, 211)
    assert drawn == [] and said.startswith("업적 소식을 켜면 볼 수 있어요")
