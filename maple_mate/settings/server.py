"""서버 설정 `mm:server:*` — 소식 채널 고르기 (ADR-0034 결정 14, #110).

메뉴는 채널에 공개된 환영 메시지에도 있어 누구나 누를 수 있다. 그래서 누를 때마다 서버 관리 권한과
채널을 확인하고, 답은 누른 사람만 본다.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from contextlib import suppress

import discord

from ..bot import cooldowns, status, texts
from ..dependencies import Deps
from ..news import service as news
from ..onboarding.start import _screen, _show, start_button

log = logging.getLogger(__name__)

NEWS_ID = "mm:server:news"

# 채널에 올리는 데 필요한 봇 권한과 디스코드의 한국어 이름. 소식은 그림 파일이라 파일 첨부까지 든다.
SEND_PERMISSIONS = {
    "view_channel": "채널 보기",
    "send_messages": "메시지 보내기",
    "embed_links": "링크 첨부",
    "attach_files": "파일 첨부",
}
_CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news]

_COOLDOWN = cooldowns.ComponentCooldown(2.0)


def missing_permissions(
    channel: discord.abc.GuildChannel,
    me: discord.Member,
    needed: Collection[str] = tuple(SEND_PERMISSIONS),
) -> list[str]:
    """그 채널에서 봇에게 부족한 권한의 이름."""
    granted = channel.permissions_for(me)
    return [SEND_PERMISSIONS[name] for name in needed if not getattr(granted, name)]


def news_select() -> discord.ui.ChannelSelect:
    """소식 채널을 고르는 메뉴. 어느 메시지에 붙여도 된다."""
    return discord.ui.ChannelSelect(
        custom_id=NEWS_ID,
        placeholder=texts.SERVER_NEWS_PICK,
        channel_types=_CHANNEL_TYPES,
    )


def _picked(interaction: discord.Interaction) -> discord.abc.GuildChannel | None:
    """고른 채널. 이 서버의 글 채널이나 공지 채널이 아니면 None."""
    try:
        (value,) = interaction.data["values"]
        channel = interaction.guild.get_channel(int(value))
    except ValueError:  # 하나가 아니거나 숫자가 아니다
        return None
    return channel if channel and channel.type in _CHANNEL_TYPES else None


async def _pick_news(deps: Deps, interaction: discord.Interaction) -> dict:
    """확인하고 저장한 뒤 보여 줄 화면."""
    retry_after = _COOLDOWN.retry_after(interaction)
    if retry_after is not None:
        return _screen(cooldowns.cooldown_embed(retry_after), [news_select()])
    if not interaction.permissions.manage_guild:
        return _screen(status.empty(texts.SERVER_MANAGER_ONLY), [start_button()])
    channel = _picked(interaction)
    if channel is None:
        return _screen(status.error(texts.SERVER_WRONG_CHANNEL), [news_select()])
    if missing := missing_permissions(channel, interaction.guild.me):
        text = texts.SERVER_NEED_PERMISSIONS.format(
            channel=channel.mention, missing=", ".join(missing)
        )
        return _screen(status.error(text), [news_select()])
    await news.enable_channel(deps.session_factory, interaction.guild.id, channel.id)
    text = texts.SERVER_NEWS_SAVED.format(channel=channel.mention)
    return _screen(status.empty(text), [start_button()])


async def handle_component(interaction: discord.Interaction) -> None:
    """서버 설정의 메뉴면 처리한다(그 외 컴포넌트는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id")
    if custom_id != NEWS_ID or interaction.guild is None:
        return
    try:
        screen = await _pick_news(interaction.client.deps, interaction)  # type: ignore[attr-defined]
    except Exception:
        log.exception("소식 채널을 저장하지 못함 (guild=%s)", interaction.guild_id)
        screen = _screen(status.error(texts.BROKEN), [news_select()])
    with suppress(discord.NotFound):  # 그 사이 본인이 메시지를 닫았다
        await _show(interaction, screen)
