"""강화 운 스위치의 저장과 이관을 실제 Postgres 에서 (#287)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maple_mate.compare import luck_wait, people
from maple_mate.compare.context import Context, Player
from maple_mate.history.luck import State
from maple_mate.news import service
from maple_mate.registration.realm import Realm

from .helpers import alembic, bot, fetch
from .test_account_merge import seed
from .test_account_migration import ok, upgrade
from .test_accounts import CIPHER, add_profile, join, register_key
from .test_settings import FRIEND, GUILD, ME, OTHER_GUILD, press

pytestmark = pytest.mark.db

BEFORE, HERE = "b3f6d8a2c471", "c7e4a1d9b562"
COLUMNS = (
    "SELECT table_name, column_name, data_type, is_nullable"
    " FROM information_schema.columns WHERE table_schema = 'public'"
)
SHOWN = "SELECT guild_id, discord_user_id, luck_shown FROM news_member ORDER BY 1, 2"
REST = (
    "SELECT guild_id, discord_user_id, created_at, enhance_news, destroy_news,"
    " achievement_news FROM news_member ORDER BY 1, 2"
)


def off(url: str, guild: int) -> set[int]:
    return bot(url, lambda sf: people.luck_off(sf, guild))


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_revision_adds_one_column_and_takes_only_it_back(user_db):
    def move(*args: str) -> None:
        ok(alembic(user_db, *args))

    add_profile(user_db, ME)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME))
    press(user_db, "mm:me:join:enhance:off")
    press(user_db, "mm:me:join:luck:off")
    move("downgrade", HERE)  # 그 뒤의 리비전은 보지 않는다
    after, rest = set(fetch(user_db, COLUMNS)), fetch(user_db, REST)
    profile = fetch(user_db, "SELECT * FROM user_profile")
    move("downgrade", BEFORE)
    before = set(fetch(user_db, COLUMNS))
    assert after - before == {("news_member", "luck_shown", "boolean", "NO")}
    assert before < after
    assert fetch(user_db, REST) == rest
    move("upgrade", HERE)
    assert set(fetch(user_db, COLUMNS)) == after
    # 내리면 껐던 것은 사라진다. 다시 올리면 모두 켜진 채다
    assert fetch(user_db, SHOWN) == [(GUILD, ME, True), (OTHER_GUILD, ME, True)]
    assert fetch(user_db, REST) == rest
    assert fetch(user_db, "SELECT * FROM user_profile") == profile
    move("upgrade", "head")
    move("check")


def test_everyone_from_before_stays_in_luck(legacy_db):
    """이관된 참여자의 소식 스위치는 꺼지지만 강화 운은 전처럼 나온다. 새로 참여해도 켜져 있다."""
    seed(legacy_db)
    ok(upgrade(legacy_db))
    before = fetch(legacy_db, SHOWN)
    assert before and {on for *_, on in before} == {True}
    news = "SELECT DISTINCT enhance_news, destroy_news, achievement_news FROM"
    assert fetch(legacy_db, f"{news} news_member") == [(False, False, False)]
    bot(legacy_db, lambda sf: service.join(sf, 90, 901, achievements=True))
    assert set(fetch(legacy_db, SHOWN)) - set(before) == {(90, 901, True)}


# ── 켜고 끄기 ───────────────────────────────────────────────────────────────


def test_the_switch_is_per_server_and_touches_nothing_else(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    rest = fetch(user_db, REST)
    _, buttons = press(user_db, "mm:me:join:luck:off")
    press(user_db, "mm:me:join:luck:off", guild=3)  # 참여하지 않은 서버
    press(user_db, "mm:me:join:luck:off", guild=None)  # 봇 DM
    [luck, *_] = buttons[0].options
    assert (luck.value, luck.default) == ("luck", False)
    assert (off(user_db, GUILD), off(user_db, OTHER_GUILD)) == ({ME}, set())
    assert fetch(user_db, REST) == rest
    news = bot(user_db, lambda sf: service.enhance_switches(sf, GUILD))
    assert news[ME] == service.Switches(True, True)  # 강화 소식은 그대로 나온다
    press(user_db, "mm:me:join:luck:on")
    assert off(user_db, GUILD) == set()


def test_it_leaves_with_the_consent_and_the_key(user_db):
    """참여를 취소하거나 키를 삭제하면 행과 함께 지워지고, 다시 참여하면 켜진 채 시작한다."""
    for custom_id in ("mm:me:join:leave", "mm:me:key:delete:yes"):
        add_profile(user_db, ME)
        join(user_db, (GUILD, ME))
        press(user_db, "mm:me:join:luck:off")
        press(user_db, custom_id)
        assert fetch(user_db, SHOWN) == []
        bot(user_db, lambda sf: service.join(sf, GUILD, ME, achievements=True))
        assert off(user_db, GUILD) == set()
        fetch(user_db, "DELETE FROM news_member RETURNING 1")
        fetch(user_db, "DELETE FROM user_profile RETURNING 1")


@pytest.mark.parametrize(
    "ends", ["mm:me:join:luck:off", "mm:me:join:leave", "mm:me:key:delete:yes"]
)
def test_the_waiting_screen_ends_with_it(user_db, ends):
    """강화 운을 처음 받는 동안 저절로 바뀌던 메시지(#416). 다른 서버에서 켜져 있어도 이 서버의 것은 끝난다."""
    register_key(user_db, ME, "mine")
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME))

    async def look(sf):
        deps = SimpleNamespace(
            session_factory=sf,
            cipher=CIPHER,
            config=SimpleNamespace(luck_backfill=False),
        )
        me = Player(GUILD, ME, "돌의정령", "a102", "본서버")
        ctx = Context(deps, None, {}, Realm.MAIN)
        view = luck_wait.View(State.FILLING, 0)
        return await luck_wait.Wait(ctx, me, (), view).look()

    assert bot(user_db, look) == (State.FILLING, 0, 0)
    press(user_db, ends)
    assert bot(user_db, look) is None
