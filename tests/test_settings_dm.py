"""봇 DM 의 설정 (#184) — 내 설정(#111)의 칸을 스케줄러 메시지에서 쓴다. 디스코드와 DB 는 가짜다.

칸마다의 자세한 동작은 `test_settings_me.py`, 서버와 같은 값인지는 `tests/db/test_settings.py` 가 본다.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.dm import Delivery
from maple_mate.notification import dm
from maple_mate.onboarding.welcome import TUTORIAL_URL
from maple_mate.registration.key_state import KeyInfo, KeyState
from maple_mate.registration.service import CharacterInfo
from maple_mate.scheduler import commands as scheduler_commands
from maple_mate.scheduler import fetch, home
from maple_mate.settings import me

from .test_settings_me import DEAD_KEY, FRIEND, ME, NO_KEY, Mine, Press, _menu
from .test_settings_me import mine as mine  # fixture

KEY_BUTTON = {"API 키 등록": "mm:start:key"}


@pytest.fixture(autouse=True)
def rest_of_the_scheduler(mine, monkeypatch):
    async def key_state(sf, user_id):
        assert user_id == ME
        return mine.key.state

    async def show_merge_notice(deps, interaction):
        pass

    monkeypatch.setattr(home, "key_state", key_state)
    monkeypatch.setattr(scheduler_commands, "show_merge_notice", show_merge_notice)


async def press(mine: Mine, *args, **kwargs) -> Press:
    """봇 전체에 넣는다. 다른 곳이 함께 답하면 `Press` 가 실패한다."""
    mine.click = Press(*args, **{"guild_id": None, "ephemeral": False, **kwargs})
    deps = mine.click.client.deps
    friend = SimpleNamespace(mutual_guilds=mine.guilds)
    mine.click.client.get_user = {ME: friend}.get
    await MapleMateBot(deps=deps, dev_guild_id=None).on_interaction(mine.click)
    return mine.click


def steps(clicked: Press) -> list[str]:
    return [how for how, _ in clicked.log]


# ── 설정 ────────────────────────────────────────────────────────────────────


async def test_the_settings_have_three_lines_and_no_server_things(mine):
    clicked = await press(mine, me.HOME_ID)
    assert clicked.text == (
        "설정\n**알림**　스케줄러 매일 21:00, 썬데이\n**캐릭터**　3개\n**API 키**　정상"
    )
    assert [(b.label, b.custom_id or b.url, b.row) for b in clicked.items] == [
        ("알림", "mm:me:alert", None),
        ("캐릭터", "mm:me:char", None),
        ("API 키", "mm:me:key", None),
        ("스케줄러로", "mm:sch:home", None),
        ("사용법", TUTORIAL_URL, 1),
    ]
    assert mine.calls == [] and mine.pictures == 0


async def test_a_manager_sees_the_same(mine):
    clicked = await press(mine, me.HOME_ID, manager=True)
    assert "서버 설정" not in clicked.buttons


async def test_hidden_characters_are_not_counted(mine):
    mine.characters[2] = CharacterInfo("o3", "달팽이", 265, False, None, True)
    assert "**캐릭터**　2개" in (await press(mine, me.HOME_ID)).text


async def test_the_settings_open_without_anything_saved(mine):
    mine.characters, mine.key, mine.kinds, mine.scheduler = [], NO_KEY, set(), None
    clicked = await press(mine, me.HOME_ID)
    assert re.findall("　(.*)", clicked.text) == ["꺼짐", "없음", "미등록"]


_TABS = [me.HOME_ID, me.ALERT_ID, me.CHARACTER_ID, me.API_KEY_ID, me.DELETE_ID]


@pytest.mark.parametrize("custom_id", _TABS)
async def test_the_pressed_message_is_changed(mine, custom_id):
    """새 메시지는 없고, 앞 화면의 글과 그림이 남지 않는다. DB 를 읽기 전에 먼저 답한다."""
    clicked = await press(mine, custom_id)
    assert steps(clicked)[0] == "defer" and set(steps(clicked)[1:]) == {"edit"}
    last = clicked.log[-1][1]
    assert last["content"] is None
    assert len(last["attachments"]) == (custom_id == me.CHARACTER_ID)


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:me:join",
        "mm:me:join:leave",
        "mm:me:join:enhance:off",
        "mm:me:join:pick",
        "mm:me:char:rep",
        "mm:me:char:level",
        "mm:me:char:power",
        "mm:server:home",
        "mm:server:news",
        "mm:me:alert:sch",
        "mm:me:alert:news:on",
        "mm:me:key:delete:no",
    ],
)
async def test_what_only_the_server_has_changes_nothing(mine, custom_id):
    clicked = await press(mine, custom_id, "o2", manager=True)
    assert mine.calls == [] and clicked.text.startswith("설정\n")


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.DELETE_YES_ID, me.SHOW_ID])
async def test_a_group_dm_opens_and_changes_nothing(mine, custom_id):
    clicked = await press(mine, custom_id, "o1", group_dm=True)
    assert clicked.log == [] and mine.calls == []


async def test_in_a_server_my_settings_open_instead(mine):
    clicked = await press(mine, me.HOME_ID, guild_id=1)
    assert clicked.text.startswith("내 설정\n")
    assert clicked.log[0][1]["ephemeral"] is True


async def test_a_failure_stays_in_the_message(mine, monkeypatch):
    async def broken(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(me, "key_info", broken)
    clicked = await press(mine, me.API_KEY_ID)
    assert steps(clicked) == ["defer", "edit"] and clicked.text == texts.BROKEN
    assert clicked.buttons == {"다시 시도": me.HOME_ID}


# ── 알림 ────────────────────────────────────────────────────────────────────


async def test_alerts_have_everything_but_the_way_to_the_dm(mine):
    clicked = await press(mine, me.ALERT_ID)
    assert clicked.text.startswith("DM으로 받을 알림\n누르면 켜지고 꺼져요")
    assert clicked.buttons == {
        "스케줄러 켜짐": "mm:me:alert:sch:off",
        "썬데이 켜짐": "mm:me:alert:sunday:off",
        "공지 꺼짐": "mm:me:alert:notice:on",
        "돌아가기": me.HOME_ID,
    }
    assert _menu(clicked, me.HOUR_ID)[1] == ["21"]
    assert len(_menu(clicked, me.BUCKET_ID)[1]) == 4
    assert _menu(clicked, me.SCHEDULER_SHOW_ID)[1] == ["o1", "o2", "o3"]


@pytest.mark.parametrize(
    ("custom_id", "values", "call"),
    [
        ("mm:me:alert:sch:on", (), ("turn_on",)),
        ("mm:me:alert:sch:off", (), ("clear_subscription",)),
        ("mm:me:alert:sunday:off", (), ("unsubscribe_dm", "sunday")),
        ("mm:me:alert:notice:on", (), ("subscribe_dm", "notice")),
        (me.HOUR_ID, ("8",), ("set_hour", 8)),
        (me.BUCKET_ID, ("boss", "daily"), ("set_excluded", {"주간", "길드"})),
    ],
)
async def test_an_alert_is_changed_and_the_tab_stays(mine, custom_id, values, call):
    clicked = await press(mine, custom_id, *values)
    assert mine.calls == [call]
    assert clicked.text.startswith("DM으로 받을 알림")
    assert "DM에서 스케줄러 열기" not in clicked.buttons


@pytest.mark.parametrize(
    ("custom_id", "values"),
    [(me.HOUR_ID, ("24",)), (me.BUCKET_ID, ()), (me.BUCKET_ID, ("quest",))],
)
async def test_a_wrong_pick_changes_nothing(mine, custom_id, values):
    await press(mine, custom_id, *values)
    assert mine.calls == []


async def test_without_a_key_only_the_scheduler_alert_waits(mine):
    mine.key = NO_KEY
    clicked = await press(mine, "mm:me:alert:sch:on")
    assert mine.calls == [] and clicked.text == texts.ME_ALERT_NEEDS_KEY
    assert clicked.buttons == {**KEY_BUTTON, "돌아가기": me.ALERT_ID}
    await press(mine, "mm:me:alert:notice:on")
    assert mine.calls == [("subscribe_dm", "notice")]


async def test_one_character_has_nothing_to_choose(mine):
    mine.characters = mine.characters[:1]
    clicked = await press(mine, me.ALERT_ID)
    assert texts.ME_ALERT_CHARACTERS not in clicked.text
    assert me.SCHEDULER_SHOW_ID not in clicked.buttons.values()
    assert [i.type.name for i in clicked.items if i.row in (1, 2, 3)] == ["select"] * 2


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.ALERT_ID])
async def test_stopped_alerts_are_told_with_the_way_back(mine, custom_id):
    """멈춘 동안 설정과 알림 칸에 늘 보인다 (#131)."""
    mine.dm_stopped = True
    clicked = await press(mine, custom_id)
    assert texts.ALERT_STOPPED in clicked.text
    assert clicked.buttons[texts.ALERT_RESUME] == dm.RESUME_ID
    mine.dm_stopped = False
    clicked = await press(mine, custom_id)
    assert texts.ALERT_STOPPED not in clicked.text
    assert texts.ALERT_RESUME not in clicked.buttons


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.ALERT_ID])
async def test_alerts_that_could_not_come_are_told_with_an_invite(mine, custom_id):
    """함께 있는 서버가 없어 못 보냈으면 까닭과 초대 링크. 켜 둔 스위치는 그대로다 (#283)."""
    usual = await press(mine, custom_id)
    mine.apart = True  # 서버를 함께 쓰면 표시가 있어도 말하지 않는다
    assert (await press(mine, custom_id)).text == usual.text
    mine.guilds = []
    clicked = await press(mine, custom_id)
    [title, rest] = usual.text.split("\n", 1)
    assert clicked.text == f"{title}\n{texts.ALERT_APART}\n\n{rest}"
    invite = clicked.button("서버에 초대하기")
    assert "client_id=1234" in invite.url
    others = [b.to_component_dict() for b in clicked.items if b is not invite]
    assert others == [b.to_component_dict() for b in usual.items]
    assert invite.row == usual.items[-1].row  # `사용법` 이나 `돌아가기` 의 옆
    mine.apart = False  # 서버가 없다는 것만으로는 말하지 않는다
    assert (await press(mine, custom_id)).text == usual.text


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.ALERT_ID])
async def test_a_stop_is_the_only_reason_told(mine, custom_id):
    """막아서 멈춘 뒤 서버도 떠난 사람. 다시 켜는 길 하나만 보여 준다."""
    mine.dm_stopped, mine.apart, mine.guilds = True, True, []
    clicked = await press(mine, custom_id)
    assert texts.ALERT_STOPPED in clicked.text
    assert texts.ALERT_APART not in clicked.text
    assert texts.ALERT_INVITE not in clicked.buttons


