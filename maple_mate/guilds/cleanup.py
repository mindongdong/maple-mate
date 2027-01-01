"""봇이 서버에서 나갔는지 확인하고 그 서버의 데이터를 지운다 (#149).

지운 것은 되돌릴 수 없다. 퇴장 신호나 표시만 믿지 않고 디스코드에 한 번 더 물어, 서버가 없거나 접근할 수
없다고 답할 때만 지운다. 장애, 시간 초과, 그 밖의 답이면 그대로 두고 다음 `sync`가 다시 본다.
신호를 받지 못한 퇴장은 두 번의 확인에서 이어서 없을 때만 지운다.
"""

from __future__ import annotations

import logging

import discord

from ..dependencies import Deps
from . import service

log = logging.getLogger(__name__)

# 디스코드 오류 코드: Unknown Guild, Missing Access
_GONE_CODES = (10004, 50001)


async def gone(bot: discord.Client, guild_id: int) -> bool:
    """디스코드가 이 서버에 봇이 없다고 답하는지. 장애와 시간 초과는 예외 그대로."""
    try:
        await bot.fetch_guild(guild_id, with_counts=False)
    except (discord.NotFound, discord.Forbidden) as exc:
        return exc.code in _GONE_CODES
    return False


async def left(
    bot: discord.Client, deps: Deps, guild_id: int, *, signalled: bool = True
) -> None:
    """나간 것이 확인되면 그 서버의 행을 지운다. signalled = 퇴장 신호를 받았는지."""

    def absent() -> bool:
        return bot.get_guild(guild_id) is None

    try:
        if not absent() or not await gone(bot, guild_id):
            log.info("서버 퇴장이 확인되지 않아 그대로 둠 (guild=%s)", guild_id)
        else:
            deleted = await service.forget(
                deps.session_factory,
                bot.user.id,
                guild_id,
                signalled=signalled,
                still_gone=absent,
            )
            if deleted is None:
                log.info("서버에 없음. 다음 확인에도 없으면 지움 (guild=%s)", guild_id)
            else:
                log.info("나간 서버의 데이터 %d행을 지움 (guild=%s)", deleted, guild_id)
            return
    except Exception as exc:
        log.warning(
            "서버 데이터 정리를 미룸 (guild=%s): %s", guild_id, type(exc).__name__
        )
    if not signalled:
        await joined(bot, deps, guild_id)  # 이어서 없는 것이 아니니 처음부터 다시 센다


async def joined(bot: discord.Client, deps: Deps, guild_id: int) -> None:
    """봇이 있는 서버로 적는다. 못 적으면 다음 `sync`가 적는다."""
    try:
        await service.mark(deps.session_factory, bot.user.id, [guild_id])
    except Exception as exc:
        log.warning(
            "서버 표시를 적지 못함 (guild=%s): %s", guild_id, type(exc).__name__
        )


async def sync(bot: discord.Client, deps: Deps) -> None:
    """지금 있는 서버를 적고, 꺼져 있던 동안 나간 서버를 정리한다. 장애 중인 서버는 있는 서버다."""
    try:
        if not bot.is_ready():
            return
        here = {guild.id for guild in bot.guilds}
        await service.mark(deps.session_factory, bot.user.id, here)
        missing = await service.marked(deps.session_factory, bot.user.id) - here
    except Exception as exc:
        log.warning("서버 표시를 맞추지 못함: %s", type(exc).__name__)
        return
    for guild_id in missing:
        await left(bot, deps, guild_id, signalled=False)
