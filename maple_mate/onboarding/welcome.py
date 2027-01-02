"""봇이 서버에 들어오면 채널에 올리는 환영 메시지 (ADR-0034 결정 14, #110).

환영한 서버는 저장하지 않는다. 다시 초대되면 다시 올리고, 전에 고른 소식 채널은 그대로 쓴다.
"""

from __future__ import annotations

import logging

import discord

from ..bot import texts
from ..bot.embeds import Mate, make_embed
from ..dependencies import Deps
from ..news import service as news
from ..scheduler.commands import open_button
from ..settings.server import missing_permissions, news_select
from .start import settings_button, start_button

log = logging.getLogger(__name__)

TUTORIAL_URL = "https://maplemate.site/getting-started"
_NEEDED = ("view_channel", "send_messages", "embed_links")
_MAX_TRIES = 3
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


def _places(guild: discord.Guild) -> list[discord.TextChannel]:
    """올려 볼 채널 — 시스템 채널, 그다음 위에서부터 글 채널. 쓸 수 없는 곳은 뺀다."""
    channels = [guild.system_channel] if guild.system_channel else []
    channels += [c for c in guild.text_channels if c not in channels]
    return [c for c in channels if not missing_permissions(c, guild.me, _NEEDED)]


async def _news_channels(deps: Deps, guild: discord.Guild) -> list[str]:
    """전에 골라 지금도 소식이 올라가는 채널의 멘션."""
    try:
        rows = await news.enabled_channels(deps.session_factory, guild.id)
    except Exception:  # 이 줄이 없어도 환영은 한다
        log.exception("환영 메시지의 소식 채널을 읽지 못함 (guild=%s)", guild.id)
        return []
    channels = [guild.get_channel(channel_id) for _, channel_id in rows]
    return [c.mention for c in channels if c and not missing_permissions(c, guild.me)]


def _message(news_channels: list[str]) -> dict:
    text = texts.WELCOME
    if news_channels:
        kept = texts.WELCOME_NEWS_CHANNEL.format(channel=", ".join(news_channels))
        text = f"{text}\n{kept}"
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(news_select())
    view.add_item(start_button())
    view.add_item(settings_button())
    scheduler = open_button(texts.SCHEDULER_OPEN_IN_DM)
    scheduler.row = 2  # 메뉴와 앞의 두 버튼 다음 줄
    view.add_item(scheduler)
    view.add_item(discord.ui.Button(label=texts.WELCOME_GUIDE, url=TUTORIAL_URL, row=2))
    embed = make_embed(
        texts.WELCOME_TITLE, text, footer=texts.WELCOME_MANAGER_ONLY, mate=Mate.HELLO
    )
    return {"embed": embed, "view": view}


async def post(deps: Deps, guild: discord.Guild) -> None:
    """환영 메시지를 한 곳에 올린다. 올릴 곳이 없으면 로그만 남긴다."""
    message = _message(await _news_channels(deps, guild))
    for channel in _places(guild)[:_MAX_TRIES]:
        try:
            await channel.send(**message)
            return
        except discord.HTTPException as exc:
            log.debug("환영 메시지가 거절됨 (guild=%s): %s", guild.id, exc)
    log.warning("환영 메시지를 올리지 못함 (guild=%s)", guild.id)
