"""내 설정과 서버 설정을 실제 Postgres 에서 — 버튼을 누르면 무엇이 저장되고 지워지는지 (#111)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.registration import commands as registration
from maple_mate.registration.key_state import KeyInfo, KeyState, key_info
from maple_mate.scheduler import service as scheduler
from maple_mate.settings import me, server

from ..compare_helpers import forget_limits
from .helpers import bot, fetch, insert
from .test_accounts import (
    CIPHER,
    FRIEND,
    GUILD,
    LEGACY,
    ME,
    OTHER_GUILD,
    T0,
    USER_TABLES,
    add_characters,
    add_profile,
    join,
    owners,
    seed_everything,
)

pytestmark = pytest.mark.db


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    """그림은 받지 않는다. 간격과 받아 둔 그림은 테스트마다 비운다."""

    async def no_picture(*args):
        return registration._Look()

    monkeypatch.setattr(registration, "_fetch_look", no_picture)
    me._looks.clear()
    forget_limits()
    for cooldown in (me._PICTURE_COOLDOWN, *server._COOLDOWNS.values()):
        cooldown._buckets.clear()


def press(url, custom_id, *values, user=ME, guild=GUILD, menu=(), manager=False):
    """버튼이나 메뉴를 누르고 마지막 화면의 (글, 버튼과 메뉴)를 돌려준다.

    menu = 누른 메뉴에 있던 값. guild 가 None 이면 봇 DM 이다.
    """
    shown: list[dict] = []

    async def show(**kwargs):
        shown.append(kwargs)

    channel = SimpleNamespace(
        type=discord.ChannelType.text,
        mention="#채널",
        permissions_for=lambda _: discord.Permissions.all(),
    )

    def get_channel(channel_id):
        channel.id = channel_id
        return channel

    select = SimpleNamespace(
        custom_id=custom_id, options=[SimpleNamespace(value=v) for v in menu]
    )
    click = SimpleNamespace(
        data={"custom_id": custom_id, "values": list(values)},
        guild_id=guild,
        guild=guild and SimpleNamespace(id=guild, me=None, get_channel=get_channel),
        context=SimpleNamespace(private_channel=False),
        user=SimpleNamespace(id=user),
        permissions=discord.Permissions(manage_guild=manager),
        created_at=datetime.now(timezone.utc),
        message=SimpleNamespace(
            flags=SimpleNamespace(ephemeral=True),
            components=[SimpleNamespace(children=[select])],
        ),
        response=SimpleNamespace(
            is_done=lambda: bool(shown), edit_message=show, defer=show
        ),
        edit_original_response=show,
    )

    async def work(sf):
        deps = SimpleNamespace(
            session_factory=sf,
            cipher=CIPHER,
            nexon=None,
            config=SimpleNamespace(
                card_motion=True,
                game_achievements=True,
                share_links="0",
                share_notice=False,
                luck_backfill=False,
            ),
        )
        friend = SimpleNamespace(mutual_guilds=["서버"])
        click.client = SimpleNamespace(deps=deps, get_user={user: friend}.get)
        await me.handle_component(click)
        await server.handle_component(click)

    bot(url, work)
    last = shown[-1]
    return last["embed"].description, last["view"].children


def hidden(url: str, user: int = ME) -> set[str]:
    rows = fetch(
        url,
        f"SELECT ocid FROM user_character WHERE excluded AND discord_user_id = {user}",
    )
    return {ocid for (ocid,) in rows}


def representative(url: str) -> str | None:
    sql = f"SELECT representative_ocid FROM user_profile WHERE discord_user_id = {ME}"
    [(ocid,)] = fetch(url, sql)
    return ocid


# ── 지우기 ──────────────────────────────────────────────────────────────────


def test_deleting_the_key_leaves_nothing_of_mine_and_all_of_a_friends(user_db):
    for user in (ME, FRIEND):
        seed_everything(user_db, user)
    press(user_db, "mm:me:key:delete")
    press(user_db, "mm:me:key")  # 취소
    for table in (*USER_TABLES, *LEGACY):
        assert owners(user_db, table) == {ME, FRIEND}, table
    press(user_db, "mm:me:key:delete:yes")
    for table in (*USER_TABLES, *LEGACY):
        assert owners(user_db, table) == {FRIEND}, table
    for table in ("news_state", "news_best", "news_pending"):
        assert fetch(user_db, f"SELECT ocid FROM {table}") == [(f"a{FRIEND}",)], table


@pytest.mark.parametrize("left", ["character", "alert", "member", "profile"])
def test_someone_without_a_key_can_delete_what_is_saved(user_db, left):
    """닉네임만 등록했던 유저는 이관 뒤에도 키가 없다. 저장된 것이 하나라도 있으면 지울 수 있다."""
    seed_everything(user_db, FRIEND)
    _, before = press(user_db, "mm:me:key")
    assert "mm:me:key:delete" not in [b.custom_id for b in before]
    if left == "character":
        add_characters(user_db, ME, "o1", excluded=True)
    elif left == "alert":
        insert(
            user_db, "user_notification", [{"discord_user_id": ME, "kind": "sunday"}]
        )
    elif left == "member":
        join(user_db, (GUILD, ME))
    else:
        add_profile(user_db, ME, None)
    _, buttons = press(user_db, "mm:me:key")
    assert "mm:me:key:delete" in [b.custom_id for b in buttons]
    press(user_db, "mm:me:key:delete:yes")
    for table in USER_TABLES:
        assert owners(user_db, table) == {FRIEND}, table


def test_leaving_removes_my_consent_in_this_server_only(user_db):
    add_profile(user_db, ME)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    insert(user_db, "guild_welcome", [{"guild_id": GUILD, "discord_user_id": ME}])
    text, _ = press(user_db, "mm:me:join:leave")
    assert text == "아직 이 서버에 참여하지 않았어요"
    rows = fetch(user_db, "SELECT guild_id, discord_user_id FROM news_member")
    assert set(rows) == {(OTHER_GUILD, ME), (GUILD, FRIEND)}
    assert owners(user_db, "guild_welcome") == {ME}  # 다시 참여해도 또 환영하지 않는다


# ── 캐릭터 ──────────────────────────────────────────────────────────────────


def test_hiding_and_bringing_back_characters(user_db):
    add_profile(user_db, ME, representative_ocid="a")
    add_characters(user_db, ME, "a", "b", "c")
    add_characters(user_db, FRIEND, "a", "x")
    menu = ("a", "b", "c")
    press(user_db, "mm:me:char:show", "b", "c", menu=menu)
    assert hidden(user_db) == {"a"} and hidden(user_db, FRIEND) == set()
    assert representative(user_db) is None  # 대표를 빼면 자동으로 돌아간다
    _, items = press(user_db, "mm:me:char:show", "a", menu=menu)
    assert hidden(user_db) == {"b", "c"}
    assert [(o.value, o.default) for o in items[1].options] == [
        ("c", False),
        ("b", False),
        ("a", True),
    ]


@pytest.mark.parametrize(
    "values", [("a", "x"), ("x",), ("없음",), ()], ids=["섞임", "남의 것", "없음", "빔"]
)
def test_a_wrong_character_changes_nothing(user_db, values):
    add_profile(user_db, ME, representative_ocid="a")
    add_characters(user_db, ME, "a", "b")
    add_characters(user_db, FRIEND, "x")
    # 메뉴에 있던 값이라고 해도 내 캐릭터가 아니면 쓰지 않는다
    press(user_db, "mm:me:char:show", *values, menu=("a", "b", "x", "없음"))
    press(user_db, "mm:me:char:rep", *values)
    assert hidden(user_db) == hidden(user_db, FRIEND) == set()
    assert representative(user_db) == "a"


def test_someone_with_forty_characters_from_many_servers(user_db):
    """이관된 유저는 저장 상한(10개)을 넘을 수 있다. 메뉴 밖의 캐릭터는 그대로이고, 뺀 것은 모두 되돌아온다."""
    add_profile(user_db, ME)
    ocids = [f"o{i:02}" for i in range(40)]  # 뒤로 갈수록 레벨이 높다
    add_characters(user_db, ME, *ocids, pinned=True)
    text, items = press(user_db, "mm:me:home")
    assert "모두 40개" in text
    menu = [o.value for o in press(user_db, "mm:me:char")[1][1].options]
    assert menu == ocids[:14:-1]
    press(user_db, "mm:me:char:show", "o39", menu=menu)
    assert hidden(user_db) == set(menu) - {"o39"}
    _, items = press(user_db, "mm:me:char:show", *menu, menu=menu)
    assert hidden(user_db) == set()
    assert len(items[0].options) == len(items[1].options) == 25


def test_a_character_saved_after_the_menu_was_shown_stays(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b", "new")
    press(user_db, "mm:me:char:show", "a", menu=("a", "b"))
    assert hidden(user_db) == {"b"}


def test_choosing_the_representative(user_db):
    add_characters(user_db, ME, "a", "b")  # 프로필 행이 없던 유저
    text, _ = press(user_db, "mm:me:home")
    assert "**닉b" in text
    press(user_db, "mm:me:char:rep", "a")
    assert representative(user_db) == "a"
    assert "**닉a" in press(user_db, "mm:me:home")[0]
    press(user_db, "mm:me:char:rep", "auto")
    assert representative(user_db) is None


# ── 알림과 참여 ─────────────────────────────────────────────────────────────


def test_alerts_are_mine_and_keep_the_hour(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        insert(
            user_db,
            "user_scheduler_subscription",
            [{"discord_user_id": user, "hour": 7, "excluded_categories": "길드"}],
        )
    for value in ("sch:off", "sch:off", "sunday:on", "sunday:on", "notice:on"):
        press(user_db, f"mm:me:alert:{value}")
    saved = "SELECT discord_user_id, hour, excluded_categories, enabled FROM "
    rows = fetch(user_db, f"{saved} user_scheduler_subscription ORDER BY 1")
    assert rows == [(ME, 7, "길드", False), (FRIEND, 7, "길드", True)]
    kinds = "SELECT discord_user_id, kind FROM user_notification ORDER BY 2"
    assert fetch(user_db, kinds) == [(ME, "notice"), (ME, "sunday")]
    for value in ("sch:on", "sunday:off"):
        _, buttons = press(user_db, f"mm:me:alert:{value}")
    assert [b.label for b in buttons[:3]] == [
        "스케줄러 켜짐",
        "썬데이 꺼짐",
        "공지 켜짐",
    ]
    assert fetch(user_db, f"{saved} user_scheduler_subscription ORDER BY 1")[0] == (
        ME,
        7,
        "길드",
        True,
    )


_SCHEDULER = (
    "SELECT hour, excluded_categories, enabled FROM user_scheduler_subscription"
    " WHERE discord_user_id = "
)


def picked(items) -> tuple[list[str], list[str]]:
    """알림 칸의 시각과 보여 줄 내용 메뉴에 골라져 있는 값."""
    ids = (me.HOUR_ID, me.BUCKET_ID)
    menus = [item for item in items if item.custom_id in ids]
    hour, shown = ([o.value for o in menu.options if o.default] for menu in menus)
    return hour, shown


def test_the_hour_and_what_to_show_are_one_per_user(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        row = {"discord_user_id": user, "hour": 21, "enabled": True}
        insert(user_db, "user_scheduler_subscription", [row])
    press(user_db, "mm:me:alert:hour", "19")
    press(user_db, "mm:me:alert:show", "daily", "weekly", "boss")
    assert fetch(user_db, f"{_SCHEDULER}{ME}") == [(19, "길드", True)]
    assert fetch(user_db, f"{_SCHEDULER}{FRIEND}") == [(21, None, True)]
    _, items = press(user_db, "mm:me:alert", guild=OTHER_GUILD)
    assert picked(items) == (["19"], ["daily", "weekly", "boss"])

    # 화면(`get_subscription`)과 알림(`subscriptions_at_hour`)이 같은 값을 읽는다
    saved = bot(user_db, lambda sf: scheduler.get_subscription(sf, ME))
    assert bot(user_db, lambda sf: scheduler.subscriptions_at_hour(sf, 19)) == [saved]
    assert saved.excluded == {"길드"}

    press(user_db, "mm:me:alert:show", "daily", "weekly", "boss", "guild")
    assert fetch(user_db, f"{_SCHEDULER}{ME}") == [(19, None, True)]


def test_turning_it_off_keeps_the_hour_and_what_to_show(user_db):
    add_profile(user_db, ME)
    press(user_db, "mm:me:alert:sch:on")
    press(user_db, "mm:me:alert:hour", "19")
    press(user_db, "mm:me:alert:show", "boss")
    _, items = press(user_db, "mm:me:alert:sch:off")
    assert picked(items) == (["19"], ["boss"])
    press(user_db, "mm:me:alert:hour", "7")  # 꺼진 채로 바꿔도 켜지지 않는다
    assert fetch(user_db, f"{_SCHEDULER}{ME}") == [(7, "일일,주간,길드", False)]
    press(user_db, "mm:me:alert:sch:on")
    assert fetch(user_db, f"{_SCHEDULER}{ME}") == [(7, "일일,주간,길드", True)]


@pytest.mark.parametrize(
    ("custom_id", "value", "row"),
    [("show", "boss", (21, "일일,주간,길드", False)), ("hour", "7", (7, None, False))],
)
def test_picking_before_the_first_alert_does_not_turn_it_on(
    user_db, custom_id, value, row
):
    add_profile(user_db, ME)
    press(user_db, f"mm:me:alert:{custom_id}", value)
    assert fetch(user_db, f"{_SCHEDULER}{ME}") == [row]
    due = bot(user_db, lambda sf: scheduler.subscriptions_at_hour(sf, row[0]))
    assert due == []


def test_enhancement_news_is_set_per_server(user_db):
    add_profile(user_db, ME)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    press(user_db, "mm:me:join:enhance:off")
    press(user_db, "mm:me:join:destroy:off", guild=OTHER_GUILD)
    press(user_db, "mm:me:join:destroy:off", guild=3)  # 참여하지 않은 서버
    rows = fetch(
        user_db,
        "SELECT guild_id, discord_user_id, enhance_news, destroy_news FROM news_member",
    )
    assert set(rows) == {
        (GUILD, ME, False, True),
        (OTHER_GUILD, ME, True, False),
        (GUILD, FRIEND, True, True),
    }


_JOINED = (
    "SELECT guild_id, discord_user_id, luck_shown, enhance_news, destroy_news,"
    " achievement_news FROM news_member"
)
_KINDS = ("luck", "enhance", "destroy", "achievement")


def test_the_join_menu_changes_only_my_row_of_this_server(user_db):
    """친구의 것도, 다른 서버에서 고른 내 것도 그대로다(#404)."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    others = {row for row in fetch(user_db, _JOINED) if row[:2] != (GUILD, ME)}

    def pick(*values, **kwargs):
        return press(user_db, "mm:me:join:pick", *values, menu=_KINDS, **kwargs)

    text, items = pick("destroy", "achievement")
    mine = (GUILD, ME, False, False, True, True)
    assert set(fetch(user_db, _JOINED)) == others | {mine}
    assert [o.value for o in items[0].options if o.default] == [
        "destroy",
        "achievement",
    ]
    assert "**강화 운**　꺼짐" in text and "**파괴 소식**　켜짐" in text

    pick("luck", guild=3)  # 참여하지 않은 서버
    pick("luck", guild=None)  # 봇 DM
    pick("luck", "levels")  # 모르는 값
    assert set(fetch(user_db, _JOINED)) == others | {mine}

    pick()
    nothing = (GUILD, ME, False, False, False, False)
    assert set(fetch(user_db, _JOINED)) == others | {nothing}
    press(user_db, "mm:me:join:luck:on")  # 이미 열어 둔 화면의 옛 스위치
    assert set(fetch(user_db, _JOINED)) == others | {(GUILD, ME, True, *nothing[3:])}


# ── 봇 DM 의 설정 (#184) ────────────────────────────────────────────────────


def test_the_bot_dm_and_the_server_share_the_same_values(user_db):
    """봇 DM 에서 바꾸면 서버의 칸이, 서버에서 바꾸면 봇 DM 의 칸이 같은 값을 보여 준다. 친구의 것은 그대로다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}", f"b{user}")
        join(user_db, (GUILD, user))
    a, b = f"a{ME}", f"b{ME}"

    press(user_db, "mm:me:alert:sch:on", guild=None)
    press(user_db, "mm:me:alert:hour", "19", guild=None)
    press(user_db, "mm:me:alert:show", "boss", guild=None)
    press(user_db, "mm:me:alert:notice:on", guild=None)
    _, items = press(user_db, "mm:me:alert")
    labels = [item.label for item in items[:3]]
    assert labels == ["스케줄러 켜짐", "썬데이 꺼짐", "공지 켜짐"]
    assert picked(items) == (["19"], ["boss"])

    press(user_db, "mm:me:char:show", b, menu=(a, b), guild=None)
    assert hidden(user_db) == {a}
    assert hidden(user_db, FRIEND) == set()
    _, items = press(user_db, "mm:me:char")
    shown = {option.value: option.default for option in items[1].options}
    assert shown == {a: False, b: True}

    press(user_db, "mm:me:alert:notice:off")
    press(user_db, "mm:me:alert:hour", "7")
    press(user_db, "mm:me:char:show", a, b, menu=(a, b))
    text, _ = press(user_db, "mm:me:home", guild=None)
    assert re.findall("　(.*)", text) == ["스케줄러 매일 07:00", "2개", "정상"]
    assert owners(user_db, "user_scheduler_subscription") == {ME}
    assert owners(user_db, "user_notification") == set()


@pytest.mark.parametrize(
    ("custom_id", "values"),
    [
        ("mm:me:join:leave", ()),
        ("mm:me:join:enhance:off", ()),
        ("mm:me:join:pick", ()),
        ("mm:me:char:rep", ("a",)),
        ("mm:server:notice", ("100",)),
        ("mm:me:char:show", ("a", "x")),
    ],
)
def test_the_bot_dm_leaves_the_server_and_others_alone(user_db, custom_id, values):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a", "b")
    add_characters(user_db, FRIEND, "x")
    join(user_db, (GUILD, ME))
    menu = ("a", "b", "x", "enhance")
    press(user_db, custom_id, *values, menu=menu, guild=None, manager=True)
    assert representative(user_db) is None
    assert hidden(user_db) == hidden(user_db, FRIEND) == set()
    rows = "SELECT guild_id, enhance_news FROM news_member"
    assert fetch(user_db, rows) == [(GUILD, True)]
    assert settings(user_db) == {}


def test_deleting_the_key_in_the_bot_dm_leaves_a_friend_alone(user_db):
    for user in (ME, FRIEND):
        seed_everything(user_db, user)
    press(user_db, "mm:me:key:delete", guild=None)
    for table in (*USER_TABLES, *LEGACY):
        assert owners(user_db, table) == {ME, FRIEND}, table
    _, buttons = press(user_db, "mm:me:key:delete:yes", guild=None)
    assert buttons[0].custom_id == "mm:start:key"
    for table in (*USER_TABLES, *LEGACY):
        assert owners(user_db, table) == {FRIEND}, table


# ── 서버 설정 ───────────────────────────────────────────────────────────────


def settings(url: str) -> dict[tuple[int, int], str]:
    """(서버, 채널) → 켜진 종류의 첫 글자들."""
    rows = fetch(
        url,
        "SELECT guild_id, channel_id, news_alert, notice_alert, sunday_alert"
        " FROM channel_settings",
    )
    names = ("소식", "공지", "썬데이")
    return {
        (guild, channel): " ".join(n for n, on in zip(names, flags) if on)
        for guild, channel, *flags in rows
    }


@pytest.fixture
def channels(user_db):
    for guild, channel, news, notice, sunday in (
        (GUILD, 100, True, True, True),
        (GUILD, 200, False, True, False),
        (OTHER_GUILD, 100, True, True, True),
    ):
        row = {"guild_id": guild, "channel_id": channel, "news_alert": news}
        row |= {"notice_alert": notice, "sunday_alert": sunday}
        insert(user_db, "channel_settings", [row])
    return user_db


def test_a_manager_leaves_one_channel_for_one_kind(channels):
    press(channels, "mm:server:notice", "300", manager=True)
    assert settings(channels) == {
        (GUILD, 100): "소식 썬데이",
        (GUILD, 200): "",
        (GUILD, 300): "공지",
        (OTHER_GUILD, 100): "소식 공지 썬데이",
    }
    text, _ = press(channels, "mm:server:sunday", manager=True)
    assert "**썬데이**　고르지 않음" in text and "**공지**　<#300>" in text
    press(channels, "mm:server:news", manager=True)
    assert settings(channels)[GUILD, 100] == ""
    assert settings(channels)[OTHER_GUILD, 100] == "소식 공지 썬데이"


@pytest.mark.parametrize("kind", ["news", "notice", "sunday"])
def test_someone_who_is_not_a_manager_changes_no_channel(channels, kind):
    before = settings(channels)
    press(channels, f"mm:server:{kind}", "200")
    press(channels, f"mm:server:{kind}")
    assert settings(channels) == before


def test_the_key_state_never_carries_the_key(user_db):
    add_profile(user_db, ME, key_invalid_at=T0, key_registered_at=T0)
    info = bot(user_db, lambda sf: key_info(sf, ME))
    assert info == KeyInfo(KeyState.INVALID, registered_at=T0)
