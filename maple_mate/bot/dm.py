"""개인 DM 발송 공통 헬퍼 — 정기 알림(스케줄러·공지·썬데이)과 키 안내가 공유 (ADR-0017).

유저 해석(캐시 get_user → fetch 폴백)과 DM 발송을 한 곳에 둔다. 발송 인자는 `**send_kwargs`
로 그대로 `user.send` 에 넘겨 embed/embeds/files 를 자유롭게 보낸다. 실패는 앱로그만 남기고 잡 전체를
멈추지 않는다. 받지 않는 사람과 일시 장애를 갈라 돌려준다(#131).
"""

from __future__ import annotations

import logging
from enum import Enum, auto

import aiohttp
import discord

log = logging.getLogger(__name__)

# 디스코드 오류 코드. 같은 403 이라도 봇 쪽의 제한(너무 빠름, 스팸 표시)은 받는 사람의 일이 아니다.
_CANNOT_SEND = 50007  # 이 유저에게 보낼 수 없음
_NO_MUTUAL_GUILD = 50278  # 함께 있는 서버가 없음
# 시간 초과(TimeoutError)는 OSError 다
_TROUBLE = (discord.HTTPException, aiohttp.ClientError, OSError)


class Delivery(Enum):
    SENT = auto()
    BLOCKED = auto()  # 본인이 풀기 전에는 다시 보내도 같다
    APART = (
        auto()
    )  # 봇과 함께 있는 서버가 없다. 봇이 돌아오거나 제 토큰으로 뜨면 다시 간다
    FAILED = auto()  # 일시 장애나 알 수 없는 오류


async def fetch_user(bot: discord.Client, user_id: int) -> discord.User | None:
    """DM 대상 유저 해석: 캐시(get_user) → fetch 폴백. 실패는 앱로그만."""
    user = bot.get_user(user_id)
    if user is not None:
        return user
    try:
        return await bot.fetch_user(user_id)
    except _TROUBLE as exc:
        log.warning("DM 유저 해석 실패 (user=%s): %s", user_id, exc)
        return None


def shares_server(bot: discord.Client, user_id: int) -> bool:
    """지금 봇과 함께 있는 서버가 하나라도 있는지. 캐시만 본다."""
    user = bot.get_user(user_id)
    return user is not None and bool(user.mutual_guilds)


async def deliver(bot: discord.Client, user_id: int, **send_kwargs) -> Delivery:
    """본인 DM 발송. 실패는 앱로그만 남기고 까닭을 돌려준다."""
    user = await fetch_user(bot, user_id)
    if user is None:
        return Delivery.FAILED
    try:
        await user.send(**send_kwargs)
        return Delivery.SENT
    except _TROUBLE as exc:
        log.warning("DM 발송 실패 (user=%s): %s", user_id, exc)
        return _reason(bot, user_id, exc)


def _reason(bot: discord.Client, user_id: int, exc: Exception) -> Delivery:
    """본인이 막은 것은 서버를 함께 쓰는데도 못 보낸 것뿐이다."""
    if not isinstance(exc, discord.Forbidden):
        return Delivery.FAILED
    if exc.code == _NO_MUTUAL_GUILD:
        return Delivery.APART
    if exc.code != _CANNOT_SEND:
        return Delivery.FAILED
    return Delivery.BLOCKED if shares_server(bot, user_id) else Delivery.APART


async def send_dm(bot: discord.Client, user_id: int, **send_kwargs) -> bool:
    """본인 DM 발송. 보냈으면 True."""
    return await deliver(bot, user_id, **send_kwargs) is Delivery.SENT
