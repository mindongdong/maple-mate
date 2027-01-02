"""스케줄러에서만 캐릭터를 빼는 값의 저장과 마이그레이션을 실제 Postgres 에서 (#190)."""

from __future__ import annotations

import pytest

from maple_mate.registration import service
from maple_mate.registration.realm import Realm
from maple_mate.scheduler import service as scheduler

from .helpers import alembic, bot, fetch
from .test_account_merge import seed
from .test_account_migration import ok, upgrade
from .test_accounts import add_characters, add_profile, join
from .test_luck_switch import COLUMNS
from .test_settings import FRIEND, GUILD, ME, OTHER_GUILD, hidden, press
from .test_settings import quiet as quiet  # fixture

pytestmark = pytest.mark.db

BEFORE, HERE = "c7e4a1d9b562", "d9b5f2c8e1a4"
MENU = "mm:me:alert:chars"
REST = (
    "SELECT discord_user_id, ocid, maple_nickname, level, world, pinned, excluded,"
    " missed_on, created_at FROM user_character ORDER BY 1, 2"
)


def out(url: str, user: int = ME) -> set[str]:
    """스케줄러에서만 뺀 캐릭터."""
    rows = fetch(
        url,
        "SELECT ocid FROM user_character"
        f" WHERE scheduler_hidden AND discord_user_id = {user}",
    )
    return {ocid for (ocid,) in rows}


def in_scheduler(url: str, user: int = ME) -> tuple[list[str], int]:
    """(넥슨에 물을 캐릭터, 숨긴 수). 홈과 정시 알림이 함께 쓴다."""
    _, characters, _, count = bot(
        url, lambda sf: scheduler.resolve_self_characters(sf, user)
    )
    return [ocid for ocid, _ in characters], count


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_revision_adds_one_column_and_takes_only_it_back(user_db):
    def move(*args: str) -> None:
        ok(alembic(user_db, *args))

    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}", f"b{user}", world="스카니아")
    add_characters(user_db, ME, "pin", pinned=True, excluded=True)
    press(user_db, MENU, f"a{ME}", menu=(f"a{ME}", f"b{ME}"))
    assert out(user_db) == {f"b{ME}"}
    move("downgrade", HERE)  # 그 뒤의 리비전은 보지 않는다
    after, rest = set(fetch(user_db, COLUMNS)), fetch(user_db, REST)
    profiles = fetch(user_db, "SELECT * FROM user_profile ORDER BY 1")
    move("downgrade", BEFORE)
    before = set(fetch(user_db, COLUMNS))
    assert after - before == {("user_character", "scheduler_hidden", "boolean", "NO")}
    assert before < after
    assert fetch(user_db, REST) == rest
    move("upgrade", HERE)
    assert set(fetch(user_db, COLUMNS)) == after
    # 내리면 뺀 것은 사라진다. 다시 올리면 모두 스케줄러에 나온다
    assert out(user_db) == out(user_db, FRIEND) == set()
    assert fetch(user_db, REST) == rest
    assert fetch(user_db, "SELECT * FROM user_profile ORDER BY 1") == profiles
    move("upgrade", "head")
    move("check")


def test_everyone_from_before_sees_the_same(legacy_db):
    """이관된 캐릭터는 모두 전처럼 스케줄러에 나온다."""
    seed(legacy_db)
    ok(upgrade(legacy_db))
    sql = "SELECT DISTINCT scheduler_hidden FROM user_character"
    assert fetch(legacy_db, sql) == [(False,)]


