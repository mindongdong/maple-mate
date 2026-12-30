"""초대 직후의 환영 메시지 (#110). 디스코드와 DB 는 가짜다."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.embeds import Mate
from maple_mate.guilds import cleanup
from maple_mate.metrics import service as metrics
from maple_mate.news import service
from maple_mate.onboarding.welcome import TUTORIAL_URL

from .test_settings_server import GUILD_ID, Channel, make_guild


@pytest.fixture
def news(monkeypatch) -> list[int]:
    """이 서버에서 소식을 올리는 채널 ID."""
    channels: list[int] = []

    async def enabled_channels(session_factory, guild_id=None):
        assert guild_id == GUILD_ID
        return [(guild_id, channel_id) for channel_id in channels]

    async def joined(bot, deps, guild_id):  # 서버 표시는 test_guild_cleanup.py 가 본다
        pass

    async def count(session_factory, item):  # 사용 지표는 test_metrics.py 가 본다
        pass

    monkeypatch.setattr(metrics, "count", count)
    monkeypatch.setattr(cleanup, "joined", joined)
    monkeypatch.setattr(service, "enabled_channels", enabled_channels)
    return channels


async def _join(guild) -> None:
    bot = MapleMateBot(deps=SimpleNamespace(session_factory="DB"), dev_guild_id=None)
    await bot.on_guild_join(guild)


def _refused():
    return discord.Forbidden(SimpleNamespace(status=403, reason=""), "")


# ── 메시지 ──────────────────────────────────────────────────────────────────


async def test_the_welcome_has_the_channel_menu_and_the_start_button(news):
    first, system = Channel(100), Channel(200)
    await _join(make_guild(first, system, system=system))
    assert not first.sent
    (message,) = system.sent
    assert set(message) == {"embed", "view"}  # 그림과 멘션이 없다
    embed = message["embed"]
    assert embed.title == "안녕하세요, 메이트예요"
    assert embed.thumbnail.url == Mate.HELLO.value
    assert embed.description == (
        "친구들의 메이플 소식을 챙겨 드릴게요. 궁금할 때는 `/비교`로 불러 주세요"
    )
    assert embed.footer.text == "소식 채널은 서버 관리 권한이 있는 분만 정할 수 있어요"

    menu, start, mine, scheduler, guide = message["view"].children
    assert menu.custom_id == "mm:server:news"
    assert (start.label, start.custom_id) == ("시작하기", "mm:start:open")
    assert start.style is discord.ButtonStyle.primary
    assert (mine.label, mine.custom_id) == ("내 설정", "mm:me:home")
    assert mine.style is discord.ButtonStyle.secondary
    assert scheduler.label == "DM에서 스케줄러 열기"
    assert scheduler.custom_id == "mm:sch:open"
    assert scheduler.style is discord.ButtonStyle.secondary
    assert (guide.label, guide.url) == ("사용법", TUTORIAL_URL)


# ── 올릴 채널 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("denied", ["view_channel", "send_messages", "embed_links"])
async def test_a_channel_the_bot_cannot_write_in_is_skipped(news, denied):
    system, top = Channel(200, denied), Channel(100, denied)
    second, third = Channel(101), Channel(102)
    await _join(make_guild(top, second, third, system=system))
    assert [c.tried for c in (system, top, second, third)] == [0, 0, 1, 0]


async def test_the_welcome_does_not_need_attach_files(news):
    channel = Channel(100, "attach_files")
    await _join(make_guild(channel))
    assert len(channel.sent) == 1


async def test_a_refused_message_goes_to_the_next_channel_up_to_three(news, caplog):
    system = Channel(200, fail=_refused())
    others = [Channel(100, fail=_refused()), Channel(101), Channel(102)]
    await _join(make_guild(*others, system, system=system))
    assert [c.tried for c in (system, *others)] == [1, 1, 1, 0]

    channels = [Channel(i, fail=_refused()) for i in range(5)]
    await _join(make_guild(*channels, system=channels[0]))
    assert [c.tried for c in channels] == [1, 1, 1, 0, 0]


async def test_nowhere_to_write_is_only_logged(news, caplog):
    caplog.set_level(logging.WARNING)
    await _join(make_guild(Channel(100, "send_messages")))
    await _join(make_guild())
    assert len(caplog.records) == 2
    assert str(GUILD_ID) in caplog.text


# ── 다시 초대 ───────────────────────────────────────────────────────────────


async def test_every_invite_is_welcomed_and_tells_the_kept_channel(news):
    channel = Channel(100)
    guild = make_guild(channel, Channel(300))
    await _join(guild)
    news.append(300)
    await _join(guild)
    before, after = (m["embed"].description.split("\n") for m in channel.sent)
    assert len(before) == 1
    assert after[1:] == ["지금은 <#300>에 소식을 올리고 있어요"]


@pytest.mark.parametrize("channel_id", [999, 300], ids=["없어짐", "쓸 수 없음"])
async def test_a_channel_without_news_is_not_mentioned(news, channel_id):
    news.append(channel_id)
    channel = Channel(100)
    await _join(make_guild(channel, Channel(300, "attach_files")))
    assert "\n" not in channel.sent[0]["embed"].description


async def test_the_welcome_is_posted_even_if_the_db_is_down(monkeypatch):
    async def enabled_channels(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(service, "enabled_channels", enabled_channels)
    channel = Channel(100)
    await _join(make_guild(channel))
    assert len(channel.sent) == 1
