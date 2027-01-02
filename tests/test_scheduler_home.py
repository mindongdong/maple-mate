"""스케줄러 홈 (#181) — 저장된 것과 넥슨을 가짜로 두고, 버튼을 눌러 나온 메시지를 본다."""

from __future__ import annotations

import io
import json
from datetime import date, datetime
from types import SimpleNamespace

import pytest
from PIL import Image

from maple_mate.bot import cooldowns, texts
from maple_mate.bot.canvas import ACCENT
from maple_mate.bot.core import MapleMateBot
from maple_mate.nexon.client import KST
from maple_mate.notification import service as notification
from maple_mate.plan.rules import What
from maple_mate.registration import key_state as registration
from maple_mate.registration.key_state import KeyState
from maple_mate.registration.service import CharacterInfo
from maple_mate.scheduler import commands, detail, fetch, home, week
from maple_mate.scheduler.category_filter import (
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
)
from maple_mate.scheduler.service import Subscription

from . import card_helpers
from .card_helpers import tinted
from .test_plan_card import saved as plan
from .test_scheduler_fetch import Nexon, error
from .test_scheduler_open import APP_ID, ME, Press

REFRESH, SETTINGS = ("새로고침", "mm:sch:refresh"), ("설정", "mm:me:home")
PLAN = ("일정 추가", "mm:plan:new")
LAST_WEEK = ("지난주", "mm:sch:last:bean")
ALERT = ("알림 켜기", "mm:sch:alert")
RETRY = ("다시 시도", "mm:sch:refresh")
INVITE = ("서버에 초대하기", None)  # 링크 버튼
MONDAY = datetime(2026, 12, 28, 21, tzinfo=KST)
WEDNESDAY = MONDAY.replace(day=30)


def _state(
    name: str, *, daily=0, weekly=0, boss=0, cycle="bossWeekly", guild=(), done=0
) -> dict:
    """넥슨의 응답. cycle = 보스의 주기, guild = 길드 콘텐츠마다 이번 주 점수."""

    def item(name, now=0, most=1):
        flags = {"registration_flag": "true", "type": "contents"}
        return {"content_name": name, "now_count": now, "max_count": most, **flags}

    return {
        "character_name": name,
        "world_name": "스카니아",
        "character_level": 285,
        "daily_contents": [item("몬스터파크")] * daily + [item("끝냄", 1)] * done,
        "weekly_contents": [item("에픽 던전")] * weekly
        + [item("[길드] 지하 수로", score, 0) for score in guild],
        "boss_contents": [
            {
                "content_name": "스우",
                "cycle": cycle,
                "complete_flag": "false",
                "registration_flag": "true",
            }
        ]
        * boss,
    }


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    return MapleMateBot(deps=object(), dev_guild_id=None)


