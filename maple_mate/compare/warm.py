"""미리 받기 — 30분마다 모든 참여자의 값을 받아 둔다. 인원이 많아도 `/비교` 가 바로 나온다.

환경 변수 `COMPARE_WARM=0` 이면 받지 않는다. `/비교` 가 낡은 값을 그 자리에서 받는다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import discord

from ..bot.status import Missing
from ..dependencies import Deps
from ..nexon.client import KST
from ..scheduler import fetch
from . import data
from .context import Player

log = logging.getLogger(__name__)

EVERY = timedelta(minutes=30)
FIRST = timedelta(minutes=1)  # 봇이 뜨고 첫 바퀴까지
_GIVE_UP = 3  # 넥슨이 이만큼 이어서 답하지 않으면 이번 바퀴를 그만둔다


async def run_warm_job(bot: discord.Client, deps: Deps) -> None:
    """한 사람씩 받는다 — 그사이 들어온 `/비교` 가 넥슨 호출 순서에서 밀리지 않는다."""
    data.forget_old()
    fetch.forget_old()
    if not deps.config.compare_warm:
        return
    players: dict[str, Player] = {}  # 여러 서버에 있는 캐릭터는 한 번만
    for guild in bot.guilds:
        try:
            worlds = await data.participants(deps, guild)
        except (discord.DiscordException, TimeoutError):
            log.warning("멤버 목록 수신 실패 (guild=%s)", guild.id, exc_info=True)
            continue
        players |= {p.ocid: p for world in worlds.values() for p in world}
    unanswered = 0
    for player in players.values():
        started = datetime.now(KST)
        # 다음 바퀴까지 낡지 않을 값은 건너뛴다.
        got = await data.refresh(
            deps, player, "power", max_age=data.FRESH - EVERY, background=True
        )
        state, at = deps.nexon.app_key_result or (None, started)
        if state in data.BLOCKED:
            log.warning("미리 받기 중단: 앱 키 상태 %s", state)
            return
        # 없어진 캐릭터처럼 넥슨이 제대로 답한 것은 세지 않는다. 세면 그런 사람이 이어져 있을 때 뒤의
        # 사람은 영영 받지 못한다. 시간 초과면 상태가 이번 것으로 바뀌지 않는다.
        answered = state == "ok" and at >= started
        failed = got.value is Missing.UNAVAILABLE and not answered
        unanswered = unanswered + 1 if failed else 0
        if unanswered == _GIVE_UP:
            log.warning("미리 받기 중단: %d명 이어서 조회 실패", unanswered)
            return