async def test_stopped_alerts_in_a_server_do_not_lead_to_the_dm(mine):
    """DM 을 보낼 수 없는 동안에는 `DM에서 스케줄러 열기` 가 없다. 다시 켜면 돌아온다 (#404)."""
    mine.dm_stopped = True
    clicked = await press(mine, me.ALERT_ID, guild_id=1)
    links = [b.label for b in clicked.items if b.row == 4]
    assert links == [texts.ALERT_RESUME, texts.BACK]
    mine.dm_stopped = False
    clicked = await press(mine, me.ALERT_ID, guild_id=1)
    links = [b.label for b in clicked.items if b.row == 4]
    assert links == [texts.SCHEDULER_OPEN_IN_DM, texts.BACK]


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.ALERT_ID])
async def test_my_settings_in_a_server_never_ask_to_invite(mine, custom_id):
    """그 서버를 함께 쓴다. 캐시가 비어 있어도 묻지 않는다."""
    mine.apart, mine.guilds = True, []
    clicked = await press(mine, custom_id, guild_id=1)
    assert texts.ALERT_APART not in clicked.text


async def test_only_the_scheduler_answers_turning_them_back_on(mine, monkeypatch):
    """서버의 내 설정과 같은 버튼이다. 봇 DM 에서는 홈으로 바뀐다."""
    resumed = []

    async def resume(bot, sf, user_id):
        resumed.append(user_id)
        return Delivery.SENT

    async def to_home(deps, user_id, *, bot):
        return home.Screen(discord.Embed(description="홈"))

    dm.RESUME_COOLDOWN._buckets.clear()
    monkeypatch.setattr(scheduler_commands, "resume", resume)
    monkeypatch.setattr(home, "home", to_home)
    clicked = await press(mine, dm.RESUME_ID)
    assert resumed == [ME] and clicked.text == "홈"
    assert steps(clicked).count("defer") <= 1