@pytest.fixture
def mine(monkeypatch):
    """누른 사람의 저장된 것과 넥슨. 처음에는 월요일이고, 핑크빈은 오늘까지 3개와 그 밖에 5개, 별사탕은
    2개와 4개, 초록달팽이는 다 끝냄."""

    class Pictured(Nexon):
        async def fetch_image(self, url: str, **kwargs) -> bytes:
            await super().fetch_image(url)
            return card_helpers.PICTURE

    nexon = Pictured()
    state = SimpleNamespace(
        nexon=nexon,
        at=MONDAY,  # 값을 받는 시각
        has_key=True,
        invalid=False,  # 키가 무효로 표시됐는지
        dm_stopped=False,  # DM 이 막혀 알림이 멈췄는지
        apart=False,  # 함께 있는 서버가 없어 알림을 못 보냈다는 표시가 있는지
        guilds=["서버"],  # 지금 봇과 함께 있는 서버
        marks_read=0,
        motion=True,  # 한 번 움직이는 카드를 GIF 로 보내는지
        merge_notices=0,
        characters=[("snail", "초록달팽이"), ("star", "별사탕"), ("bean", "핑크빈")],
        hidden=set(),  # 스케줄러에서만 뺀 ocid
        subscription=Subscription(ME, 8),
        plans=[],  # 다가오는 내 일정
        words=[],
    )
    nexon.answers = {
        "bean": _state("핑크빈", daily=3, weekly=2, boss=3, done=9),
        "star": _state("별사탕", daily=2, weekly=1, boss=3, done=9),
        "snail": _state("초록달팽이", done=11),
    }

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state.at

    async def has_personal_key(session_factory, user_id):
        return state.has_key and not state.invalid and user_id == ME

    async def key_state(session_factory, user_id):
        return KeyState.INVALID if state.invalid else KeyState.NONE

    async def mark_invalid(session_factory, user_id, api_key_encrypted):
        state.invalid = True

    async def show_merge_notice(deps, interaction):
        assert interaction.steps[-1] == "edit"  # 화면을 다 보여 준 뒤
        state.merge_notices += 1

    async def target(session_factory, user_id):
        return SimpleNamespace(api_key_encrypted="암호문") if state.characters else None

    async def get_characters(session_factory, user_id):
        return [
            CharacterInfo(ocid, name, 200, False, scheduler_hidden=ocid in state.hidden)
            for ocid, name in state.characters
        ]

    async def get_subscription(session_factory, user_id):
        return state.subscription

    async def set_subscription(session_factory, *, discord_user_id, hour, excluded):
        state.subscription = Subscription(discord_user_id, hour, excluded)

    async def dm_stopped(session_factory, user_id):
        return state.dm_stopped and user_id == ME

    async def was_apart(session_factory, user_id):
        assert user_id == ME
        state.marks_read += 1
        return state.apart

    async def upcoming(session_factory, user_id, now):
        return state.plans

    monkeypatch.setattr(home.plan, "upcoming", upcoming)
    monkeypatch.setattr(notification, "was_apart", was_apart)
    monkeypatch.setattr(fetch, "datetime", Clock)
    monkeypatch.setattr(home, "datetime", Clock)
    monkeypatch.setattr(week, "datetime", Clock)
    monkeypatch.setattr(home, "dm_stopped", dm_stopped)
    monkeypatch.setattr(home, "has_personal_key", has_personal_key)
    monkeypatch.setattr(home, "key_state", key_state)
    monkeypatch.setattr(registration, "mark_invalid", mark_invalid)
    monkeypatch.setattr(commands, "show_merge_notice", show_merge_notice)
    monkeypatch.setattr(detail, "has_personal_key", has_personal_key)
    monkeypatch.setattr(week, "has_personal_key", has_personal_key)
    monkeypatch.setattr(home.service, "get_my_history_target", target)
    monkeypatch.setattr(home.service, "get_characters", get_characters)
    monkeypatch.setattr(home.service, "get_subscription", get_subscription)
    monkeypatch.setattr(home.service, "set_subscription", set_subscription)
    monkeypatch.setattr(fetch, "_loaded", {})
    monkeypatch.setattr(fetch, "_today", {})
    monkeypatch.setattr(fetch, "_past", {})
    monkeypatch.setattr(fetch, "_asked", {})
    commands._REFRESH_COOLDOWN._buckets.clear()
    state.words = card_helpers.texts(monkeypatch)
    return state


@pytest.fixture
def press(bot, mine):
    async def run(
        custom_id="mm:sch:home", *, value=None, values=None, **kwargs
    ) -> Press:
        clicked = Press(custom_id, **kwargs)
        if value is not None:
            values = [value]
        if values is not None:
            clicked.data["values"] = values
        clicked.client.deps = SimpleNamespace(
            session_factory=None,
            nexon=mine.nexon,
            cipher=SimpleNamespace(decrypt=lambda encrypted: "개인 키"),
            config=SimpleNamespace(card_motion=mine.motion),
        )
        friend = SimpleNamespace(mutual_guilds=mine.guilds)
        clicked.client.get_user = {ME: friend}.get
        mine.words.clear()
        await bot.on_interaction(clicked)
        return clicked

    return run


def _items(message: dict) -> tuple[list | None, list]:
    """(메뉴에 나온 글과 값, 버튼의 이름과 id)."""
    menu, buttons = None, []
    for item in message["view"].children:
        if hasattr(item, "options"):
            assert item.custom_id == "mm:sch:char"
            assert item.placeholder == "캐릭터 골라서 자세히 보기"
            menu = [(option.label, option.value) for option in item.options]
        else:
            buttons.append((item.label, item.custom_id))
    return menu, buttons


def _words(mine) -> list[str]:
    return [word for word, *_ in mine.words]


def _picture(message: dict) -> tuple[str, int]:
    """(첨부의 이름, 그림의 장 수). 한 장이면 움직이지 않는다."""
    [card] = message.get("attachments") or [message["file"]]
    return card.filename, Image.open(io.BytesIO(card.fp.read())).n_frames


def _changed(clicked: Press) -> dict:
    """누른 메시지를 한 번 바꿨고 새 메시지는 없다."""
    assert clicked.steps == ["defer", "edit"]
    return clicked.last("edit")