# ── 고르기 ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("guild", [GUILD, None], ids=["서버", "봇 DM"])
def test_only_what_i_left_out_is_hidden_from_the_scheduler(user_db, guild):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}", f"b{user}", f"c{user}")
    a, b, c = (f"{name}{ME}" for name in "abc")
    rest = fetch(user_db, REST)
    text, items = press(user_db, MENU, a, c, menu=(a, b, c), guild=guild)
    assert "3개 중 2개" in text
    [menu] = [i for i in items if i.custom_id == MENU]
    assert [(o.value, o.default) for o in menu.options] == [
        (c, True),
        (b, False),
        (a, True),
    ]
    assert out(user_db) == {b} and out(user_db, FRIEND) == set()
    assert in_scheduler(user_db) == ([c, a], 1)
    assert in_scheduler(user_db, FRIEND)[1] == 0
    press(user_db, MENU, a, b, c, menu=(a, b, c), guild=guild)
    assert out(user_db) == set() and in_scheduler(user_db) == ([c, b, a], 0)
    assert fetch(user_db, REST) == rest


@pytest.mark.parametrize(
    "values",
    [("a", "x"), ("x",), ("없음",), ("a", "gone"), ()],
    ids=["섞임", "남의 것", "없음", "비교에서도 뺀 것", "빔"],
)
def test_a_wrong_character_changes_nothing(user_db, values):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b")
    add_characters(user_db, ME, "gone", excluded=True)
    add_characters(user_db, FRIEND, "x")
    menu = ("a", "b", "gone", "x", "없음")
    press(user_db, MENU, *values, menu=menu)
    assert out(user_db) == out(user_db, FRIEND) == set()


def test_a_character_saved_after_the_menu_was_shown_stays(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b", "new")
    press(user_db, MENU, "a", menu=("a", "b"))
    assert out(user_db) == {"b"}


def test_it_stays_while_the_character_is_hidden_everywhere(user_db):
    """비교에서도 뺐다가 다시 넣으면 스케줄러에서는 여전히 빠져 있다. 키를 삭제하면 행과 함께 지워진다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b", "c")
    everyone = ("a", "b", "c")
    press(user_db, MENU, "a", "c", menu=everyone)
    press(user_db, "mm:me:char:show", "a", "c", menu=everyone)
    assert hidden(user_db) == {"b"} and in_scheduler(user_db) == (["c", "a"], 0)
    press(user_db, "mm:me:char:show", *everyone, menu=everyone)
    assert hidden(user_db) == set() and out(user_db) == {"b"}
    assert in_scheduler(user_db) == (["c", "a"], 1)
    press(user_db, "mm:me:key:delete:yes")
    assert fetch(user_db, REST) == []


def test_the_scheduler_is_not_empty_when_the_one_i_left_goes_away(user_db):
    """남긴 하나를 비교에서도 빼면 남은 것이 다시 나온다. 저장된 값은 바꾸지 않는다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b")
    press(user_db, MENU, "b", menu=("a", "b"))
    press(user_db, "mm:me:char:show", "a", menu=("a", "b"))
    assert in_scheduler(user_db) == (["a"], 0)
    assert out(user_db) == {"a"}


# ── 비교와 수집은 그대로 ────────────────────────────────────────────────────


def test_comparison_does_not_look_at_it(user_db):
    """대표 캐릭터를 스케줄러에서만 빼도 두 서버의 비교, 내 캐릭터끼리, 경험치 수집에 그대로 나온다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}", f"b{user}", world="스카니아")
    join(user_db, (GUILD, ME), (GUILD, FRIEND), (OTHER_GUILD, ME))

    async def look(sf) -> tuple:
        return (
            await service.get_targets(sf, GUILD, realm=Realm.MAIN),
            await service.get_targets(sf, OTHER_GUILD, realm=Realm.MAIN),
            await service.get_my_target(sf, ME),
            await service.get_my_character_targets(sf, ME),
            await service.get_all_character_targets(sf),
            await service.get_representatives(sf),
        )

    before = bot(user_db, look)
    a, b = f"a{ME}", f"b{ME}"
    assert before[2].ocid == b
    press(user_db, MENU, a, menu=(a, b))
    assert out(user_db) == {b}
    assert bot(user_db, look) == before
