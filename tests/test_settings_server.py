"""서버 설정 `mm:server:*` — 소식 채널 고르기(#110)와 서버 설정 칸(#111). 디스코드와 DB 는 가짜다."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.embeds import Mate
from maple_mate.news import newcomer, service
from maple_mate.notification import service as notification
from maple_mate.settings import server

GUILD_ID = 9
NEWS = "mm:server:news"
_CLOCK = 1_000_000.0  # 0 은 Cooldown 이 지금 시각으로 바꿔 쓴다
_NEEDED = {
    "view_channel": "채널 보기",
    "send_messages": "메시지 보내기",
    "embed_links": "링크 첨부",
    "attach_files": "파일 첨부",
}


class Channel:
    """가짜 채널. denied = 봇에게 없는 권한, fail = 보낼 때 나는 오류."""

    def __init__(self, id, *denied, type=discord.ChannelType.text, fail=None):
        self.id, self.type, self.fail = id, type, fail
        self.mention = f"<#{id}>"
        self.denied = denied
        self.tried = 0
        self.sent: list[dict] = []

    def permissions_for(self, member):
        assert member == "메이트"
        granted = discord.Permissions.all()
        granted.update(**dict.fromkeys(self.denied, False))
        return granted

    async def send(self, **kwargs):
        self.tried += 1
        if self.fail:
            raise self.fail
        self.sent.append(kwargs)


def make_guild(*channels, system=None):
    everything = {c.id: c for c in (*channels, *([system] if system else []))}
    return SimpleNamespace(
        id=GUILD_ID,
        me="메이트",
        system_channel=system,
        text_channels=list(channels),
        get_channel=everything.get,
    )


class Pick:
    """소식 채널 메뉴에서 고른 가짜 Interaction. log = 디스코드로 나간 답."""

    def __init__(
        self,
        guild,
        *values,
        manager=True,
        ephemeral=False,
        at=0.0,
        user_id=1,
        custom_id=NEWS,
        fail=None,
    ):
        self.log: list[tuple[str, dict]] = []
        self.guild, self.guild_id = guild, guild and guild.id
        self.user = SimpleNamespace(id=user_id)
        self.permissions = discord.Permissions(manage_guild=manager)
        self.type = discord.InteractionType.component
        self.data = {"custom_id": custom_id, "values": list(values)}
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
        self.client = SimpleNamespace(deps=SimpleNamespace(session_factory="DB"))
        self.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=ephemeral))
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.log),
            send_message=self._first("send", fail),
            edit_message=self._first("change", fail),
        )

    def _first(self, name, fail):
        async def call(**kwargs):
            assert not self.log, "첫 답은 한 번뿐이다"
            if fail:
                raise fail
            self.log.append((name, kwargs))

        return call

    @property
    def answer(self) -> tuple[str, str, list[str]]:
        """(보낸 방법, 글, 버튼과 메뉴의 custom_id)."""
        ((how, message),) = self.log
        ids = [item.custom_id for item in message["view"].children]
        return how, message["embed"].description, ids


@pytest.fixture(autouse=True)
def fresh_cooldown():
    for cooldown in server._COOLDOWNS.values():
        cooldown._buckets.clear()


@pytest.fixture(autouse=True)
def opened(monkeypatch) -> list[list[str]]:
    """채널의 첫 글(#286)을 부른 때까지 누른 사람에게 간 답. 글은 `test_news_newcomer.py` 가 본다."""
    calls: list[list[str]] = []

    async def open_channel(deps, interaction):
        calls.append([name for name, _ in interaction.log])

    monkeypatch.setattr(newcomer, "open_channel", open_channel)
    return calls


@pytest.fixture
def saved(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []

    async def enabled_channels(session_factory, guild_id):
        return [call[1:] for call in calls]

    async def enable_channel(session_factory, guild_id, channel_id):
        calls.append((session_factory, guild_id, channel_id))

    monkeypatch.setattr(service, "enabled_channels", enabled_channels)
    monkeypatch.setattr(service, "enable_channel", enable_channel)
    return calls


async def _pick(*args, **kwargs) -> Pick:
    interaction = Pick(*args, **kwargs)
    await server.handle_component(interaction)
    return interaction


# ── 저장 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "type", [discord.ChannelType.text, discord.ChannelType.news], ids=["글", "공지"]
)
async def test_a_manager_picks_the_news_channel(saved, type):
    clicked = await _pick(make_guild(Channel(100), Channel(200, type=type)), "200")
    assert saved == [("DB", GUILD_ID, 200)]
    how, text, ids = clicked.answer
    assert (how, text) == ("send", "이제 <#200>에 소식을 올려요")
    assert ids == ["mm:start:open"]
    assert clicked.log[0][1]["ephemeral"] is True  # 공개된 환영 메시지는 그대로 둔다


# ── 권한 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("number", [10**17, 1200000000000000500, 2**64 - 1])
async def test_an_id_of_any_length_is_picked(saved, number):
    await _pick(make_guild(Channel(number), Channel(100)), str(number))
    assert saved == [("DB", GUILD_ID, number)]


async def test_only_managers_can_pick(saved):
    clicked = await _pick(make_guild(Channel(100)), "100", manager=False)
    how, text, ids = clicked.answer
    assert not saved
    assert how == "send" and clicked.log[0][1]["ephemeral"] is True
    assert text == "서버 설정은 서버 관리 권한이 있는 사람만 바꿀 수 있어요"
    assert ids == ["mm:start:open"]


@pytest.mark.parametrize(("name", "label"), _NEEDED.items())
async def test_the_missing_permission_is_named_and_nothing_is_saved(saved, name, label):
    clicked = await _pick(make_guild(Channel(100, name)), "100")
    _, text, ids = clicked.answer
    assert not saved
    assert text == (
        f"<#100>에서 메이트에게 권한이 더 필요해요: {label}\n"
        "권한을 추가한 뒤 다시 골라 주세요"
    )
    assert ids == [NEWS]
    assert clicked.log[-1][1]["embed"].thumbnail.url == Mate.STUCK.value


async def test_all_missing_permissions_are_named_together(saved):
    channel = Channel(100, "attach_files", "send_messages")
    _, text, _ = (await _pick(make_guild(channel), "100")).answer
    assert ": 메시지 보내기, 파일 첨부\n" in text


# ── 입력 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "values",
    [("가나다",), ("²",), ("9" * 5000,), ("777",), ("300",), ("100", "200"), ()],
    ids=["글자", "숫자 아님", "너무 김", "다른 서버", "음성", "둘", "없음"],
)
async def test_a_wrong_channel_is_not_saved(saved, values):
    voice = Channel(300, type=discord.ChannelType.voice)
    guild = make_guild(Channel(100), Channel(200), voice)
    _, text, ids = (await _pick(guild, *values)).answer
    assert not saved
    assert text == "이 채널에는 소식을 올릴 수 없어요. 글 채널을 골라 주세요"
    assert ids == [NEWS]