def _states(mine) -> int:
    return mine.nexon.count("state")


async def test_moving_around_is_held_only_when_it_never_stops(mine, press):
    for turn in range(40):
        assert (await press(at=turn / 4)).steps == ["defer", "edit"]
    held = await press(at=11)
    assert held.steps == ["send"] and held.last("send")["ephemeral"] is True
    assert "잠시 뒤에 다시 눌러 주세요" in held.last("send")["embed"].description
    assert _items(held.last("send")) == (None, [("다시 시도", "mm:sch:home")])
    assert (await press(at=21)).steps == ["defer", "edit"]


async def test_a_long_line_of_pictures_is_a_wait(mine, press, monkeypatch):
    async def crowded(*args, **kwargs):
        raise cooldowns.TooSoon(5.0)

    monkeypatch.setattr(home.drawing, "draw", crowded)
    held = _changed(await press())
    assert "잠시 뒤에 다시 눌러 주세요" in held["embed"].description


# ── 한 장 ───────────────────────────────────────────────────────────────────


async def test_home_is_one_card_with_every_character(mine, press):
    screen = _changed(await press())
    assert _picture(screen) == ("scheduler.webp", 1)
    words = _words(mine)
    assert {"5개 남음", "주간·월간 9개"} <= set(words)
    names = [word for word in words if word in {"핑크빈", "별사탕", "초록달팽이"}]
    assert names == ["핑크빈", "별사탕", "초록달팽이"]  # 저장된 순서와 다르다
    assert {"3개", "주간·월간 5개", "다 끝냄"} <= set(words)
    # 적을 것이 기준 시각뿐이면 임베드 없이 작은 글 한 줄이다
    assert screen["content"] == "-# 2026-12-28 21:00 기준 · NEXON Open API"
    assert screen["embed"] is None
    menu, buttons = _items(screen)
    assert menu == [
        ("핑크빈 · 3개 남음", "bean"),
        ("별사탕 · 2개 남음", "star"),
        ("초록달팽이 · 다 끝냈어요", "snail"),
    ]
    assert buttons == [REFRESH, SETTINGS, PLAN]


@pytest.mark.parametrize("count", [1, 3, 10, 25, 30])
async def test_any_number_of_characters_is_one_message(mine, press, count):
    mine.characters = [(f"o{i}", f"이름{i}") for i in range(count)]
    for ocid, name in mine.characters:
        mine.nexon.answers[ocid] = _state(name, daily=1)
    screen = _changed(await press())
    shown = min(count, 25)
    assert len(screen["attachments"]) == 1
    assert len(_items(screen)[0] or "하") == _states(mine) == shown
    assert f"{shown}개 남음" in _words(mine)


async def test_faces_cheer_when_everything_is_done(mine, press):
    await press()
    images = {url for kind, url in mine.nexon.calls if kind == "image"}
    assert {("snail" in url, "emotion=E09" in url) for url in images} == {
        (True, True),
        (False, False),
    }


async def test_all_done(mine, press):
    mine.characters = [("snail", "초록달팽이")]
    screen = _changed(await press())
    assert {w for w, *_, color in mine.words if tinted(color, ACCENT)} == {
        "다 끝냈어요"
    }
    assert _picture(screen) == ("scheduler.webp", 9)
    assert _items(screen) == (
        None,
        [REFRESH, SETTINGS, ("지난주", "mm:sch:last:snail"), PLAN],
    )  # 고를 것이 없다
    [face] = [url for kind, url in mine.nexon.calls if kind == "image"]
    assert "action=A00" in face and "emotion=E09" in face


async def test_no_motion_when_it_is_turned_off(mine, press):
    """`CARD_MOTION=0` 이면 마지막 장이다."""
    mine.characters, mine.motion = [("snail", "초록달팽이")], False
    assert _picture(_changed(await press())) == ("scheduler.webp", 1)


async def test_everyone_finished(mine, press):
    mine.nexon.answers = {ocid: _state(name, done=5) for ocid, name in mine.characters}
    screen = _changed(await press())
    names = {name for _, name in mine.characters}
    assert {"다 끝냈어요", "12월 28일 월요일 · 완료 15개", *names} <= set(_words(mine))
    assert _picture(screen) == ("scheduler.webp", 13)
    assert _items(screen) == (None, [REFRESH, SETTINGS, PLAN])


# ── 캐릭터가 하나일 때 ──────────────────────────────────────────────────────


