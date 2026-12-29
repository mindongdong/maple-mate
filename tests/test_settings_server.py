"""서버 설정의 소식 채널 고르기 `mm:server:news` (#110). 디스코드와 DB 는 가짜다."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.news import service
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
    server._COOLDOWN._buckets.clear()


@pytest.fixture
def saved(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []

    async def enable_channel(session_factory, guild_id, channel_id):
        calls.append((session_factory, guild_id, channel_id))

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


async def test_picking_again_in_my_notice_changes_it(saved):
    clicked = await _pick(make_guild(Channel(100)), "100", ephemeral=True)
    assert saved and clicked.answer[0] == "change"


# ── 권한 ────────────────────────────────────────────────────────────────────


async def test_only_managers_can_pick(saved):
    clicked = await _pick(make_guild(Channel(100)), "100", manager=False)
    how, text, ids = clicked.answer
    assert not saved
    assert how == "send" and clicked.log[0][1]["ephemeral"] is True
    assert text == "소식 채널은 서버 관리 권한이 있는 사람만 바꿀 수 있어요"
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


@pytest.mark.parametrize("custom_id", ["mm:server:home", "mm:server:news:1", "mm:me"])
async def test_other_buttons_are_left_alone(saved, custom_id):
    clicked = await _pick(make_guild(Channel(100)), "100", custom_id=custom_id)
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


async def test_a_failed_save_can_be_tried_again(monkeypatch):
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
