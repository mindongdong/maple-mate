"""내 설정 `mm:me:*` (#111). 디스코드와 DB 는 가짜다. 저장되는 값은 `tests/db/test_settings.py` 가 본다."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import cooldowns, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import limits, luck_fill
from maple_mate.metrics import service as metrics
from maple_mate.news import service as news
from maple_mate.notification import service as notification
from maple_mate.registration import commands as registration
from maple_mate.registration import service
from maple_mate.registration.key_state import KeyInfo, KeyState
from maple_mate.registration.service import CharacterInfo
from maple_mate.scheduler import service as scheduler
from maple_mate.settings import me
from maple_mate.share import service as share

from .compare_helpers import forget_limits

ME, FRIEND, GUILD_ID = 9, 7, 1
NO_KEY, DEAD_KEY = KeyInfo(KeyState.NONE), KeyInfo(KeyState.INVALID)
_CLOCK = 1_000_000.0  # 0 은 Cooldown 이 지금 시각으로 바꿔 쓴다


class Mine:
    """누른 사람의 저장된 것. 남의 ID 로 읽거나 쓰면 실패한다. calls = 바꾼 일."""

    def __init__(self, monkeypatch) -> None:
        self.characters = [
            CharacterInfo("o1", "핑크빈", 287, True, "스카니아"),
            CharacterInfo("o2", "별사탕", 276, False, "스카니아"),
            CharacterInfo("o3", "달팽이", 265, False, "챌린저스3"),
        ]
        self.key = KeyInfo(KeyState.READY)
        self.kinds: set[str] = {"sunday"}
        self.scheduler = scheduler.Subscription(ME, 21)
        self.member = SimpleNamespace(
            luck_shown=True,
            enhance_news=True,
            destroy_news=False,
            achievement_news=True,
            share_shown=None,  # 공유 링크의 안내 전
        )
        self.links: list = []  # 내가 만든 열린 공유 링크. 새것부터
        self.removed = 1  # 지운 링크 수
        self.counted: dict[str, int] = {}  # 사용 지표
        self.saved = True
        self.stopped = False
        self.unset = False  # 참여자가 있는데 소식 채널을 고른 적이 없는 서버
        self.closed = False  # 소식 채널에 글을 쓸 수 없어 멈춘 서버
        self.dm_stopped = False  # DM 이 막혀 알림이 멈춘 사람
        self.apart = False  # 함께 있는 서버가 없어 알림을 못 보냈다는 표시
        self.guilds = ["서버"]  # 지금 봇과 함께 있는 서버
        self.calls: list[tuple] = []
        self.pictures = 0

        def read(module, name, value):
            async def fake(sf, *args, **kwargs):
                assert ME in args and FRIEND not in args, (name, args)
                return value(kwargs)

            monkeypatch.setattr(module, name, fake)

        def write(module, name):
            async def fake(sf, *args, **kwargs):
                assert ME in (*args, *kwargs.values()), (name, args)
                self.calls.append((name, *(a for a in args if a != ME)))
                self.calls[-1] += tuple(
                    kwargs.items() if name == "set_history_news" else ()
                )

            monkeypatch.setattr(module, name, fake)

        read(
            service,
            "get_characters",
            lambda kw: [
                c for c in self.characters if kw.get("with_excluded") or not c.excluded
            ],
        )
        read(me, "key_info", lambda kw: self.key)
        read(me, "key_state", lambda kw: self.key.state)
        read(service, "has_saved_data", lambda kw: self.saved)
        read(notification, "dm_kinds", lambda kw: self.kinds)
        read(scheduler, "get_subscription", lambda kw: self.scheduler)
        read(news, "is_member", lambda kw: self.member is not None)
        read(news, "get_member", lambda kw: self.member)
        read(share, "opened", lambda kw: self.links)

        async def remove(sf, user_id, codes=None):
            assert user_id == ME
            self.calls.append(("remove", codes))
            return self.removed

        async def count(sf, item, n=1):
            self.counted[item.value] = self.counted.get(item.value, 0) + n

        monkeypatch.setattr(share, "remove", remove)
        monkeypatch.setattr(metrics, "count", count)

        async def needs_channel(sf, guild_id):
            return self.stopped

        async def is_stopped(sf, guild_id):
            return self.closed

        async def channel_unset(sf, guild_id):
            return self.unset

        monkeypatch.setattr(news, "channel_unset", channel_unset)
        monkeypatch.setattr(news, "needs_channel", needs_channel)
        monkeypatch.setattr(news, "is_stopped", is_stopped)
        read(notification, "dm_stopped", lambda kw: self.dm_stopped)
        read(notification, "was_apart", lambda kw: self.apart)
        for module, name in (
            (service, "set_representative"),
            (service, "reset_representative"),
            (service, "show_characters"),
            (service, "show_in_scheduler"),
            (service, "delete_user"),
            (notification, "subscribe_dm"),
            (notification, "unsubscribe_dm"),
            (scheduler, "turn_on"),
            (scheduler, "clear_subscription"),
            (scheduler, "set_hour"),
            (scheduler, "set_excluded"),
            (news, "set_history_news"),
            (news, "leave"),
        ):
            write(module, name)

        async def look(deps, ocid, pose):
            assert self.click.log, "넥슨을 부르기 전에 먼저 답한다"
            self.pictures += 1
            return registration._Look(image=b"png")

        monkeypatch.setattr(registration, "_fetch_look", look)
        monkeypatch.setattr(
            registration, "render_character_list", lambda tiles, limit: b"png"
        )
        self.told = 0  # 키 통합 안내를 부른 횟수(#109)

        async def show_merge_notice(deps, interaction):
            assert interaction.log, "화면을 다 보여 준 뒤에 부른다"
            self.told += 1

        monkeypatch.setattr(me, "show_merge_notice", show_merge_notice)
        self.click: Press


class Press:
    """내 설정을 누른 가짜 Interaction. log = 디스코드로 나간 답."""

    def __init__(
        self,
        custom_id: str | None = None,
        *values: str,
        user_id: int = ME,
        ephemeral: bool = True,
        manager: bool = False,
        guild_id: int | None = GUILD_ID,
        group_dm: bool = False,
        offered: tuple[str, ...] = ("o1", "o2", "o3"),
        at: float = 0.0,
        achievements: bool = True,
        share_links: str = "0",
    ) -> None:
        self.log: list[tuple[str, dict]] = []
        self.type = discord.InteractionType.component
        self.data = {"custom_id": custom_id, "values": list(values)}
        self.extras: dict = {}
        self.guild_id = guild_id
        self.guild = guild_id and SimpleNamespace(
            id=guild_id, get_channel=lambda _: None
        )
        self.context = SimpleNamespace(private_channel=group_dm)
        self.user = SimpleNamespace(id=user_id, send=self._send_dm)
        self.permissions = discord.Permissions(manage_guild=manager)
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
        config = SimpleNamespace(
            game_achievements=achievements,
            luck_backfill=False,
            share_links=share_links,
        )
        deps = SimpleNamespace(
            session_factory="DB", cipher="키", nexon=None, config=config
        )
        self.client = SimpleNamespace(
            deps=deps,
            application_id=1234,
            get_user=lambda user_id: SimpleNamespace(mutual_guilds=["서버"]),
        )
        menu = SimpleNamespace(
            custom_id=custom_id, options=[SimpleNamespace(value=v) for v in offered]
        )
        link = SimpleNamespace(custom_id=None)
        self.message = custom_id and SimpleNamespace(
            id=77,
            flags=SimpleNamespace(ephemeral=ephemeral),
            components=[SimpleNamespace(children=[menu, link])],
        )
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.log),
            send_message=self._first("send"),
            edit_message=self._first("change"),
            defer=self._first("defer"),
        )
        self.followup = SimpleNamespace(send=self._follow)

    async def _follow(self, **kwargs):
        self.log.append(("followup", kwargs))

    def _first(self, name):
        async def call(**kwargs):
            assert not self.log, "첫 답은 한 번뿐이다"
            self.log.append((name, kwargs))

        return call

    async def _send_dm(self, **kwargs):
        self.log.append(("dm", kwargs))
        return SimpleNamespace(channel=SimpleNamespace(id=777))

    async def edit_original_response(self, **kwargs):
        assert self.log
        self.log.append(("edit", kwargs))

    @property
    def text(self) -> str:
        embed = self.log[-1][1]["embed"]
        return "\n".join(filter(None, [embed.title, embed.description]))

    @property
    def items(self) -> list:
        return self.log[-1][1]["view"].children

    @property
    def buttons(self) -> dict[str, str]:
        return {b.label: b.custom_id for b in self.items if hasattr(b, "label")}

    def button(self, label: str) -> discord.ui.Button:
        [found] = [b for b in self.items if getattr(b, "label", None) == label]
        return found


@pytest.fixture
def mine(monkeypatch) -> Mine:
    for cooldown in (
        me._PICTURE_COOLDOWN,
        me._LEVEL_COOLDOWN,
        me._POWER_COOLDOWN,
        me.RESUME_COOLDOWN,
    ):
        cooldown._buckets.clear()
    me._looks.clear()
    forget_limits()
    return Mine(monkeypatch)


async def press(mine: Mine, *args, **kwargs) -> Press:
    mine.click = Press(*args, **kwargs)
    await me.handle_component(mine.click)
    return mine.click


# ── 첫 화면 ─────────────────────────────────────────────────────────────────


async def test_home_starts_with_my_character_and_follows_the_buttons(mine):
    home = await press(mine, me.HOME_ID)
    assert home.text == (
        "내 설정\n"
        "**핑크빈 Lv.287**\n"
        "대표 캐릭터 · 모두 3개\n\n"
        "**알림**　스케줄러, 썬데이\n"
        "**참여**　참여 중\n"
        "**API 키**　정상"
    )
    assert home.log[-1][1]["embed"].thumbnail.url is None
    assert home.buttons == {
        "캐릭터": "mm:me:char",
        "알림": "mm:me:alert",
        "참여": "mm:me:join",
        "API 키": "mm:me:key",
    }
    assert {b.style for b in home.items} == {discord.ButtonStyle.secondary}
    assert mine.pictures == 0 and mine.calls == []


async def test_home_opens_without_anything_saved(mine):
    mine.characters, mine.key, mine.kinds = [], NO_KEY, set()
    mine.scheduler = mine.member = None
    home = await press(mine, me.HOME_ID)
    assert re.findall("　(.*)", home.text) == ["없음", "꺼짐", "참여 전", "미등록"]


async def test_home_tells_when_the_key_stopped_working(mine):
    mine.key = DEAD_KEY
    home = await press(mine, me.HOME_ID)
    assert "**참여**　쉬는 중" in home.text and "다시 등록 필요" in home.text


async def test_home_also_tells_that_the_keys_were_merged(mine):
    await press(mine, me.ALERT_ID)
    assert mine.told == 0
    await press(mine, me.HOME_ID)
    assert mine.told == 1


async def test_a_name_with_markup_stays_plain(mine):
    mine.characters = [CharacterInfo("o1", "**별**", None, True)]
    text = (await press(mine, me.HOME_ID)).text
    assert "**\\*\\*별\\*\\***\n대표 캐릭터 · 모두 1개" in text


async def test_only_managers_see_the_server_settings(mine):
    mine.stopped = True
    member = await press(mine, me.HOME_ID)
    assert "서버 설정" not in member.buttons
    assert texts.SERVER_PICK_AGAIN not in member.text
    manager = await press(mine, me.HOME_ID, manager=True)
    assert manager.buttons["서버 설정"] == "mm:server:home"
    assert manager.button("서버 설정").row == 1
    assert texts.SERVER_PICK_AGAIN in manager.text


async def test_only_managers_are_told_that_no_channel_is_picked(mine):
    line = "소식을 올릴 채널을 아직 고르지 않았어요. 채널을 고르면 친구들의 소식이 올라와요"
    assert line not in (await press(mine, me.HOME_ID, manager=True)).text
    mine.unset = True
    assert line not in (await press(mine, me.HOME_ID)).text
    manager = await press(mine, me.HOME_ID, manager=True)
    assert manager.text.endswith(f"\n\n{line}")
    assert manager.buttons["서버 설정"] == "mm:server:home"


# ── 본인만, 누른 사람 기준 ──────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", [me.HOME_ID, *me._STEPS])
async def test_every_answer_is_private_and_keeps_the_public_message(
    mine, monkeypatch, custom_id
):
    async def opened(deps, interaction, *args, ephemeral):
        await interaction.response.send_message(ephemeral=ephemeral)

    monkeypatch.setattr(me, "handle_my_exp", opened)
    monkeypatch.setattr(me, "handle_my_spec", opened)
    clicked = await press(mine, custom_id, "o1", ephemeral=False)
    how, first = clicked.log[0]
    assert how == "send" and first["ephemeral"] is True
    assert {name for name, _ in clicked.log[1:]} <= {"edit"}  # 방금 보낸 메시지


async def test_leaving_the_picture_clears_it(mine):
    clicked = await press(mine, me.ALERT_ID)
    ((how, message),) = clicked.log
    assert how == "change" and message["attachments"] == []


@pytest.mark.parametrize("picked", [ME, FRIEND, 999], ids=["나", "친구", "봇"])
async def test_right_click_opens_my_own_settings(mine, picked):
    bot = MapleMateBot(deps="DEPS", dev_guild_id=None)
    bot._register_commands()
    menu = bot.tree.get_command("메이트 설정", type=discord.AppCommandType.user)
    clicked = Press()
    await menu.callback(clicked, SimpleNamespace(id=picked))
    ((how, message),) = clicked.log
    assert how == "send" and message["ephemeral"] is True
    assert "핑크빈" in clicked.text


@pytest.mark.parametrize("custom_id", ["mm:me:home", "mm:news:board"])
async def test_the_bot_routes_news_buttons_here(mine, custom_id):
    clicked = Press(custom_id, ephemeral=False)
    bot = MapleMateBot(deps=clicked.client.deps, dev_guild_id=None)
    await bot.on_interaction(clicked)
    assert clicked.log[0][1]["ephemeral"] is True and "내 설정" in clicked.text


@pytest.mark.parametrize("custom_id", [me.HOME_ID, "mm:me:key:delete:yes"])
async def test_clicks_in_a_group_dm_are_left_alone(mine, custom_id):
    """그룹 DM 은 다른 사람이 함께 본다. 봇 DM 은 `test_settings_dm.py` 가 본다."""
    clicked = await press(mine, custom_id, guild_id=None, group_dm=True)
    assert clicked.log == [] and mine.calls == []


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:me:alert:news:on",
        "mm:me:alert:sunday:ON",
        "mm:me:alert:sch",
        "mm:me:join:enhance",
        "mm:me:join:other:off",
        "mm:me:key:delete:no",
        "mm:me:",
    ],
)
async def test_an_unknown_value_changes_nothing(mine, custom_id):
    clicked = await press(mine, custom_id)
    assert mine.calls == [] and clicked.text.startswith("내 설정\n")


async def test_a_failure_can_be_tried_again(mine, monkeypatch):
    async def broken(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(me, "key_info", broken)
    clicked = await press(mine, me.API_KEY_ID)
    assert clicked.text == texts.BROKEN
    assert clicked.buttons == {"다시 시도": me.HOME_ID}


# ── 캐릭터 ──────────────────────────────────────────────────────────────────


async def test_characters_show_the_picture_and_two_menus(mine):
    mine.characters[2] = CharacterInfo("o3", "달팽이", 265, False, None, True)
    opened = await press(mine, me.CHARACTER_ID)
    assert [how for how, _ in opened.log] == ["change", "edit"]
    assert texts.START_LOADING in opened.log[0][1]["embed"].description
    assert opened.text == (
        "뺀 캐릭터는 비교와 소식, 스케줄러에서 빠져요. 스케줄러에서만 빼려면 알림에서 골라요"
    )
    assert [f.filename for f in opened.log[-1][1]["attachments"]] == ["characters.webp"]
    first, shown, *_ = opened.items
    assert first.placeholder == "대표 캐릭터 바꾸기"
    assert [o.value for o in first.options] == ["auto", "o1", "o2"]
    assert (shown.placeholder, shown.min_values) == ("보여 줄 캐릭터", 1)
    assert [(o.value, o.default) for o in shown.options] == [
        ("o1", True),
        ("o2", True),
        ("o3", False),
    ]
    assert list(opened.buttons) == ["내 캐릭터 레벨", "내 캐릭터 전투력", "돌아가기"]


async def test_menus_hold_the_top_twenty_five(mine):
    """여러 서버의 등록을 합친 유저는 캐릭터가 더 많을 수 있다."""
    mine.characters = [
        CharacterInfo(f"o{i}", f"캐릭{i}", 290 - i, i == 0) for i in range(40)
    ]
    first, shown, *_ = (await press(mine, me.CHARACTER_ID)).items
    assert [o.value for o in first.options] == ["auto", *(f"o{i}" for i in range(24))]
    assert [o.value for o in shown.options] == [f"o{i}" for i in range(25)]
    assert shown.max_values == 25


async def test_a_picked_representative_is_saved(mine):
    clicked = await press(mine, me.REPRESENTATIVE_ID, "o2")
    assert mine.calls == [("set_representative", "o2")]
    assert clicked.items[0].custom_id == me.REPRESENTATIVE_ID
    await press(mine, me.REPRESENTATIVE_ID, "auto")
    assert mine.calls[1:] == [("reset_representative",)]


async def test_only_the_characters_that_were_in_the_menu_are_changed(mine):
    """메뉴를 띄운 뒤 매일 갱신이 넣은 캐릭터(o3)는 고르지 않은 것으로 보지 않는다."""
    await press(mine, me.SHOW_ID, "o1", offered=("o1", "o2"))
    assert mine.calls == [("show_characters", {"o1", "o2"}, ["o1"])]


async def test_pictures_are_not_fetched_again_while_i_am_choosing(mine):
    await press(mine, me.CHARACTER_ID)
    assert mine.pictures == 3
    await press(mine, me.SHOW_ID, "o1", "o2", at=1)
    again = await press(mine, me.CHARACTER_ID, at=2)
    assert mine.pictures == 3 and again.items[0].custom_id == me.REPRESENTATIVE_ID


async def test_five_seconds_between_picture_downloads(mine):
    await press(mine, me.CHARACTER_ID)
    me._looks.clear()
    soon = await press(mine, me.CHARACTER_ID, at=1)
    assert "잠시 뒤에 다시 눌러 주세요" in soon.text and mine.pictures == 3
    assert soon.buttons == {"다시 시도": me.CHARACTER_ID}
    await press(mine, me.CHARACTER_ID, at=6)
    assert mine.pictures == 6


async def test_without_a_key_and_characters_i_am_led_to_start(mine):
    mine.characters, mine.key = [], NO_KEY
    clicked = await press(mine, me.CHARACTER_ID)
    assert clicked.text == "API 키를 한 번 등록하면 캐릭터를 자동으로 가져와요"
    assert clicked.buttons == {"시작하기": "mm:start:open", "돌아가기": me.HOME_ID}


async def test_characters_without_a_key_can_still_be_managed(mine):
    mine.key = NO_KEY
    clicked = await press(mine, me.CHARACTER_ID)
    assert [i.custom_id for i in clicked.items[:2]] == [
        me.REPRESENTATIVE_ID,
        me.SHOW_ID,
    ]


async def test_when_everything_is_hidden_i_can_bring_it_back(mine):
    mine.characters = [CharacterInfo("o1", "핑크빈", 287, False, None, True)]
    clicked = await press(mine, me.CHARACTER_ID)
    assert [i.custom_id for i in clicked.items] == [me.SHOW_ID, me.HOME_ID]


@pytest.mark.parametrize(
    ("custom_id", "name"),
    [(me.LEVEL_ID, "handle_my_exp"), (me.POWER_ID, "handle_my_spec")],
)
async def test_my_characters_open_in_a_new_private_message(
    mine, monkeypatch, custom_id, name
):
    opened = []

    async def handler(deps, interaction, *args):
        opened.append(custom_id)

    monkeypatch.setattr(me, name, handler)
    await press(mine, custom_id)
    soon = await press(mine, custom_id, at=9)
    assert opened == [custom_id]
    ((how, message),) = soon.log  # 캐릭터 칸은 그대로 둔다
    assert how == "send" and message["ephemeral"] is True
    assert soon.buttons == {"다시 시도": custom_id}
    await press(mine, custom_id, at=11)
    assert opened == [custom_id, custom_id]


async def test_pressing_again_while_it_is_being_made_does_not_ask_twice(
    mine, monkeypatch
):
    """전투력은 넥슨을 수십 번 불러 간격(10초)보다 오래 걸릴 수 있다."""
    opened, done = [], asyncio.Event()

    async def handler(deps, interaction, *args):
        opened.append(interaction.user.id)
        if len(opened) == 1:
            await done.wait()

    monkeypatch.setattr(me, "handle_my_spec", handler)
    monkeypatch.setattr(me, "handle_my_exp", handler)
    first = asyncio.create_task(press(mine, me.POWER_ID))
    await asyncio.sleep(0)
    again = await press(mine, me.POWER_ID, at=11)
    assert opened == [ME] and again.log == [("defer", {})]
    await press(mine, me.LEVEL_ID)  # 다른 버튼은 막지 않는다
    assert opened == [ME, ME]
    done.set()
    await first
    await press(mine, me.POWER_ID, at=22)
    assert opened == [ME, ME, ME]


_ASKS_NEXON = [
    me.CHARACTER_ID,
    me.REPRESENTATIVE_ID,
    me.SHOW_ID,
    me.LEVEL_ID,
    me.POWER_ID,
]


@pytest.mark.parametrize("custom_id", _ASKS_NEXON)
@pytest.mark.parametrize("who", ["나", "서버"])
async def test_buttons_that_ask_nexon_share_the_limit_of_the_comparison(
    mine, monkeypatch, custom_id, who
):
    """`/비교` 와 한 몫이다(#142). 넘치면 넥슨을 부르지도, 고른 것을 저장하지도 않는다."""
    opened = []

    async def handler(deps, interaction, *args):
        opened.append(interaction.guild_id)
        await interaction.response.send_message()

    monkeypatch.setattr(me, "handle_my_exp", handler)
    monkeypatch.setattr(me, "handle_my_spec", handler)
    many = [ME] * 10 if who == "나" else [100 + i // 10 for i in range(60)]
    for user_id in many:
        limits.act(Press(user_id=user_id))

    held = await press(mine, custom_id, "o1")
    assert "잠시 뒤에 다시 눌러 주세요" in held.text
    assert held.log[0][0] in ("send", "change") and len(held.log) == 1
    assert (mine.calls, mine.pictures, opened) == ([], 0, [])

    for kwargs in ({"guild_id": 2}, {"at": 61}):  # 다른 서버, 1분 뒤
        await press(mine, custom_id, "o1", **kwargs)
        assert mine.pictures or opened
        me._looks.clear()
        mine.pictures = 0
        opened.clear()


async def test_a_long_line_of_pictures_is_a_private_wait(mine, monkeypatch):
    async def crowded(deps, interaction, *args):
        await interaction.response.defer(ephemeral=True)
        raise cooldowns.TooSoon(5.0)

    monkeypatch.setattr(me, "handle_my_spec", crowded)
    held = await press(mine, me.POWER_ID)
    [_, (how, message)] = held.log
    assert how == "followup" and message["ephemeral"] is True
    assert held.buttons == {"다시 시도": me.POWER_ID}
    assert "잠시 뒤에 다시 눌러 주세요" in held.text


async def test_redrawing_the_characters_is_held_only_when_it_never_stops(mine):
    """그림을 받아 두었으면 넥슨을 부르지 않는다. 그래도 카드는 그린다."""
    await press(mine, me.CHARACTER_ID)
    for turn in range(40):
        assert "잠시 뒤에" not in (await press(mine, me.CHARACTER_ID, at=turn / 4)).text
    assert "잠시 뒤에" in (await press(mine, me.CHARACTER_ID, at=11)).text


async def test_buttons_that_do_not_ask_nexon_are_not_held(mine):
    for _ in range(10):
        limits.act(Press())
    for custom_id in [me.HOME_ID, *me._STEPS]:
        if custom_id not in _ASKS_NEXON:
            assert "잠시 뒤에" not in (await press(mine, custom_id)).text


# ── 알림 ────────────────────────────────────────────────────────────────────


async def test_alerts_show_what_is_on(mine):
    clicked = await press(mine, me.ALERT_ID)
    assert clicked.text == (
        "DM으로 받을 알림\n누르면 켜지고 꺼져요\n\n"
        "**스케줄러 시각**　21:00\n"
        "**스케줄러에 보여 줄 내용**　일일, 주간, 보스, 길드\n"
        "**스케줄러에 보여 줄 캐릭터**　3개 중 3개\n"
        "고른 내용과 캐릭터만 스케줄러와 알림에 나와요. 비교와 소식은 그대로예요"
    )
    assert clicked.buttons == {
        "스케줄러 켜짐": "mm:me:alert:sch:off",
        "썬데이 켜짐": "mm:me:alert:sunday:off",
        "공지 꺼짐": "mm:me:alert:notice:on",
        "DM에서 스케줄러 열기": "mm:sch:open",
        "돌아가기": me.HOME_ID,
    }
    green, grey = discord.ButtonStyle.success, discord.ButtonStyle.secondary
    styles = [b.style for b in clicked.items if hasattr(b, "label")]
    assert styles == [green, green, grey, grey, grey]
    assert [(i.row, i.type.name) for i in clicked.items[3:]] == [
        (1, "select"),
        (2, "select"),
        (3, "select"),
        (4, "button"),
        (4, "button"),
    ]


def _menu(clicked: Press, custom_id: str) -> tuple[discord.ui.Select, list[str]]:
    """메뉴와 지금 골라져 있는 값들."""
    [menu] = [i for i in clicked.items if i.custom_id == custom_id]
    return menu, [o.value for o in menu.options if o.default]


async def test_the_hour_and_what_to_show_are_menus(mine):
    hidden = frozenset({"길드", "주간"})
    mine.scheduler = scheduler.Subscription(ME, 8, hidden, enabled=False)
    clicked = await press(mine, me.ALERT_ID)
    assert "**스케줄러 시각**　08:00\n" in clicked.text
    assert "**스케줄러에 보여 줄 내용**　일일, 보스\n" in clicked.text

    hours, picked = _menu(clicked, me.HOUR_ID)
    assert (hours.placeholder, picked) == ("스케줄러 시각", ["8"])
    assert [o.label for o in hours.options] == [f"{h:02}:00" for h in range(24)]
    assert (hours.min_values, hours.max_values) == (1, 1)

    shown, picked = _menu(clicked, me.BUCKET_ID)
    assert (shown.placeholder, picked) == (
        "스케줄러에 보여 줄 내용",
        ["daily", "boss"],
    )
    assert [o.label for o in shown.options] == ["일일", "주간", "보스", "길드"]
    assert (shown.min_values, shown.max_values) == (1, 4)


async def test_before_the_first_alert_it_is_nine_and_everything(mine):
    mine.scheduler = None
    clicked = await press(mine, me.ALERT_ID)
    assert _menu(clicked, me.HOUR_ID)[1] == ["21"]
    assert len(_menu(clicked, me.BUCKET_ID)[1]) == 4


@pytest.mark.parametrize("state", [KeyInfo(KeyState.READY), NO_KEY, DEAD_KEY])
async def test_picking_changes_only_that(mine, state):
    """알림을 켜고 끄지 않는다. 키가 없어도 저장해 둔다."""
    mine.key = state
    for hour in ("0", "23"):
        clicked = await press(mine, me.HOUR_ID, hour)
        assert clicked.text.startswith("DM으로 받을 알림")
    await press(mine, me.BUCKET_ID, "daily", "boss")
    await press(mine, me.BUCKET_ID, "guild", "boss", "weekly", "daily")
    assert mine.calls == [
        ("set_hour", 0),
        ("set_hour", 23),
        ("set_excluded", frozenset({"주간", "길드"})),
        ("set_excluded", frozenset()),
    ]


@pytest.mark.parametrize(
    ("custom_id", "values"),
    [
        (me.HOUR_ID, ()),
        (me.HOUR_ID, ("24",)),
        (me.HOUR_ID, ("-1",)),
        (me.HOUR_ID, ("08",)),
        (me.HOUR_ID, ("아홉",)),
        (me.HOUR_ID, ("8", "9")),
        (me.BUCKET_ID, ()),
        (me.BUCKET_ID, ("quest",)),
        (me.BUCKET_ID, ("daily", "quest")),
        (me.BUCKET_ID, ("daily", "weekly", "boss", "guild", "daily")),
    ],
)
async def test_a_wrong_pick_changes_nothing(mine, custom_id, values):
    clicked = await press(mine, custom_id, *values)
    assert mine.calls == [] and clicked.text.startswith("DM으로 받을 알림")


# ── 스케줄러에서만 캐릭터 빼기 (#190) ───────────────────────────────────────


def _hide(mine, *ocids: str) -> None:
    mine.characters = [
        replace(c, scheduler_hidden=c.ocid in ocids) for c in mine.characters
    ]


async def test_the_characters_in_the_scheduler_are_a_menu(mine):
    _hide(mine, "o2")
    clicked = await press(mine, me.ALERT_ID)
    assert "**스케줄러에 보여 줄 캐릭터**　3개 중 2개\n" in clicked.text
    menu, picked = _menu(clicked, "mm:me:alert:chars")
    assert (menu.placeholder, picked) == ("스케줄러에 보여 줄 캐릭터", ["o1", "o3"])
    assert (menu.min_values, menu.max_values) == (1, 3)
    assert [(o.label, o.description) for o in menu.options] == [
        ("핑크빈", "Lv.287 · 스카니아"),
        ("별사탕", "Lv.276 · 스카니아"),
        ("달팽이", "Lv.265 · 챌린저스3"),
    ]


async def test_characters_hidden_everywhere_are_not_in_that_menu(mine):
    mine.characters[0] = replace(mine.characters[0], excluded=True)
    clicked = await press(mine, me.ALERT_ID)
    menu, picked = _menu(clicked, me.SCHEDULER_SHOW_ID)
    assert [o.value for o in menu.options] == picked == ["o2", "o3"]
    assert "　2개 중 2개\n" in clicked.text


async def test_that_menu_holds_the_top_twenty_five(mine):
    mine.characters = [
        CharacterInfo(f"o{i}", f"캐릭{i}", 290 - i, i == 0) for i in range(26)
    ]
    _hide(mine, "o0", "o25")
    clicked = await press(mine, me.ALERT_ID)
    menu, picked = _menu(clicked, me.SCHEDULER_SHOW_ID)
    assert [o.value for o in menu.options] == [f"o{i}" for i in range(25)]
    assert picked == [f"o{i}" for i in range(1, 25)]
    assert "　25개 중 24개\n" in clicked.text


async def test_when_only_hidden_ones_are_left_the_menu_says_what_is_shown(mine):
    """스케줄러에는 남은 것이 모두 나온다(`scheduler.in_scheduler`). 메뉴도 같다."""
    mine.characters = mine.characters[:2]
    _hide(mine, "o1", "o2")
    clicked = await press(mine, me.ALERT_ID)
    assert _menu(clicked, me.SCHEDULER_SHOW_ID)[1] == ["o1", "o2"]
    assert "　2개 중 2개\n" in clicked.text


@pytest.mark.parametrize(
    ("count", "key"),
    [(0, KeyInfo(KeyState.READY)), (1, KeyInfo(KeyState.READY)), (3, NO_KEY)],
    ids=["캐릭터 없음", "캐릭터 하나", "키 없음"],
)
async def test_there_is_nothing_to_choose(mine, count, key):
    mine.characters, mine.key = mine.characters[:count], key
    clicked = await press(mine, me.ALERT_ID)
    ids = [getattr(item, "custom_id", None) for item in clicked.items]
    assert me.SCHEDULER_SHOW_ID not in ids
    assert "스케줄러에 보여 줄 캐릭터" not in clicked.text
    assert clicked.text.endswith(
        "고른 내용은 알림과 스케줄러 화면에 함께 적용돼요. 하나는 남겨야 해요"
    )


@pytest.mark.parametrize("guild_id", [GUILD_ID, None], ids=["서버", "봇 DM"])
@pytest.mark.parametrize("stopped", [False, True])
async def test_the_alerts_fit_in_five_rows(mine, guild_id, stopped):
    mine.dm_stopped = stopped
    clicked = await press(mine, me.ALERT_ID, guild_id=guild_id)
    rows = clicked.log[-1][1]["view"].to_components()
    kinds = [{part["type"] for part in row["components"]} for row in rows]
    assert kinds == [{2}, {3}, {3}, {3}, {2}]


async def test_picking_characters_for_the_scheduler_changes_only_the_menu(mine):
    """메뉴를 띄운 뒤 매일 갱신이 넣은 캐릭터(o3)는 고르지 않은 것으로 보지 않는다."""
    clicked = await press(mine, me.SCHEDULER_SHOW_ID, "o1", offered=("o1", "o2"))
    assert mine.calls == [("show_in_scheduler", {"o1", "o2"}, ["o1"])]
    assert clicked.text.startswith("DM으로 받을 알림")


async def test_homework_is_not_said_in_the_alerts(mine):
    clicked = await press(mine, me.ALERT_ID)
    said = [clicked.text, *(str(i.to_component_dict()) for i in clicked.items)]
    assert not any("숙제" in text for text in said)


@pytest.mark.parametrize(
    ("value", "call"),
    [
        ("sch:on", ("turn_on",)),
        ("sch:off", ("clear_subscription",)),
        ("sunday:on", ("subscribe_dm", "sunday")),
        ("sunday:off", ("unsubscribe_dm", "sunday")),
        ("notice:on", ("subscribe_dm", "notice")),
        ("notice:off", ("unsubscribe_dm", "notice")),
    ],
)
async def test_each_alert_is_changed_alone(mine, value, call):
    clicked = await press(mine, f"mm:me:alert:{value}")
    assert mine.calls == [call]
    assert clicked.text.startswith("DM으로 받을 알림")


async def test_the_scheduler_alert_needs_a_key(mine):
    mine.key = NO_KEY
    clicked = await press(mine, "mm:me:alert:sch:on")
    assert mine.calls == []
    assert clicked.text == "스케줄러 알림은 API 키가 있어야 받을 수 있어요"
    assert clicked.buttons == {"시작하기": "mm:start:open", "돌아가기": me.ALERT_ID}
    await press(mine, "mm:me:alert:notice:on")
    await press(mine, "mm:me:alert:sch:off")
    assert mine.calls == [("subscribe_dm", "notice"), ("clear_subscription",)]


# ── 참여 ────────────────────────────────────────────────────────────────────


# 동의 화면을 보지 않고 전부터 참여한 사람도 켜기 전에 읽는다
TOLD = (
    "업적 소식을 켜면 새로 이룬 메이플 업적과 이 서버에서 몇 번째인지가 채널에 올라와요\n"
    "켜면 지금까지 이룬 업적도 친구들이 볼 수 있어요\n"  # `같이 노릴 업적`(#312)
    "업적 소식을 꺼도 친구의 순서를 셀 때는 이름 없이 들어가요"
)


# 메뉴에는 제목 자리가 없어 지금 값을 글로도 적는다
NOW = "**강화 운**　켜짐\n**강화 소식**　켜짐\n**파괴 소식**　꺼짐\n**업적 소식**　켜짐"
KINDS = ("luck", "enhance", "destroy", "achievement")


async def test_what_is_on_here_is_one_menu(mine):
    """넷을 버튼으로 두면 휴대폰에서 글자가 잘린다 (#404)."""
    clicked = await press(mine, me.JOIN_ID)
    assert clicked.text == (f"이 서버의 비교와 소식에 참여하고 있어요\n{TOLD}\n\n{NOW}")
    assert clicked.buttons == {"참여 취소": me.LEAVE_ID, "돌아가기": me.HOME_ID}
    menu, picked = _menu(clicked, me.PICK_ID)
    assert menu.placeholder == "이 서버에서 켤 것"
    assert (menu.min_values, menu.max_values) == (0, 4)
    assert [option.value for option in menu.options] == list(KINDS)
    assert picked == ["luck", "enhance", "achievement"]
    assert menu.options[0].description == "끄면 이 서버의 강화 운 순위에서 빠져요"
    assert menu.options[3].description == (
        "새로 이룬 업적의 소식. 지금까지 이룬 업적도 친구들이 볼 수 있어요"
    )


def _set(**columns: bool) -> tuple:
    return ("set_history_news", GUILD_ID, *columns.items())


async def test_picking_turns_on_what_i_chose_and_off_the_rest(mine):
    clicked = await press(mine, me.PICK_ID, "destroy", "luck", offered=KINDS)
    await press(mine, me.PICK_ID, offered=KINDS)  # 하나도 고르지 않아도 된다
    on = {"luck_shown": True, "enhance_news": False, "destroy_news": True}
    assert mine.calls == [
        _set(**on, achievement_news=False),
        _set(**dict.fromkeys(on, False), achievement_news=False),
    ]
    assert "참여 취소" in clicked.buttons


async def test_only_what_was_in_the_menu_is_changed(mine):
    """메뉴를 띄운 뒤 항목이 늘었으면 그것은 고르지 않은 것으로 보지 않는다."""
    await press(mine, me.PICK_ID, "luck", offered=("luck", "enhance"))
    assert mine.calls == [_set(luck_shown=True, enhance_news=False)]


@pytest.mark.parametrize("values", [("levels",), ("luck", "levels"), ("luck_shown",)])
async def test_an_unknown_kind_changes_nothing(mine, values):
    clicked = await press(mine, me.PICK_ID, *values, offered=KINDS)
    assert mine.calls == [] and "참여 취소" in clicked.buttons


async def test_closed_achievement_news_are_not_in_the_menu(mine):
    """`GAME_ACHIEVEMENTS=0`. 앞서 띄운 메뉴에서 골라도 업적 소식만 그대로다."""
    clicked = await press(
        mine, me.PICK_ID, "luck", "achievement", offered=KINDS, achievements=False
    )
    assert mine.calls == [_set(luck_shown=True, enhance_news=False, destroy_news=False)]
    menu, _ = _menu(clicked, me.PICK_ID)
    assert [option.value for option in menu.options] == list(KINDS[:3])
    assert menu.max_values == 3 and "업적" not in clicked.text


# 0.2.1 까지의 스위치. 이미 열어 둔 화면에서 누를 수 있다


async def test_enhancement_and_destruction_news_are_separate(mine):
    await press(mine, "mm:me:join:enhance:off")
    await press(mine, "mm:me:join:destroy:on")
    assert mine.calls == [
        ("set_history_news", GUILD_ID, ("enhance_news", False)),
        ("set_history_news", GUILD_ID, ("destroy_news", True)),
    ]


async def test_luck_is_turned_on_and_off_alone(mine):
    await press(mine, "mm:me:join:luck:off")
    mine.member.luck_shown = False
    clicked = await press(mine, "mm:me:join:luck:on")
    assert mine.calls == [
        ("set_history_news", GUILD_ID, ("luck_shown", False)),
        ("set_history_news", GUILD_ID, ("luck_shown", True)),
    ]
    assert "**강화 운**　꺼짐" in clicked.text
    assert "luck" not in _menu(clicked, me.PICK_ID)[1]


async def test_turning_luck_on_starts_the_year_at_once(mine, monkeypatch):
    """지난 1년의 기록은 켤 때만 바로 받기 시작한다. 이미 켜져 있었으면 `start` 가 할 일이 없어 끝난다."""
    started = []
    monkeypatch.setattr(luck_fill, "start", lambda deps, uid: started.append(uid))
    await press(mine, "mm:me:join:luck:off")
    await press(mine, "mm:me:join:destroy:on")
    await press(mine, me.PICK_ID, "destroy", offered=KINDS)
    assert started == []
    await press(mine, "mm:me:join:luck:on")
    await press(mine, me.PICK_ID, "luck", offered=KINDS)
    assert started == [ME, ME]


async def test_achievement_news_are_turned_on_and_off(mine):
    await press(mine, "mm:me:join:achievement:off")
    await press(mine, "mm:me:join:achievement:on")
    assert mine.calls == [
        ("set_history_news", GUILD_ID, ("achievement_news", False)),
        ("set_history_news", GUILD_ID, ("achievement_news", True)),
    ]


@pytest.mark.parametrize("value", ["on", "off"])
async def test_closed_achievement_news_have_no_switch(mine, value):
    """`GAME_ACHIEVEMENTS=0`. 앞서 띄운 버튼을 눌러도 바뀌지 않고 지금 칸이 나온다."""
    clicked = await press(mine, f"mm:me:join:achievement:{value}", achievements=False)
    assert mine.calls == [] and "참여 취소" in clicked.buttons
    assert not any("업적" in said for said in (*clicked.buttons, clicked.text))


@pytest.mark.parametrize("key", [KeyInfo(KeyState.READY), NO_KEY, DEAD_KEY])
async def test_the_menu_is_above_the_buttons(mine, key):
    mine.key = key
    menu, *rest = (await press(mine, me.JOIN_ID)).items
    assert menu.custom_id == me.PICK_ID
    assert [button.label for button in rest][-2:] == ["참여 취소", "돌아가기"]
    assert len(rest) == (2 if key.state is KeyState.READY else 3)


async def test_leaving_and_joining_again(mine):
    mine.member = None
    clicked = await press(mine, me.LEAVE_ID)
    assert mine.calls == [("leave", GUILD_ID)]
    assert clicked.text == "아직 이 서버에 참여하지 않았어요"
    assert clicked.buttons == {"참여하기": "mm:start:open", "돌아가기": me.HOME_ID}


async def test_a_participant_without_a_key_is_told_why_they_are_missing(mine):
    mine.key = NO_KEY
    clicked = await press(mine, me.JOIN_ID)
    assert clicked.text == f"{texts.ME_JOIN_PAUSED}\n{TOLD}\n\n{NOW}"
    assert "시작하기" in clicked.buttons and "참여 취소" in clicked.buttons


async def test_a_dead_key_leads_to_registering_it_again(mine):
    """키가 무효면 어느 칸이든 같은 글과 버튼이 나온다(#109)."""
    mine.key = DEAD_KEY
    joined = await press(mine, me.JOIN_ID)
    assert joined.text == f"{texts.ME_JOIN_PAUSED}\n{TOLD}\n\n{NOW}"
    assert joined.buttons["키 다시 등록"] == "mm:start:key"
    alert = await press(mine, "mm:me:alert:sch:on")
    mine.characters = []
    empty = await press(mine, me.CHARACTER_ID)
    for clicked, back in ((alert, me.ALERT_ID), (empty, me.HOME_ID)):
        assert clicked.text == f"{texts.KEY_DEAD_TITLE}\n{texts.KEY_DEAD_GUIDE}"
        assert list(clicked.buttons.items()) == [
            ("키 다시 등록", "mm:start:key"),
            ("키 발급 방법", None),
            ("돌아가기", back),
        ]
        how = clicked.button("키 발급 방법")
        assert how.url == "https://maplemate.site/getting-started#api-key"
    assert mine.calls == []


# ── API 키 ──────────────────────────────────────────────────────────────────


async def test_the_key_is_deleted_only_after_confirming(mine):
    asked = await press(mine, me.DELETE_ID)
    assert asked.text == (
        "키를 삭제할까요?\n캐릭터, 알림, 모든 서버의 참여가 함께 삭제돼요"
    )
    assert asked.buttons == {"삭제": me.DELETE_YES_ID, "취소": me.API_KEY_ID}
    assert asked.button("삭제").style is discord.ButtonStyle.danger
    await press(mine, asked.buttons["취소"])
    assert mine.calls == []
    done = await press(mine, asked.buttons["삭제"])
    assert mine.calls == [("delete_user", "키")]
    assert done.text == texts.ME_DELETED
    assert done.buttons == {"시작하기": "mm:start:open"}


async def test_the_key_shows_its_state_and_day(mine):
    # 한국 시각으로는 다음 날이다
    mine.key = KeyInfo(KeyState.READY, datetime(2020, 12, 19, 16, tzinfo=timezone.utc))
    clicked = await press(mine, me.API_KEY_ID)
    assert clicked.text == "API 키\n**상태**　정상\n**등록**　2020년 12월 20일"
    assert clicked.buttons == {
        "키 바꾸기": "mm:start:key",
        "키 삭제": me.DELETE_ID,
        "돌아가기": me.HOME_ID,
    }
    assert me._day(datetime.now(timezone.utc)).count("년") == 0


async def test_a_dead_key_can_be_registered_again_or_deleted(mine):
    mine.key = DEAD_KEY
    clicked = await press(mine, me.API_KEY_ID)
    assert clicked.text == "API 키\n**상태**　다시 등록 필요"
    assert clicked.button("키 다시 등록").style is discord.ButtonStyle.primary
    assert "키 삭제" in clicked.buttons


async def test_without_a_key_my_saved_data_can_be_deleted(mine):
    mine.key = NO_KEY
    clicked = await press(mine, me.API_KEY_ID)
    assert clicked.buttons == {
        "API 키 등록": "mm:start:open",
        "내 정보 삭제": me.DELETE_ID,
        "돌아가기": me.HOME_ID,
    }
    asked = await press(mine, me.DELETE_ID)
    assert asked.text.startswith("내 정보를 삭제할까요?")
    mine.saved = False
    assert "내 정보 삭제" not in (await press(mine, me.API_KEY_ID)).buttons


# ── 공유 링크 (#370) ────────────────────────────────────────────────────────

_MADE = datetime(2026, 12, 31, 12, 12, tzinfo=timezone.utc)  # 한국은 21:12


def _link(code: str = "c1", field: str = "power", guild: int = GUILD_ID, **more):
    values = {"realm": "본서버", "slot": None, "created_at": _MADE} | more
    until = values["created_at"] + share.KEEP
    return SimpleNamespace(
        code=code, field=field, guild_id=guild, expires_at=until, **values
    )


async def share_press(mine, custom_id=me.SHARE_ID, *values, on="1", **kwargs):
    return await press(mine, custom_id, *values, share_links=on, **kwargs)


async def test_home_leads_to_the_share_links(mine):
    mine.links = [_link()]
    home = await share_press(mine, me.HOME_ID)
    assert home.text.endswith("**API 키**　정상\n**공유 링크**　열린 링크 1개")
    assert list(home.buttons)[-1] == "공유 링크"
    assert home.buttons["공유 링크"] == "mm:me:share"
    assert home.button("공유 링크").row == 1
    mine.links = []
    assert "열린 링크 없음" in (await share_press(mine, me.HOME_ID)).text


async def test_the_second_row_of_home_holds_everything(mine):
    """`공유 링크`, `알림 다시 켜기`, `서버 설정` 이 모두 있어도 한 줄이다. 폭은 conftest 가 본다."""
    mine.dm_stopped = True
    home = await share_press(mine, me.HOME_ID, manager=True)
    second = [b.label for b in home.items if b.row == 1]
    assert second == ["공유 링크", "알림 다시 켜기", "서버 설정"]


async def test_my_open_links_are_listed_newest_first(mine):
    """다른 서버의 것도 지울 수 있게 나온다. 서버의 이름과 링크의 주소는 적지 않는다."""
    mine.member.share_shown = False
    mine.links = [
        _link("c1"),
        _link("c2", "level", realm="챌린저스"),
        _link("c3", "luck", guild=5),
        _link("c4", "brag", slot="hat"),
    ]
    shown = await share_press(mine)
    day = "12월 31일 · 1월 30일에 사라져요"
    text = re.sub(r"\d{4}년 ", "", shown.text)  # 올해가 아니면 연도가 붙는다
    assert text.startswith(
        "공유 링크\n열려 있는 링크 4개\n"
        f"전투력 · {day}\n"
        f"챌린저스 레벨 · {day}\n"
        f"강화 운 · {day} · 다른 서버\n"
        f"모자 자랑 · {day}"
    )
    for code in ("c1", "c2", "c3", "c4", "maplemate.site"):
        assert code not in shown.text
    menu = shown.items[0]
    assert menu.placeholder == "지울 링크 고르기" and menu.custom_id == me.SHARE_PICK_ID
    assert [o.value for o in menu.options] == ["c1", "c2", "c3", "c4"]
    assert "21:12" in menu.options[0].label  # 같은 날의 링크를 가른다
    assert list(shown.buttons) == [
        "친구의 공유 링크에 나오기 꺼짐",
        "모두 지우기",
        "돌아가기",
    ]


async def test_twenty_links_fit(mine):
    mine.links = [_link(f"c{i}", "brag", slot="weapon", guild=5) for i in range(20)]
    shown = await share_press(mine)
    assert len(shown.items[0].options) == 20
    assert len(shown.log[-1][1]["embed"].description) < 4096


async def test_without_links_there_is_only_the_switch(mine):
    mine.member.share_shown = True
    shown = await share_press(mine)
    assert shown.text.startswith("공유 링크\n열려 있는 링크가 없어요")
    assert texts.ME_SHARE_GUIDE in shown.text
    assert shown.buttons == {
        "친구의 공유 링크에 나오기 켜짐": "mm:me:share:off",
        "돌아가기": me.HOME_ID,
    }


async def test_who_was_not_told_sees_it_off_and_can_go_either_way(mine):
    """안내 전이다. 그냥 두면 안내가 올라갈 때 켜지므로, 계속 꺼 둘 길이 함께 있다 (#369)."""
    shown = await share_press(mine)
    assert shown.buttons == {
        "친구의 공유 링크에 나오기 꺼짐": "mm:me:share:on",
        "계속 꺼 두기": "mm:me:share:off",
        "돌아가기": me.HOME_ID,
    }
    assert texts.ME_SHARE_UNTOLD in shown.text
    # 안내가 이미 나갔거나 꺼져 있는 서버에서도 사실이어야 한다
    assert "안내" not in texts.ME_SHARE_UNTOLD
    for state in (True, False):
        mine.member.share_shown = state
        other = await share_press(mine)
        assert texts.ME_SHARE_UNTOLD not in other.text
        assert "계속 꺼 두기" not in other.buttons


@pytest.mark.parametrize("before", [None, False, True])
@pytest.mark.parametrize("on", [True, False])
async def test_the_switch_saves_at_once(mine, before, on):
    """켤 때도 끌 때도 확인을 거치지 않는다. 무엇이 나오는지는 스위치 위에 적혀 있다."""
    mine.member.share_shown = before
    shown = await share_press(mine, f"mm:me:share:{'on' if on else 'off'}")
    assert mine.calls == [("set_history_news", GUILD_ID, ("share_shown", on))]
    told = before is True and not on
    assert (texts.ME_SHARE_CLOSED in shown.text) is told
    assert shown.text.startswith("공유 링크")


async def test_picking_a_link_removes_only_that_one(mine):
    mine.links = [_link("c1"), _link("c2")]
    shown = await share_press(mine, me.SHARE_PICK_ID, "c1")
    assert mine.calls == [("remove", ["c1"])]
    assert shown.text.startswith("공유 링크")
    assert mine.counted == {"share_closed": 1}


async def test_an_expired_link_just_shows_the_list_again(mine):
    mine.links, mine.removed = [_link("c2")], 0
    shown = await share_press(mine, me.SHARE_PICK_ID, "c1")
    assert "열려 있는 링크 1개" in shown.text and mine.counted == {}


async def test_removing_all_asks_first(mine):
    mine.links = [_link("c1"), _link("c2")]
    asked = await share_press(mine, me.SHARE_CLEAR_ID)
    assert mine.calls == [] and texts.ME_SHARE_CLEAR_TITLE in asked.text
    assert asked.buttons == {"모두 지우기": me.SHARE_CLEAR_YES_ID, "취소": me.SHARE_ID}
    assert asked.button("모두 지우기").style is discord.ButtonStyle.danger
    mine.removed = 2
    await share_press(mine, me.SHARE_CLEAR_YES_ID)
    assert mine.calls == [("remove", None)] and mine.counted == {"share_closed": 2}


async def test_someone_who_has_not_joined_sees_only_links_made_elsewhere(mine):
    mine.member = None
    home = await share_press(mine, me.HOME_ID)
    assert "공유 링크" not in home.buttons
    assert (await share_press(mine)).buttons == home.buttons  # 칸이 없어 첫 화면이다
    mine.links = [_link(guild=5)]
    assert "공유 링크" in (await share_press(mine, me.HOME_ID)).buttons
    shown = await share_press(mine)
    assert list(shown.buttons) == ["모두 지우기", "돌아가기"]
    assert texts.ME_SHARE_GUIDE not in shown.text


@pytest.mark.parametrize("switch", ["0", "close"])
async def test_nothing_about_links_shows_while_they_are_off(mine, switch):
    mine.links, mine.member.share_shown = [_link()], True
    home = await share_press(mine, me.HOME_ID, on=switch)
    assert "공유" not in home.text and "공유 링크" not in home.buttons
    assert (await share_press(mine, on=switch)).buttons == home.buttons


async def test_an_old_screen_can_stop_but_not_start_while_links_are_off(mine):
    """앞서 열어 둔 화면에서 끄기와 지우기는 된다."""
    mine.links = [_link()]
    await share_press(mine, "mm:me:share:on", on="0")
    assert mine.calls == []
    await share_press(mine, "mm:me:share:off", on="0")
    await share_press(mine, me.SHARE_PICK_ID, "c1", on="0")
    assert [name for name, *_ in mine.calls] == ["set_history_news", "remove"]