@pytest.mark.parametrize("others", [0, 2])
async def test_one_character_opens_on_the_list(mine, press, others):
    """고를 것이 없으니 할 일 목록이 바로 나온다. 등록한 것이 없는 캐릭터는 세지 않는다."""
    mine.characters = [("bean", "핑크빈"), ("star", "별사탕"), ("snail", "초록달팽이")]
    mine.characters = mine.characters[: 1 + others]
    mine.nexon.answers |= {"star": _state("별사탕"), "snail": error("OPENAPI00004")}
    screen = _changed(await press())
    words = _words(mine)
    assert {"몬스터파크", "에픽 던전", "스우", "완료 9개"} <= set(words)
    assert words.count("3개 남음") == 1  # 같은 수를 두 번 적지 않는다
    assert _items(screen) == (None, [REFRESH, SETTINGS, LAST_WEEK, PLAN])

    again = _changed(await press("mm:sch:refresh", at=1))
    assert _words(mine) == words and _items(again) == _items(screen)
    # 캐릭터가 여럿일 때 받은 메시지의 버튼으로도 같은 화면이다
    for custom_id, value in (("mm:sch:char", "bean"), ("mm:sch:char:bean", None)):
        old = _changed(await press(custom_id, value=value, at=20))
        assert _words(mine) == words and _items(old) == _items(screen)


async def test_one_character_keeps_the_notes(mine, press):
    mine.characters, mine.subscription = [("bean", "핑크빈")], None
    screen = _changed(await press())
    assert screen["embed"].description == "알림이 꺼져 있어요"
    assert screen["content"] is None
    assert _items(screen) == (None, [ALERT, REFRESH, SETTINGS, LAST_WEEK, PLAN])


async def test_today_is_done_but_the_week_is_not(mine, press):
    """오늘 것이 없으면 `오늘은 끝` 이고 환호한다. 남은 것이 있으니 메뉴는 그대로 나온다."""
    mine.characters = [("bean", "핑크빈"), ("snail", "초록달팽이")]
    mine.nexon.answers["bean"] = _state("핑크빈", weekly=1, boss=2, done=3)
    screen = _changed(await press())
    words = _words(mine)
    assert words.count("오늘은 끝") == words.count("주간·월간 3개") == 2  # 머리와 줄
    assert not any("개 남음" in word for word in words)
    assert not any(color == ACCENT for *_, color in mine.words)
    menu = [("핑크빈 · 오늘은 끝", "bean"), ("초록달팽이 · 다 끝냈어요", "snail")]
    assert _items(screen)[0] == menu
    images = [url for kind, url in mine.nexon.calls if kind == "image"]
    assert len(images) == 2 and all("emotion=E09" in url for url in images)


async def test_a_wednesday_counts_the_weekly_bosses(mine, press):
    """자정이 지나 목요일이 되면 받아 둔 값을 쓰지 않고 새 날짜로 센다."""
    mine.at = WEDNESDAY.replace(hour=23, minute=59, second=59)
    await press()
    assert {"11개 남음", "주간·월간 3개", "6개"} <= set(_words(mine))
    mine.at = MONDAY.replace(day=31, hour=0)
    await press()
    assert _states(mine) == 6
    assert {"5개 남음", "주간·월간 9개"} <= set(_words(mine))


async def test_guild_counts_until_it_has_a_score(mine, press):
    mine.characters = [("bean", "핑크빈")]
    mine.nexon.answers["bean"] = _state("핑크빈", guild=(0, 0, 120))
    await press()
    assert {"오늘은 끝", "주간·월간 2개"} <= set(_words(mine))


# ── 뺀 캐릭터 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer", [_state("별사탕"), error("OPENAPI00003"), error("OPENAPI00004")]
)
async def test_nothing_registered_is_dropped_without_a_word(mine, press, answer):
    mine.nexon.answers["star"] = answer
    screen = _changed(await press())
    assert "3개 남음" in _words(mine) and "별사탕" not in _words(mine)
    assert screen["embed"] is None
    assert [value for _, value in _items(screen)[0]] == ["bean", "snail"]


@pytest.mark.parametrize("answer", [_state("빈"), error("OPENAPI00004")])
async def test_nothing_to_show(mine, press, answer):
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), answer)
    screen = _changed(await press())
    assert screen["embed"].description == texts.SCHEDULER_EMPTY
    assert screen["attachments"] == []
    assert _items(screen) == (None, [REFRESH, SETTINGS, PLAN])