async def test_a_click_in_a_dm_is_ignored(saved):
    clicked = await _pick(None, "100")
    assert not clicked.log and not saved


@pytest.mark.parametrize(
    "custom_id",
    ["mm:server", "mm:server:news:1", "mm:server:graph", "mm:server:graph:x", "mm:me"],
)
async def test_other_buttons_are_left_alone(saved, custom_id):
    clicked = await _pick(make_guild(Channel(100)), "100", custom_id=custom_id)
    assert not clicked.log and not saved


async def test_a_server_without_the_bot_is_left_alone(saved):
    """유저 설치로 부른 서버도 `interaction.guild` 가 있다."""
    clicked = Pick(make_guild(Channel(100)), "100")
    clicked.is_user_integration = lambda: True
    clicked.is_guild_integration = lambda: False
    await server.handle_component(clicked)
    assert not clicked.log and not saved


# ── 간격과 오류 ─────────────────────────────────────────────────────────────


async def test_two_seconds_between_picks(saved):
    guild = make_guild(Channel(100))
    await _pick(guild, "100")
    soon = await _pick(guild, "100", at=1.0)
    assert len(saved) == 1
    assert "잠시 뒤에 다시 눌러 주세요" in soon.answer[1]
    assert soon.answer[2] == [NEWS]
    await _pick(guild, "100", at=1.0, user_id=2)
    await _pick(guild, "100", at=2.5)
    assert len(saved) == 3


