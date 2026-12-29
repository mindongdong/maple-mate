"""미리 받기 — 30분마다 모든 참여자의 값을 받아 둔다. 인원이 많아도 `/비교` 가 바로 나온다."""

from __future__ import annotations

import logging
from datetime import timedelta

import discord

from ..dependencies import Deps
from . import data
from .context import Player

log = logging.getLogger(__name__)

EVERY = timedelta(minutes=30)
FIRST = timedelta(minutes=1)  # 봇이 뜨고 첫 바퀴까지
# 앱 키로 더 불러도 소용없는 상태(`NexonClient.app_key_result`)
_STOP = {"maintenance", "rejected", "limited"}


async def run_warm_job(bot: discord.Client, deps: Deps) -> None:
    """한 사람씩 받는다 — 그사이 들어온 `/비교` 가 넥슨 호출 순서에서 밀리지 않는다."""
    data.forget_old()
    players: dict[str, Player] = {}  # 여러 서버에 있는 캐릭터는 한 번만
    for guild in bot.guilds:
        try:
            worlds = await data.participants(deps, guild)
        except (discord.DiscordException, TimeoutError):
            log.warning("멤버 목록 수신 실패 (guild=%s)", guild.id, exc_info=True)
            continue
        players |= {p.ocid: p for world in worlds.values() for p in world}
    for player in players.values():
        # 다음 바퀴까지 낡지 않을 값은 건너뛴다.
        await data.refresh(deps, player, "power", max_age=data.FRESH - EVERY)
        state, _ = deps.nexon.app_key_result or ("ok", None)
        if state in _STOP:
            log.warning("미리 받기 중단: 앱 키 상태 %s", state)
            return