async def test_a_key_without_characters(mine, press):
    """게임의 스케줄러에 등록하라는 안내가 아니라, 목록을 다시 받는 길을 준다."""
    mine.characters = []
    screen = _changed(await press())
    assert screen["embed"].description == texts.START_NO_CHARACTER
    assert _items(screen) == (
        None,
        [("다시 불러오기", "mm:start:open"), ("다른 키 입력", "mm:start:key")],
    )


# ── 끈 묶음과 알림 ──────────────────────────────────────────────────────────


async def test_hidden_buckets_are_not_counted(mine, press):
    mine.nexon.answers["bean"] = _state("핑크빈", daily=2, guild=(0,))
    mine.nexon.answers["star"] = _state("별사탕", guild=(0, 0))  # 길드만 등록했다
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}))
    screen = _changed(await press())
    words = _words(mine)
    assert "2개 남음" in words and "2개" in words  # 합계와 핑크빈
    assert "별사탕" not in words
    assert not any("주간·월간" in word for word in words)
    assert screen["embed"].description == "길드 숨김"


async def test_hidden_characters_are_counted_under_the_card(mine, press):
    """스케줄러에서만 뺀 캐릭터는 부르지 않고 수만 적는다. 끈 묶음의 옆이다 (#190)."""
    mine.characters += [("cat", "고양이"), ("dog", "강아지")]
    mine.hidden = {"cat", "dog"}
    screen = _changed(await press())
    assert screen["embed"].description == "캐릭터 2개 숨김"
    assert _states(mine) == 3 and not {"고양이", "강아지"} & set(_words(mine))
    assert [value for _, value in _items(screen)[0]] == ["bean", "star", "snail"]
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}), enabled=False)
    screen = _changed(await press())
    assert screen["embed"].description == (
        "알림이 꺼져 있어요 · 길드 숨김 · 캐릭터 2개 숨김"
    )


async def test_only_hidden_ones_left_is_done(mine, press):
    mine.characters = [("bean", "핑크빈")]
    mine.nexon.answers["bean"] = _state("핑크빈", boss=2, done=1)
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_BOSS}))
    screen = _changed(await press())
    assert "다 끝냈어요" in _words(mine) and "오늘은 끝" not in _words(mine)
    assert _items(screen)[0] is None


async def test_hidden_buckets_apply_while_the_alert_is_off(mine, press):
    hidden = frozenset({BUCKET_GUILD, BUCKET_WEEKLY})
    mine.subscription = Subscription(ME, 21, hidden, enabled=False)
    screen = _changed(await press())
    assert screen["embed"].description == "알림이 꺼져 있어요 · 주간·길드 숨김"
    assert {"5개 남음", "주간·월간 6개"} <= set(_words(mine))  # 보스만 남았다


@pytest.mark.parametrize(
    ("saved", "hour", "hidden"),
    [
        (None, 21, frozenset()),
        (
            Subscription(ME, 8, frozenset({BUCKET_BOSS}), enabled=False),
            8,
            {BUCKET_BOSS},
        ),
    ],
)
async def test_turning_the_alert_on(mine, press, saved, hour, hidden):
    mine.subscription = saved
    screen = _changed(await press())
    assert screen["embed"].description.startswith("알림이 꺼져 있어요")
    assert _items(screen)[1] == [ALERT, REFRESH, SETTINGS, PLAN]
    screen = _changed(await press("mm:sch:alert"))
    assert mine.subscription == Subscription(ME, hour, frozenset(hidden))
    assert screen["embed"] is None or "알림" not in screen["embed"].description
    assert _items(screen)[1] == [REFRESH, SETTINGS, PLAN]
    assert _states(mine) == 3  # 받아 둔 값으로 다시 그린다


async def test_alert_is_not_turned_on_without_a_key(mine, press):
    mine.has_key, mine.subscription = False, None
    screen = _changed(await press("mm:sch:alert"))
    assert mine.subscription is None
    buttons = [("API 키 등록", "mm:start:key"), ("키 발급 방법", None)]
    assert _items(screen) == (None, buttons)


# ── 버튼 ────────────────────────────────────────────────────────────────────


async def test_refresh_asks_nexon_again_once_in_ten_seconds(mine, press):
    await press()
    mine.nexon.answers["star"] = _state("별사탕", done=15)
    screen = _changed(await press("mm:sch:refresh", at=1))
    assert _states(mine) == 6
    assert _items(screen)[0][1] == ("초록달팽이 · 다 끝냈어요", "snail")

    again = await press("mm:sch:refresh", at=6)
    assert again.steps == ["send"]  # 누른 화면은 그대로다
    assert again.last("send")["ephemeral"] is True
    assert "잠시 뒤에 다시 눌러 주세요" in again.last("send")["embed"].description
    assert _items(again.last("send"))[1] == [RETRY]
    assert _states(mine) == 6

    _changed(await press("mm:sch:refresh", at=12))
    assert _states(mine) == 9