# ── 캐릭터 ──────────────────────────────────────────────────────────────────


async def test_characters_tell_that_the_server_is_affected_too(mine):
    mine.characters[2] = CharacterInfo("o3", "달팽이", 265, False, None, True)
    clicked = await press(mine, me.CHARACTER_ID)
    assert clicked.text == (
        "뺀 캐릭터는 스케줄러와 알림에서 빠지고, 서버의 비교와 소식에서도 빠져요. "
        "스케줄러에서만 빼려면 알림에서 골라요"
    )
    menu, back = clicked.items
    assert (menu.custom_id, back.custom_id) == (me.SHOW_ID, me.HOME_ID)
    assert [(o.value, o.default) for o in menu.options] == [
        ("o1", True),
        ("o2", True),
        ("o3", False),
    ]


async def test_the_menu_holds_the_top_twenty_five(mine):
    mine.characters = [
        CharacterInfo(f"o{i}", f"캐릭{i}", 290 - i, i == 0) for i in range(40)
    ]
    menu, _ = (await press(mine, me.CHARACTER_ID)).items
    assert [o.value for o in menu.options] == [f"o{i}" for i in range(25)]


@pytest.mark.parametrize(
    ("key", "text", "buttons"),
    [
        (NO_KEY, texts.ME_CHARACTER_NO_KEY, KEY_BUTTON),
        (
            DEAD_KEY,
            f"{texts.KEY_DEAD_TITLE}\n{texts.KEY_DEAD_GUIDE}",
            {"키 다시 등록": "mm:start:key", "키 발급 방법": None},
        ),
        (
            KeyInfo(KeyState.READY),
            texts.ME_CHARACTER_EMPTY,
            {"다시 불러오기": "mm:start:open"},
        ),
    ],
)
async def test_without_characters_i_am_told_what_to_do(mine, key, text, buttons):
    mine.characters, mine.key = [], key
    clicked = await press(mine, me.CHARACTER_ID)
    assert clicked.text == text
    assert clicked.buttons == {**buttons, "돌아가기": me.HOME_ID}