async def test_a_failed_save_can_be_tried_again(saved, monkeypatch):
    async def enable_channel(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(service, "enable_channel", enable_channel)
    clicked = await _pick(make_guild(Channel(100)), "100")
    assert clicked.answer[1:] == (texts.BROKEN, [NEWS])


async def test_a_closed_message_is_not_an_error(saved, caplog):
    gone = discord.NotFound(SimpleNamespace(status=404, reason=""), "")
    clicked = await _pick(make_guild(Channel(100)), "100", fail=gone)
    assert not clicked.log
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


# ── 메뉴와 연결 ─────────────────────────────────────────────────────────────


def test_the_menu_offers_only_text_and_announcement_channels():
    menu = server.news_select()
    assert menu.custom_id == NEWS
    assert menu.placeholder == "소식을 올릴 채널 고르기"
    assert set(menu.channel_types) == {
        discord.ChannelType.text,
        discord.ChannelType.news,
    }
    assert (menu.min_values, menu.max_values) == (1, 1)


async def test_the_bot_routes_the_menu_here(saved):
    clicked = Pick(make_guild(Channel(100)), "100")
    bot = MapleMateBot(deps=clicked.client.deps, dev_guild_id=None)
    await bot.on_interaction(clicked)
    assert saved == [("DB", GUILD_ID, 100)]


# ── 서버 설정 칸 (#111) ─────────────────────────────────────────────────────

HOME, NOTICE, SUNDAY = "mm:server:home", "mm:server:notice", "mm:server:sunday"
GRAPH = "mm:server:graph"


@pytest.fixture
def places(monkeypatch) -> dict[str, list[int]]:
    """종류 → 켜진 채널. `stopped` 가 있으면 참여자만 보던 방식으로, `closed` 가 있으면
    글을 쓸 수 없어 멈춘 서버다. `quiet` 가 있으면 주간 경험치 그래프를 껐다."""
    places: dict[str, list[int]] = {"news": [100], "notice": [], "sunday": []}

    async def enabled_channels(sf, guild_id):
        return [(guild_id, channel) for channel in places["news"] or ()]

    async def needs_channel(sf, guild_id):
        return "stopped" in places

    async def is_stopped(sf, guild_id):
        return "closed" in places

    async def enable_channel(sf, guild_id, channel_id):
        assert guild_id == GUILD_ID
        places.pop("closed", None)
        places["news"] = [channel_id]

    async def disable_channel(sf, guild_id, channel_id=None):
        assert (guild_id, channel_id) == (GUILD_ID, None)
        places["news"] = []

    async def alert_channels(sf, guild_id, kind):
        return places[kind]

    async def set_alert_channel(sf, guild_id, kind, channel_id):
        assert guild_id == GUILD_ID
        places[kind] = [channel_id] if channel_id else []

    async def graph_state(sf, guild_id):
        assert guild_id == GUILD_ID
        return "quiet" not in places, None

    async def set_graph(sf, guild_id, on):
        assert guild_id == GUILD_ID
        places.pop("quiet", None)
        if not on:
            places["quiet"] = []

    for fake in (
        enabled_channels,
        graph_state,
        set_graph,
        needs_channel,
        is_stopped,
        enable_channel,
        disable_channel,
    ):
        monkeypatch.setattr(service, fake.__name__, fake)
    for fake in (alert_channels, set_alert_channel):
        monkeypatch.setattr(notification, fake.__name__, fake)
    return places


def _chosen(clicked: Pick) -> dict[str, list[int]]:
    """메뉴마다 미리 골라 둔 채널."""
    return {
        item.custom_id: [value.id for value in item.default_values]
        for item in clicked.log[0][1]["view"].children
        if isinstance(item, discord.ui.ChannelSelect)
    }


async def test_the_panel_shows_each_kind_and_its_channel(places):
    places["notice"] = [200]
    guild = make_guild(Channel(100), Channel(200))
    clicked = await _pick(guild, custom_id=HOME, ephemeral=True)
    how, text, ids = clicked.answer
    assert how == "change" and ids == [
        *(NEWS, NOTICE, SUNDAY),
        *(f"{GRAPH}:off", "mm:me:home"),
    ]
    assert clicked.log[0][1]["embed"].title == "채널에 올릴 소식"
    assert text == (
        "채널을 비우면 보내지 않아요\n\n"
        "**서버 소식**　<#100>\n**공지**　<#200>\n**썬데이**　고르지 않음"
    )
    assert _chosen(clicked) == {NEWS: [100], NOTICE: [200], SUNDAY: []}
    menus = clicked.log[0][1]["view"].children[:3]
    assert [m.placeholder for m in menus] == [
        "서버 소식 채널",
        "공지 채널",
        "썬데이 채널",
    ]
    assert {(m.min_values, m.max_values) for m in menus} == {(0, 1)}


def _graph(clicked: Pick) -> tuple[str, str, discord.ButtonStyle]:
    """주간 경험치 그래프 버튼의 (글, custom_id, 색)."""
    ((_, message),) = clicked.log
    [button] = [i for i in message["view"].children if i.custom_id.startswith(GRAPH)]
    return button.label, button.custom_id, button.style


async def test_the_weekly_graph_is_on_until_a_manager_turns_it_off(places):
    guild = make_guild(Channel(100))
    on = ("주간 경험치 그래프 켜짐", f"{GRAPH}:off", discord.ButtonStyle.success)
    off = ("주간 경험치 그래프 꺼짐", f"{GRAPH}:on", discord.ButtonStyle.secondary)
    opened = await _pick(guild, custom_id=HOME, ephemeral=True)
    assert _graph(opened) == on
    # 적힌 값이 된다. 두 번 눌러도 같다
    for button, shown in ((on[1], off), (on[1], off), (off[1], on)):
        clicked = await _pick(guild, custom_id=button, ephemeral=True)
        assert clicked.answer[0] == "change" and _graph(clicked) == shown
    assert places["news"] == [100]


async def test_every_old_channel_is_shown_and_none_is_preselected(places):
    """여러 곳에 켠 옛 설정, 스레드, 지워진 채널은 메뉴에 미리 고를 수 없다."""
    places |= {"news": [555], "notice": [100, 200], "stopped": []}
    guild = make_guild(Channel(100), Channel(200))
    clicked = await _pick(guild, custom_id=HOME, ephemeral=True)
    assert "**공지**　<#100>, <#200>" in clicked.answer[1]
    assert "<#555>" in clicked.answer[1]
    assert texts.SERVER_PICK_AGAIN in clicked.answer[1]
    assert _chosen(clicked) == {NEWS: [], NOTICE: [], SUNDAY: []}


@pytest.mark.parametrize("kind", ["news", "notice", "sunday"])
async def test_a_manager_changes_one_kind_and_stays_in_the_panel(places, kind):
    places |= {"notice": [100, 300], "sunday": [100]}
    before = dict(places)
    guild = make_guild(Channel(100), Channel(200))
    menu = f"mm:server:{kind}"
    clicked = await _pick(guild, "200", custom_id=menu, ephemeral=True)
    assert places == before | {kind: [200]}
    assert _chosen(clicked)[menu] == [200] and clicked.answer[0] == "change"
    await _pick(guild, custom_id=menu, ephemeral=True, at=3)
    assert places == before | {kind: []}


@pytest.mark.parametrize(
    "custom_id",
    [HOME, NEWS, NOTICE, SUNDAY, f"{GRAPH}:on", f"{GRAPH}:off", "mm:server:quiet"],
)
@pytest.mark.parametrize("values", [("200",), ()], ids=["고름", "비움"])
async def test_the_panel_is_for_managers_only(places, custom_id, values):
    before = dict(places)
    clicked = await _pick(
        make_guild(Channel(100), Channel(200)),
        *values,
        custom_id=custom_id,
        manager=False,
        ephemeral=True,
    )
    assert places == before
    _, text, ids = clicked.answer
    assert text == "서버 설정은 서버 관리 권한이 있는 사람만 바꿀 수 있어요"
    assert ids == ["mm:me:home"]


@pytest.mark.parametrize("custom_id", [NEWS, NOTICE, SUNDAY])
@pytest.mark.parametrize(
    ("value", "reason"), [("100", "링크 첨부"), ("777", "글 채널을 골라")]
)
async def test_a_refused_channel_can_be_picked_again(places, custom_id, value, reason):
    before = dict(places)
    guild = make_guild(Channel(100, "embed_links"))
    clicked = await _pick(guild, value, custom_id=custom_id, ephemeral=True)
    assert places == before
    assert reason in clicked.answer[1] and clicked.answer[2] == [custom_id, HOME]


# ── 소식 없이 쓰기와 채널의 첫 글 (#273, #286) ──────────────────────────────

QUIET = "mm:server:quiet"


@pytest.mark.parametrize("before", [None, "stopped", "closed"])
async def test_a_manager_can_go_without_the_news(places, opened, before):
    """채널을 고르지 않은 서버, 참여자만 보던 서버, 글을 쓸 수 없어 멈춘 서버."""
    places["news"] = None  # 끄면 빈 목록이 된다
    if before:
        places[before] = []
    clicked = await _pick(make_guild(), custom_id=QUIET, ephemeral=True)
    assert clicked.answer == (
        "change",
        "소식은 올리지 않을게요. 서버 설정에서 언제든 켤 수 있어요",
        [HOME],
    )
    [button] = clicked.log[0][1]["view"].children
    assert button.label == "서버 설정"
    assert places["news"] == [] and opened == []


async def test_a_late_quiet_does_not_turn_off_a_channel_picked_since(places, opened):
    """안내를 받은 뒤 다른 관리자가 채널을 골랐다. 끄지 않고 지금 설정을 보여 준다 (#348)."""
    guild = make_guild(Channel(100))
    clicked = await _pick(guild, custom_id=QUIET, ephemeral=True)
    assert places["news"] == [100] and opened == []
    shown = await _pick(guild, custom_id=HOME, ephemeral=True)
    assert clicked.answer == shown.answer and _chosen(clicked)[NEWS] == [100]


@pytest.mark.parametrize("ephemeral", [True, False], ids=["안내", "환영 메시지"])
async def test_the_first_post_follows_the_answer(places, opened, ephemeral):
    places |= {"news": [], "closed": []}  # 멈췄던 서버도 켜진 채널이 없던 서버다
    guild = make_guild(Channel(100), Channel(200))
    clicked = await _pick(guild, "100", custom_id=NEWS, ephemeral=ephemeral)
    assert places["news"] == [100] and len(clicked.log) == 1
    assert opened == [["change" if ephemeral else "send"]]
    await _pick(guild, "200", custom_id=NEWS, ephemeral=ephemeral, at=3)  # 채널만 바꿈
    assert places["news"] == [200] and len(opened) == 1


async def test_only_the_news_channel_has_a_first_post(places, opened):
    places["news"] = []
    guild = make_guild(Channel(100))
    for menu in (NOTICE, SUNDAY):
        await _pick(guild, "100", custom_id=menu, ephemeral=True)
    await _pick(guild, "100", custom_id=NEWS, ephemeral=True, manager=False)
    assert places["news"] == [] and opened == []


async def test_three_menus_can_be_picked_in_a_row(places):
    guild = make_guild(Channel(200))
    for menu in (NEWS, NOTICE, SUNDAY):
        await _pick(guild, "200", custom_id=menu, ephemeral=True)
    assert places == {"news": [200], "notice": [200], "sunday": [200]}
    soon = await _pick(guild, custom_id=SUNDAY, ephemeral=True, at=1.0)
    assert "잠시 뒤에 다시 눌러 주세요" in soon.answer[1] and places["sunday"] == [200]


async def test_the_panel_can_be_opened_again_after_a_failure(places, monkeypatch):
    async def broken(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(notification, "set_alert_channel", broken)
    guild = make_guild(Channel(200))
    clicked = await _pick(guild, "200", custom_id=NOTICE, ephemeral=True)
    assert clicked.answer[1:] == (texts.BROKEN, [HOME])