async def test_moving_between_screens_never_waits(mine, press):
    await press()
    for custom_id, value in [
        ("mm:sch:char", "bean"),
        ("mm:sch:home", None),
        ("mm:sch:alert", None),
        ("mm:sch:home", None),
    ]:
        _changed(await press(custom_id, value=value, at=1))
    assert _states(mine) == 3


async def test_opening_again_uses_the_values_at_hand(mine, press):
    await press()
    opened = await press("mm:sch:open", at=6)
    assert opened.steps == ["send", "edit"] and _states(mine) == 3
    assert mine.merge_notices == 1  # 키 통합 안내는 새로 열 때만 (#109)


@pytest.mark.parametrize(
    "custom_id",
    ["mm:sch:refresh", "mm:sch:char", "mm:sch:alert", "mm:sch:home"],
)
async def test_buttons_work_only_in_the_bot_dm(mine, press, custom_id):
    clicked = await press(custom_id, value="bean", guild_id=1)
    assert clicked.log == [] and mine.nexon.calls == []


# ── 넥슨 오류와 키 ──────────────────────────────────────────────────────────


async def test_some_failures_leave_the_rest(mine, press):
    mine.nexon.answers["star"] = error("OPENAPI00011")
    screen = _changed(await press())
    assert "3개 남음" in _words(mine) and "별사탕" not in _words(mine)
    assert [value for _, value in _items(screen)[0]] == ["bean", "snail"]


@pytest.mark.parametrize("empty_one", [False, True])
async def test_when_nexon_is_down(mine, press, empty_one):
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), error("OPENAPI00011"))
    if empty_one:  # 받은 캐릭터가 있어도 보여 줄 것이 없다
        mine.nexon.answers["snail"] = _state("초록달팽이")
    screen = _changed(await press())
    assert screen["embed"].description == "지금은 넥슨에서 기록을 불러올 수 없어요"
    assert screen["attachments"] == []
    assert _items(screen) == (None, [RETRY, SETTINGS, PLAN])


async def test_without_a_key_nexon_is_not_asked(mine, press):
    mine.has_key = False
    screen = _changed(await press("mm:sch:refresh"))
    assert screen["embed"].title == "스케줄러를 시작해요"
    assert mine.nexon.calls == []


async def test_missing_pictures_do_not_stop_the_home(mine, press):
    mine.nexon.no_picture = {"bean", "star", "snail"}
    assert len(_changed(await press())["attachments"]) == 1


async def test_homework_is_not_said_anywhere(mine, press):
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_DAILY}), enabled=False)
    screen = _changed(await press())
    said = [*_words(mine), json.dumps(screen["embed"].to_dict(), ensure_ascii=False)]
    said += [str(item.to_component_dict()) for item in screen["view"].children]
    assert not any("숙제" in text for text in said)


async def test_a_day_that_changes_while_asking(mine, press):
    """23:59:59 에 물은 값이 0시에 오면 물은 날의 것이다. 새 날의 화면에 다시 쓰지 않는다."""
    mine.at = WEDNESDAY.replace(hour=23, minute=59, second=59)
    answer = mine.nexon.scheduler_character_state

    async def slow(api_key, ocid):
        mine.at = MONDAY.replace(day=31, hour=0)
        return await answer(api_key, ocid)

    mine.nexon.scheduler_character_state = slow
    screen = _changed(await press())
    assert {"11개 남음", "주간·월간 3개"} <= set(_words(mine))  # 수요일의 수
    assert screen["content"].startswith("-# 2026-12-30 23:59 기준")
    screen = _changed(await press("mm:sch:char", value="bean"))
    assert _states(mine) == 6  # 10초가 안 지났어도 새 날의 값을 받는다
    assert "3개 남음" in _words(mine)
    assert screen["content"].startswith("-# 2026-12-31 00:00 기준")


# ── 오지 않는 알림 (#283) ───────────────────────────────────────────────────


@pytest.fixture
def apart(mine):
    """정기 알림을 보내지 못했고 지금도 함께 있는 서버가 없다."""
    mine.apart, mine.guilds = True, []
    return mine


