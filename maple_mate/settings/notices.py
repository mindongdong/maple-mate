"""보낼 수 없어 멈춘 소식과 알림을 다음에 쓸 때 본인에게만 알린다 (#131).

내 설정과 서버 설정, 스케줄러 홈은 멈춰 있는 동안 늘 보여 준다. 여기는 `/비교` 의 답 뒤에 붙는 한 장이다.
"""

from __future__ import annotations

import logging
from datetime import date, datetime

import discord

from ..bot import status, texts
from ..bot.embeds import Mate
from ..dependencies import Deps
from ..news import service as news
from ..nexon.client import KST
from ..notification import service as notification
from ..notification.dm import resume_button
from ..onboarding.start import _button, _screen
from .server import HOME_ID as SERVER_ID

log = logging.getLogger(__name__)

# (유저, 서버) → 소식이 멈췄다고 알린 날, (유저, None) → 알림이 멈췄다고 알린 날.
# 재시작으로 잊으면 그날 한 번 더 나온다.
_told: dict[tuple[int, int | None], date] = {}


async def show_stops(deps: Deps, interaction: discord.Interaction) -> None:
    """멈춘 것이 있으면 알린다. 종류마다 하루 한 번. 화면을 다 보여 준 뒤에 부른다."""
    sf, me, guild_id = deps.session_factory, interaction.user.id, interaction.guild_id
    try:
        if interaction.permissions.manage_guild and await news.is_stopped(sf, guild_id):
            pick = _button(texts.NEWS_PICK_CHANNEL, SERVER_ID)
            await _tell(interaction, (me, guild_id), texts.NEWS_STOPPED, pick)
        if await notification.dm_stopped(sf, me):
            await _tell(interaction, (me, None), texts.ALERT_STOPPED, resume_button())
    except Exception as exc:  # 이미 보여 준 화면은 그대로 둔다
        log.error("멈춘 이유를 알리지 못함: %s", type(exc).__name__)


async def _tell(
    interaction: discord.Interaction,
    who: tuple[int, int | None],
    text: str,
    button: discord.ui.Button,
) -> None:
    today = datetime.now(KST).date()
    for old in [key for key, day in _told.items() if day != today]:
        del _told[old]
    if who in _told:
        return
    screen = _screen(status.error(text, mate=Mate.STUCK), [button])
    await interaction.followup.send(
        embed=screen["embed"], view=screen["view"], ephemeral=True
    )
    _told[who] = today
