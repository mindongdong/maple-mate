"""키 안내의 글과 버튼 (#109). 문구와 버튼은 시안 `docs/mockups/dm-scheduler/arrivals.png` 4·5번이다."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import core, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.embeds import Mate
from maple_mate.bot.tokens import COLOR
from maple_mate.onboarding import key_notice
from maple_mate.registration import key_state

ME = 9


class Bot:
    """DM 을 받는 가짜 봇. blocked 의 유저에게는 보낼 수 없다."""

    def __init__(self, *blocked: int) -> None:
        self.blocked = blocked
        self.guilds = ["서버"]  # 함께 있는 서버
        self.dms: list[tuple[int, dict]] = []
        self.knocks: list[int] = []  # 보내 본 유저. 막힌 사람도 든다

    def get_user(self, user_id):
        async def send(**kwargs):
            self.knocks.append(user_id)
            if user_id in self.blocked:
                response = SimpleNamespace(status=403, reason="x")
                raise discord.Forbidden(response, {"code": 50007, "message": "x"})
            self.dms.append((user_id, kwargs))

        return SimpleNamespace(send=send, mutual_guilds=self.guilds)


def buttons(message: dict) -> list[tuple]:
    return [(b.label, b.custom_id or b.url, b.style) for b in message["view"].children]


async def test_the_dead_key_dm():
    bot = Bot()
    assert await key_notice.send_dead_key(bot, ME)
    [(user_id, message)] = bot.dms
    embed = message["embed"]
    assert user_id == ME and embed.color == discord.Color.red()
    assert embed.title == "API 키가 더는 동작하지 않아요"
    assert embed.description == (
        "새 키를 넣으면 설정과 참여가 그대로 돌아와요\n그동안 스케줄러 알림은 쉬어요"
    )
    assert embed.thumbnail.url == Mate.STUCK.value
    guide = "https://maplemate.site/getting-started#api-key"
    assert buttons(message) == [
        ("키 다시 등록", "mm:start:key", discord.ButtonStyle.primary),
        ("키 발급 방법", guide, discord.ButtonStyle.link),
    ]


async def test_a_blocked_dm_is_not_an_error():
    assert await key_notice.send_dead_key(Bot(ME), ME) is False


def test_the_screen_says_what_product_md_says():
    embed = key_notice.dead_key()
    assert embed.title == "API 키가 더는 동작하지 않아요"
    assert embed.description == "새 키를 넣으면 설정과 참여가 그대로 돌아와요"


async def test_the_bot_tells_when_a_key_dies(monkeypatch):
    """봇이 켜질 때 DM 보내는 함수를 건다."""

    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(key_state, "on_dead", None)
    monkeypatch.setattr(core.emojis, "sync", nothing)
    monkeypatch.setattr(core, "start_scheduler", lambda *args: None)
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    monkeypatch.setattr(bot.tree, "sync", nothing)
    friends = Bot()
    monkeypatch.setattr(bot, "get_user", friends.get_user)
    await bot.setup_hook()
    await key_state.on_dead(ME)
    [(user_id, message)] = friends.dms
    assert user_id == ME and message["embed"].title == texts.KEY_DEAD_TITLE


# ── 하나로 모은 키 ──────────────────────────────────────────────────────────


class Click:
    def __init__(self, guild_id=1, error=None) -> None:
        self.guild_id = guild_id
        self.user = SimpleNamespace(id=ME)
        self.sent: list[dict] = []

        async def send(**kwargs):
            if error:
                raise error
            self.sent.append(kwargs)

        self.followup = SimpleNamespace(send=send)


@pytest.fixture
def untold(monkeypatch):
    """아직 알리지 않은 유저들. 진짜 함수는 `tests/db/test_key_state.py` 가 본다."""
    users = {ME}

    async def tell_merge(session_factory, user_id, send):
        if user_id in users and await send():
            users.discard(user_id)

    monkeypatch.setattr(key_state, "tell_merge", tell_merge)
    return users


@pytest.mark.parametrize(
    ("guild_id", "label"), [(None, "스케줄러 열기"), (1, "DM에서 스케줄러 열기")]
)
async def test_the_merge_notice(untold, guild_id, label):
    click = Click(guild_id)
    deps = SimpleNamespace(session_factory=None)
    for _ in range(2):
        await key_notice.show_merge_notice(deps, click)
    [message] = click.sent
    embed = message["embed"]
    assert message["ephemeral"] is True
    assert embed.color == discord.Color.from_rgb(*COLOR["neutral"])
    assert embed.title == "API 키를 하나로 모았어요"
    assert embed.description == (
        "서버마다 다르던 키 중 하나를 골랐어요\n"
        "원하던 키가 아니면 API 키에서 바꿔 주세요\n"
        "다른 계정의 강화 이력과 스케줄러 알림은 더 볼 수 없어요"
    )
    gray = discord.ButtonStyle.secondary
    assert buttons(message) == [
        (label, "mm:sch:open", gray),
        ("API 키", "mm:sch:open:key", gray),
    ]


async def test_a_merge_notice_that_fails_leaves_the_screen(untold, caplog):
    caplog.set_level(logging.DEBUG)
    click = Click(error=RuntimeError("원문"))
    await key_notice.show_merge_notice(SimpleNamespace(session_factory=None), click)
    assert untold == {ME} and "원문" not in caplog.text