async def test_an_alert_that_could_not_come_is_told_with_an_invite(apart, press):
    screen = _changed(await press())
    assert screen["embed"].description == texts.ALERT_APART
    assert _items(screen)[1] == [INVITE, REFRESH, SETTINGS, PLAN]
    [url] = [
        url for item in screen["view"].children if (url := getattr(item, "url", None))
    ]
    assert f"client_id={APP_ID}&scope=bot+applications.commands" in url
    for custom_id in ("mm:sch:refresh", "mm:sch:alert"):  # 다시 그려도 그대로 한 번
        again = _changed(await press(custom_id))
        assert again["embed"].description == texts.ALERT_APART
        assert _items(again)[1] == [INVITE, REFRESH, SETTINGS, PLAN]
    apart.guilds = ["서버"]  # 메이트가 있는 서버에 들어왔다
    screen = _changed(await press())
    assert screen["embed"] is None and _items(screen)[1] == [REFRESH, SETTINGS, PLAN]


async def test_the_home_opened_by_the_command_tells_too(apart, press):
    clicked = await press("mm:sch:open")
    assert _items(clicked.last("edit"))[1][0] == INVITE


async def test_one_character_tells_it_as_well(apart, press):
    apart.characters = [("bean", "핑크빈")]
    for custom_id, value in (("mm:sch:home", None), ("mm:sch:char", "bean")):
        screen = _changed(await press(custom_id, value=value))
        assert screen["embed"].description == texts.ALERT_APART
        assert _items(screen) == (None, [INVITE, REFRESH, SETTINGS, LAST_WEEK, PLAN])


async def test_the_reason_has_its_own_line(apart, press):
    """스케줄러 알림은 끄고 공지만 켠 사람. 못 받은 캐릭터의 이유가 먼저다."""
    apart.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}), enabled=False)
    apart.nexon.answers["star"] = error("OPENAPI00011")
    screen = _changed(await press())
    assert screen["embed"].description == (
        "별사탕은 지금 불러올 수 없어요\n"
        "알림을 보내지 못했어요. 메이트가 있는 서버에 함께 있으면 받을 수 있어요\n"
        "알림이 꺼져 있어요 · 길드 숨김"
    )
    assert _items(screen)[1] == [ALERT, INVITE, REFRESH, SETTINGS, PLAN]


async def test_without_a_failed_alert_nothing_is_said(apart, press):
    """서버가 없다는 것만으로는 말하지 않는다. 표시가 없거나 알림을 스스로 모두 끈 사람이다."""
    apart.apart = False
    screen = _changed(await press())
    assert screen["embed"] is None and _items(screen)[1] == [REFRESH, SETTINGS, PLAN]


async def test_the_mark_is_read_only_for_people_without_a_server(mine, press):
    mine.apart = True  # 다른 봇이 남긴 표시
    assert _changed(await press())["embed"] is None
    assert mine.marks_read == 0


async def test_a_stop_is_the_only_reason_told(apart, press):
    """DM 을 막아 멈춘 뒤 서버도 떠났다. 다시 켜는 길 하나만 보여 준다."""
    apart.dm_stopped = True
    screen = _changed(await press())
    assert screen["embed"].description == texts.ALERT_STOPPED
    labels = [label for label, _ in _items(screen)[1]]
    assert labels == ["알림 다시 켜기", "새로고침", "설정", "일정 추가"]


async def test_a_dead_key_is_told_first(apart, press):
    """키부터 다시 넣어야 스케줄러 알림이 나간다. 공지가 못 간 까닭은 설정에 있다."""
    apart.invalid = True
    screen = _changed(await press())
    assert screen["embed"].title == texts.KEY_DEAD_TITLE
    assert texts.ALERT_APART not in str(screen["embed"].to_dict())
    assert "서버에 초대하기" not in [label for label, _ in _items(screen)[1]]


# ── 일정 (#414) ─────────────────────────────────────────────────────────────

TONIGHT = plan(ME, 2, 3, day=MONDAY.date(), minute=1350)
COINS = plan(
    ME, what=What(title="이벤트 코인 쓰기"), day=date(2027, 1, 1), guild_id=None
)
RACE = plan(ME, what=What(title="길드 플래그 레이스"), day=date(2027, 1, 2))


