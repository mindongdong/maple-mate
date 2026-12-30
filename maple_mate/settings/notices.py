"""화면 뒤에 본인에게만 한 장 더 보내는 안내. 종류마다 하루 한 번이다.

- `show_stops`: 보낼 수 없어 멈춘 소식과 알림(#131), 채널을 고르지 않아 올라가지 않는 소식(#273). `/비교` 의 답과
  참여한 뒤의 첫 카드 다음이다. 내 설정과 서버 설정, 스케줄러 홈은 그런 동안 늘 보여 준다.
- `show_next`: 방금 참여한 사람에게 스케줄러와 내 설정(#281).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import date, datetime

import discord

from ..bot import status, texts
from ..bot.embeds import Mate, make_embed
from ..dependencies import Deps
from ..news import service as news
from ..nexon.client import KST
from ..notification import service as notification
from ..notification.dm import resume_button
from ..onboarding.start import _button, _screen, settings_button
from ..scheduler import service as scheduler
from ..scheduler.commands import open_button
from .server import HOME_ID as SERVER_ID
from .server import news_select, quiet_button

log = logging.getLogger(__name__)

# (유저, 서버, 안내의 종류) → 알린 날. 서버와 상관없는 안내면 서버가 None 이다.
# 재시작으로 잊으면 그날 한 번 더 나온다.
_told: dict[tuple[int, int | None, str], date] = {}


async def show_stops(deps: Deps, interaction: discord.Interaction) -> bool:
    """소식이나 알림이 나가지 않으면 알린다. 화면을 다 보여 준 뒤에 부른다. 보낸 안내가 있으면 True."""
    sf, me, sent = deps.session_factory, interaction.user.id, False
    try:
        if interaction.permissions.manage_guild:
            sent = await _about_news(deps, interaction)
        if await notification.dm_stopped(sf, me):
            embed = status.error(texts.ALERT_STOPPED, mate=Mate.STUCK)
            sent |= await _tell(interaction, (me, None, "dm"), embed, [resume_button()])
    except Exception as exc:  # 이미 보여 준 화면은 그대로 둔다
        log.error("멈춘 이유를 알리지 못함: %s", type(exc).__name__)
    return sent


async def _about_news(deps: Deps, interaction: discord.Interaction) -> bool:
    """서버 관리 권한자에게 소식이 올라가지 않는 까닭과 채널 메뉴."""
    sf, me, guild_id = deps.session_factory, interaction.user.id, interaction.guild_id
    if await news.is_stopped(sf, guild_id):
        embed = status.error(texts.NEWS_STOPPED, mate=Mate.STUCK)
        pick = _button(texts.NEWS_PICK_CHANNEL, SERVER_ID)
        return await _tell(interaction, (me, guild_id, "stopped"), embed, [pick])
    # 옛 설정은 채널이 여럿일 수 있다. 한 곳에라도 올라가고 있으면 멈췄다고 하지 않는다
    if await news.needs_channel(sf, guild_id):
        if await news.enabled_channels(sf, guild_id):
            return False
        embed = status.error(texts.SERVER_PICK_AGAIN, mate=Mate.STUCK)
    elif await news.channel_unset(sf, guild_id):
        embed = status.empty(texts.SERVER_NEWS_UNSET, mate=Mate.HELLO)
    else:
        return False
    items = [news_select(), quiet_button()]
    return await _tell(interaction, (me, guild_id, "pick"), embed, items)


async def show_next(deps: Deps, interaction: discord.Interaction) -> None:
    """방금 참여한 사람이 다음에 할 수 있는 것. `show_stops` 가 보낸 것이 없을 때 부른다."""
    sf, me, guild_id = deps.session_factory, interaction.user.id, interaction.guild_id
    try:
        parts, buttons = [texts.NEXT_SETTINGS], [settings_button()]
        saved = await scheduler.get_subscription(sf, me)
        if saved is None or not saved.enabled:
            parts.insert(0, texts.NEXT_SCHEDULER)
            buttons.insert(0, open_button(texts.SCHEDULER_OPEN_IN_DM, primary=True))
        manager = interaction.permissions.manage_guild
        if not manager and await news.channel_unset(sf, guild_id):
            parts.insert(0, texts.NEXT_NO_CHANNEL)
        embed = make_embed(parts=parts, mate=Mate.CHEER)
        await _tell(interaction, (me, guild_id, "next"), embed, buttons)
    except Exception as exc:  # 비교 카드와 채널의 환영은 그대로 둔다
        log.error("참여 뒤의 안내를 보내지 못함: %s", type(exc).__name__)


async def _tell(
    interaction: discord.Interaction,
    key: tuple[int, int | None, str],
    embed: discord.Embed,
    items: Sequence[discord.ui.Item],
) -> bool:
    """본인에게만 보낸다. 오늘 이미 보냈으면 보내지 않고 False."""
    today = datetime.now(KST).date()
    for old in [told for told, day in _told.items() if day != today]:
        del _told[old]
    if key in _told:
        return False
    _told[key] = today  # 보내는 사이에 또 눌러도 한 장이다
    screen = _screen(embed, items)
    try:
        await interaction.followup.send(
            embed=screen["embed"], view=screen["view"], ephemeral=True
        )
    except Exception:
        _told.pop(key, None)
        raise
    return True
