"""미리 받기 — 30분마다 모든 참여자의 값을 받아 둔다. 인원이 많아도 `/비교` 가 바로 나온다.

환경 변수 `COMPARE_WARM=0` 이면 받지 않는다. `/비교` 가 낡은 값을 그 자리에서 받는다.
강화 운은 개인 키로 받아 따로 돈다(`run_luck_job`, #400). `LUCK_BACKFILL=0` 이면 돌지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from functools import partial

import discord

from ..bot.status import Missing
from ..dependencies import Deps
from ..history import luck
from ..history.service import HistoryTarget, account_of, get_users_history_targets
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm
from ..scheduler import fetch
from . import data, people
from .context import Player

log = logging.getLogger(__name__)

EVERY = timedelta(minutes=30)
FIRST = timedelta(minutes=1)  # 봇이 뜨고 첫 바퀴까지
_GIVE_UP = 3  # 넥슨이 이만큼 이어서 답하지 않으면 이번 바퀴를 그만둔다
LUCK_FIRST = timedelta(minutes=2)  # 봇이 뜨고 강화 운의 첫 바퀴까지
_LUCK_AT_ONCE = 3  # 개인 키마다 부르는 간격이 따로라 세 사람까지 함께 받는다


async def _guilds(bot: discord.Client, deps: Deps) -> AsyncIterator[dict]:
    """서버마다 `data.participants`. 멤버 목록을 받지 못한 서버는 건너뛴다."""
    for guild in bot.guilds:
        try:
            yield await data.participants(deps, guild)
        except (discord.DiscordException, TimeoutError):
            log.warning("멤버 목록 수신 실패 (guild=%s)", guild.id, exc_info=True)


async def run_warm_job(bot: discord.Client, deps: Deps) -> None:
    """한 사람씩 받는다 — 그사이 들어온 `/비교` 가 넥슨 호출 순서에서 밀리지 않는다."""
    data.forget_old()
    fetch.forget_old()
    if not deps.config.compare_warm:
        return
    players: dict[str, Player] = {}  # 여러 서버에 있는 캐릭터는 한 번만
    async for worlds in _guilds(bot, deps):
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


async def run_luck_job(bot: discord.Client, deps: Deps) -> None:
    """강화 운을 켠 참여자의 지난 기록을 받고 값을 계산해 둔다. 이미 다 받은 사람은 값만 다시 낸다."""
    if not deps.config.luck_backfill:
        return
    players: dict[int, Player] = {}  # 여러 서버에 있는 사람은 한 번만
    async for worlds in _guilds(bot, deps):
        for world in (Realm.CHALLENGERS, Realm.MAIN):  # 카드처럼 본서버 대표로
            players |= {p.discord_user_id: p for p in worlds[world] if p.luck_shown}
    targets = await get_users_history_targets(deps.session_factory, [*players])
    turn = asyncio.Semaphore(_LUCK_AT_ONCE)
    # 같은 키를 등록한 사람들은 차례로 받는다. 함께 받으면 같은 날짜를 그 키로 여러 번 부른다.
    accounts: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def one(target: HistoryTarget) -> None:
        async with turn:
            await _ready_luck(deps, players[target.discord_user_id], target, accounts)

    await asyncio.gather(*(one(t) for t in targets if t.api_key_encrypted))


async def _ready_luck(
    deps: Deps,
    player: Player,
    target: HistoryTarget,
    accounts: defaultdict[str, asyncio.Lock],
) -> None:
    user_id = target.discord_user_id
    allowed = partial(
        people.luck_on, deps.session_factory, user_id, target.api_key_encrypted
    )
    try:
        async with accounts[account_of(deps, target)]:
            filled = await luck.fill(deps, target, datetime.now(KST), allowed)
        if filled:
            data.forget(user_id)  # 앞서 답한 `받는 중` 을 지운다
        if await allowed():
            max_age = data.FRESH - EVERY
            await data.refresh(deps, player, "luck", max_age=max_age, background=True)
    except NexonAPIError as exc:  # 죽은 키, 하루 한도. 다음 바퀴에 이어서 받는다
        log.warning("강화 기록 미리 받기 중단 (user=%s): %s", user_id, exc.code)
    except Exception as exc:  # 한 사람의 오류가 다음 사람을 막지 않는다
        # DB 오류의 원문에는 계정 식별자와 기록이 들어 있다
        kind = type(exc).__name__
        log.warning("강화 기록 미리 받기 실패 (user=%s): %s", user_id, kind)