async def test_my_plans_are_on_the_card(mine, press):
    """가까운 둘과 나머지의 수. `N개 남음` 에는 세지 않고 글은 늘지 않는다."""
    mine.plans = [TONIGHT, COINS, RACE]
    screen = _changed(await press())
    words = _words(mine)
    assert words[words.index("일정") :] == [
        *("일정", "외 1개"),
        *("오늘 오후 10:30", "3/6명", "하드 세렌"),
        *("1/1 금 오후 9:30", "나만", "이벤트 코인 쓰기"),
    ]
    assert {"5개 남음", "주간·월간 9개"} <= set(words)
    assert screen["content"] == "-# 2026-12-28 21:00 기준 · NEXON Open API"
    [file] = screen["attachments"]
    assert "일정 오늘 오후 10:30 하드 세렌 3/6명" in file.description


_LINE = "오늘 오후 10:30에 하드 세렌 약속이 있어요 · 외 1개"


@pytest.mark.parametrize(
    "characters",
    [[("bean", "핑크빈")], [("snail", "초록달팽이")], [("empty", "빈 것")]],
    ids=["캐릭터 하나", "다 끝낸 날", "등록한 것이 없음"],
)
async def test_where_the_card_has_no_room_it_is_a_line(mine, press, characters):
    mine.characters, mine.plans = characters, [TONIGHT, RACE]
    mine.nexon.answers["empty"] = _state("빈 것")
    screen = _changed(await press())
    assert screen["content"].split("\n")[-1] == _LINE
    assert "일정" not in _words(mine) and PLAN in _items(screen)[1]


@pytest.mark.parametrize("known", [True, False])
async def test_when_nexon_is_down_my_plans_are_still_there(mine, press, known):
    """일정은 메이트에 저장돼 있다."""
    mine.plans = [TONIGHT, RACE]
    if known:
        await press()
    fetch._loaded.clear()
    mine.nexon.answers = dict.fromkeys(mine.nexon.answers, error("OPENAPI00011"))
    screen = _changed(await press())
    assert screen["content"] == (None if known else _LINE)
    assert ("하드 세렌" in _words(mine)) is known
    assert _items(screen)[1] == [RETRY, SETTINGS, PLAN]


@pytest.mark.parametrize("alert", ["켬", "끔", "막힘", "서버 없음"])
async def test_the_rows_stay_narrow(mine, press, alert):
    """`알림 켜기` 가 함께 서면 263dp 다. 더 긴 것은 앞 줄에 선다(폭은 `conftest.py` 가 모든 화면에서 센다)."""
    mine.subscription = None if alert == "끔" else mine.subscription
    mine.dm_stopped, mine.apart = alert == "막힘", alert == "서버 없음"
    mine.guilds = [] if mine.apart else mine.guilds
    view = _changed(await press())["view"]
    rows = [
        [part["label"] for part in row["components"] if part["type"] == 2]
        for row in view.to_components()
    ]
    last = ["새로고침", "설정", "일정 추가"]
    assert (
        rows
        == {
            "켬": [[], last],
            "끔": [[], ["알림 켜기", *last]],
            "막힘": [[], ["알림 다시 켜기"], last],
            "서버 없음": [[], ["서버에 초대하기"], last],
        }[alert]
    )


_TOP, _BOTTOM = ["새로고침", "설정"], ["지난주", "일정 추가"]


@pytest.mark.parametrize("finished", [False, True], ids=["남음", "다 끝냄"])
@pytest.mark.parametrize(
    ("alert", "stopped", "alone", "rows"),
    [
        (True, False, False, [_TOP, _BOTTOM]),
        (False, False, False, [["알림 켜기", *_TOP], _BOTTOM]),
        (True, True, False, [["알림 다시 켜기"], [*_TOP, *_BOTTOM]]),
        (True, False, True, [["서버에 초대하기"], [*_TOP, *_BOTTOM]]),
        (False, False, True, [["알림 켜기", "서버에 초대하기"], [*_TOP, *_BOTTOM]]),
    ],
    ids=["켬", "끔", "막힘", "서버 없음", "끄고 서버 없음"],
)
async def test_one_character_has_last_week_in_the_second_row(
    mine, press, alert, stopped, alone, rows, finished
):
    """상세가 없어 홈에서 연다. 무엇이 함께 서도 두 줄이다."""
    mine.characters = [("bean", "핑크빈")]
    if finished:
        mine.nexon.answers["bean"] = _state("핑크빈", done=5)
    mine.subscription = Subscription(ME, 21, frozenset(), enabled=alert)
    mine.dm_stopped, mine.apart = stopped, alone
    mine.guilds = [] if alone else mine.guilds
    view = _changed(await press())["view"]
    shown = [
        [part["label"] for part in row["components"]] for row in view.to_components()
    ]
    assert shown == rows