@pytest.mark.parametrize("guild_id", [None, 1], ids=["봇 DM", "서버"])
@pytest.mark.parametrize(
    ("custom_id", "values", "call"),
    [
        (me.SHOW_ID, ("o1",), ("show_characters", {"o1", "o2", "o3"}, ["o1"])),
        (
            me.SCHEDULER_SHOW_ID,
            ("o1",),
            ("show_in_scheduler", {"o1", "o2", "o3"}, ["o1"]),
        ),
        (me.DELETE_YES_ID, (), ("delete_user", "키")),
    ],
)
async def test_the_values_at_hand_are_forgotten(
    mine, monkeypatch, guild_id, custom_id, values, call
):
    """바로 스케줄러로 가도 뺀 캐릭터나 지운 계정의 값이 보이지 않는다. 친구가 받아 둔 값은 남는다."""
    monkeypatch.setattr(fetch, "_loaded", {ME: "받은 값", FRIEND: "받은 값"})
    monkeypatch.setattr(fetch, "_today", {ME: {}, FRIEND: {}})
    await press(mine, custom_id, *values, guild_id=guild_id)
    assert mine.calls == [call]
    assert set(fetch._loaded) == set(fetch._today) == {FRIEND}


async def test_changing_what_to_show_keeps_the_values_at_hand(mine, monkeypatch):
    monkeypatch.setattr(fetch, "_loaded", {ME: "받은 값"})
    await press(mine, me.BUCKET_ID, "boss")
    assert ME in fetch._loaded


