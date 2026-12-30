"""정기 알림(스케줄러·공지·썬데이) DM — 보내고, 막히면 멈추고, 다시 켠다 (#131).

멈춤은 유저에 하나다(`user_dm_block`). 켜 둔 알림과 시각은 그대로 두고 대상 조회에서만 빠진다.
함께 있는 서버가 없어 못 보낸 사람은 멈추지 않고 표시만 남겨 다음에 열 때 알린다(#283).
"""

from __future__ import annotations

import logging

import discord

from ..bot import cooldowns, status, texts
from ..bot.dm import Delivery, deliver, shares_server
from ..bot.embeds import Mate
from . import service
from .service import SessionFactory

log = logging.getLogger(__name__)

RESUME_ID = "mm:me:alert:resume"  # 서버의 내 설정과 봇 DM 이 같은 버튼을 쓴다
RESUME_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


def resume_button() -> discord.ui.Button:
    style = discord.ButtonStyle.primary
    return discord.ui.Button(label=texts.ALERT_RESUME, custom_id=RESUME_ID, style=style)


def invite_button(bot: discord.Client) -> discord.ui.Button:
    """봇을 서버에 넣는 링크. 사이트의 `서버에 초대하기` 와 같은 권한만 요청한다."""
    from ..settings.server import SEND_PERMISSIONS  # 순환 import 회피

    url = discord.utils.oauth_url(
        bot.application_id,
        permissions=discord.Permissions(**dict.fromkeys(SEND_PERMISSIONS, True)),
        scopes=("bot", "applications.commands"),
    )
    return discord.ui.Button(label=texts.ALERT_INVITE, url=url)


async def is_apart(
    bot: discord.Client, session_factory: SessionFactory, user_id: int
) -> bool:
    """정기 알림을 보내지 못했고 지금도 함께 있는 서버가 없는지. 서버가 없는 사람만 DB 를 읽는다."""
    return not shares_server(bot, user_id) and await service.was_apart(
        session_factory, user_id
    )


async def send_alert(
    bot: discord.Client, session_factory: SessionFactory, user_id: int, **send_kwargs
) -> bool:
    """정기 알림 한 건. 보냈으면 True. 본인이 DM 을 막았으면 다음부터 보내지 않는다.

    함께 있는 서버가 없는 사람은 표시만 하고 다음에도 보내 본다. 봇을 내보냈다 다시 부르거나 다른 토큰의
    봇이 같은 DB 에 붙은 사이에 모두의 알림이 꺼지지 않게 한다. 보내면 표시를 지운다.
    """
    delivery = await deliver(bot, user_id, **send_kwargs)
    try:
        if delivery is Delivery.BLOCKED:
            await service.block_dm(session_factory, user_id)
        elif delivery is Delivery.APART:
            await service.mark_apart(session_factory, user_id)
        elif delivery is Delivery.SENT:
            await service.clear_apart(session_factory, user_id)
    except Exception as exc:  # 못 적으면 다음 알림 때 다시 안다
        log.warning(
            "알림의 결과를 적지 못함 (user=%s): %s", user_id, type(exc).__name__
        )
    return delivery is Delivery.SENT


async def resume(
    bot: discord.Client, session_factory: SessionFactory, user_id: int
) -> Delivery:
    """확인 DM 을 보내 보고, 가면 멈춤을 푼다. 지난 알림은 다시 보내지 않는다."""
    from ..scheduler.commands import open_button  # 순환 import 회피

    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(open_button())
    embed = status.empty(texts.ALERT_RESUMED)
    delivery = await deliver(bot, user_id, embed=embed, view=view)
    if delivery is Delivery.SENT:
        await service.unblock_dm(session_factory, user_id)
        await service.clear_apart(session_factory, user_id)
    return delivery


def resume_answer(delivery: Delivery) -> discord.Embed:
    """`알림 다시 켜기` 를 누른 사람에게 하는 말."""
    if delivery is Delivery.SENT:
        return status.empty(texts.ALERT_RESUMED)
    if delivery is Delivery.BLOCKED:
        return dm_failed()
    if delivery is Delivery.APART:
        return status.error(texts.ALERT_APART, mate=Mate.STUCK)
    return status.error(texts.BROKEN)


def dm_failed() -> discord.Embed:
    """DM 을 보낼 수 없는 까닭과 푸는 방법."""
    embed = status.error(texts.SCHEDULER_DM_FAILED, mate=Mate.STUCK)
    embed.title = texts.SCHEDULER_DM_FAILED_TITLE
    return embed