# ── API 키 ──────────────────────────────────────────────────────────────────


async def test_the_key_is_deleted_only_after_confirming(mine):
    opened = await press(mine, me.API_KEY_ID)
    assert opened.buttons == {
        "키 바꾸기": "mm:start:key",
        "키 삭제": me.DELETE_ID,
        "돌아가기": me.HOME_ID,
    }
    asked = await press(mine, opened.buttons["키 삭제"])
    assert asked.text == (
        "키를 삭제할까요?\n캐릭터, 알림, 모든 서버의 참여가 함께 삭제돼요"
    )
    assert asked.button("삭제").style is discord.ButtonStyle.danger
    assert (await press(mine, asked.buttons["취소"])).text.startswith("API 키\n")
    assert mine.calls == []

    mine.key = NO_KEY
    done = await press(mine, asked.buttons["삭제"])
    assert mine.calls == [("delete_user", "키")]
    assert steps(done) == ["defer", "edit"]
    assert done.log[-1][1]["content"] == texts.ME_DELETED
    assert done.text == f"{texts.SCHEDULER_START_TITLE}\n{texts.SCHEDULER_START}"
    assert done.buttons == {**KEY_BUTTON, "키 발급 방법": None}


async def test_without_a_key_the_key_is_asked_right_away(mine):
    mine.key = NO_KEY
    clicked = await press(mine, me.API_KEY_ID)
    assert clicked.buttons["API 키 등록"] == "mm:start:key"
    assert "내 정보 삭제" in clicked.buttons


# ── 새 메시지로 여는 칸 ─────────────────────────────────────────────────────


@pytest.fixture
def no_wait():
    for cooldown in scheduler_commands._OPEN_COOLDOWNS.values():
        cooldown._buckets.clear()


@pytest.mark.parametrize(
    ("tab", "text"),
    [
        ("alert", "DM으로 받을 알림"),
        ("character", "뺀 캐릭터는 스케줄러와 알림에서"),
        ("key", "API 키\n"),
    ],
)
async def test_a_dm_button_opens_the_tab_in_a_new_message(mine, no_wait, tab, text):
    clicked = await press(mine, f"mm:sch:open:{tab}")
    assert steps(clicked) == ["send", "edit"]  # 새 메시지를 채운다
    assert clicked.text.startswith(text)
    assert clicked.items[-1].custom_id == me.HOME_ID
    files = clicked.log[-1][1]["attachments"]
    assert [f.fp.read() for f in files] == ([b"png"] if tab == "character" else [])


async def test_the_alert_tab_in_a_new_message_tells_too(mine, no_wait):
    mine.apart, mine.guilds = True, []
    clicked = await press(mine, "mm:sch:open:alert")
    assert texts.ALERT_APART in clicked.text
    assert texts.ALERT_INVITE in clicked.buttons


@pytest.mark.parametrize("where", [{"guild_id": 1}, {"group_dm": True}])
async def test_elsewhere_the_tab_goes_to_my_own_dm(mine, no_wait, where):
    clicked = await press(mine, "mm:sch:open:alert", **where)
    assert steps(clicked) == ["send", "dm", "edit"]
    assert clicked.log[0][1]["ephemeral"] is True
    [sent] = [message for how, message in clicked.log if how == "dm"]
    assert sent["embed"].title == "DM으로 받을 알림"
    ids = [item.custom_id for item in sent["view"].children]
    assert ids[-1] == me.HOME_ID and "mm:sch:open" not in ids


async def test_homework_is_not_said_anywhere(mine):
    for custom_id in _TABS:
        clicked = await press(mine, custom_id, at=_TABS.index(custom_id))
        said = [clicked.text, *(str(i.to_component_dict()) for i in clicked.items)]
        assert not any("숙제" in text for text in said)
