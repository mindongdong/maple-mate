"""일정의 1분 잡 — 30분 전에 부르고, 시작하면 카드를 고치고, 매주 일정을 잇고, 하루 뒤 지운다 (#413, #415)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from datetime import UTC, datetime

import discord

from .. import switches
from ..bot import texts
from ..dependencies import Deps
from . import card, post, service

log = logging.getLogger(__name__)

# 시작한 모습으로 고친 일정. 재시작하면 잊어 한 번 더 고치지만 글은 같다
_begun: set[int] = set()


async def run_plan_job(bot: discord.Client, deps: Deps) -> None:
    sf, now = deps.session_factory, datetime.now(UTC)
    if not bot.is_ready():  # 서버 목록이 아직 없다. 맡은 알림이 사라지지 않게 쉰다
        return
    if not switches.is_off("plan"):
        await _go_on(bot, deps, now)
    # 꺼 두어도 지난 것은 지운다. 매주 일정은 이을 때까지 남는다(`service.sweep`)
    if deleted := await service.sweep(sf, now):
        log.info("지난 일정 %d개를 지움", deleted)


async def _go_on(bot: discord.Client, deps: Deps, now: datetime) -> None:
    sf = deps.session_factory
    for plan_id, guild_id in await service.to_remind(sf, now):
        if _here(bot, guild_id):
            await _calmly(plan_id, _remind(bot, deps, plan_id))
    begun = await service.begun(sf, now)
    _begun.intersection_update(plan_id for plan_id, _ in begun)
    todo = [i for i, guild_id in begun if i not in _begun and _here(bot, guild_id)]
    for plan_id in {*todo, *post.stale}:
        await _calmly(plan_id, _mend(bot, plan_id))
        if plan_id in todo and plan_id not in post.stale:
            _begun.add(plan_id)
    # 지우기보다 먼저 잇는다. 카드가 지워진 일정은 위에서 고치다 없어졌다
    for plan_id, guild_id in await service.to_renew(sf, now):
        if guild_id is None or _here(bot, guild_id):
            await _calmly(plan_id, _renew(bot, deps, plan_id))
    for plan_id, guild_id in await service.to_post(sf, now):
        if _here(bot, guild_id):
            await _calmly(plan_id, post.publish_next(bot, plan_id))


def _here(bot: discord.Client, guild_id: int) -> bool:
    """봇이 지금 그 서버를 볼 수 있는지. 디스코드 장애면 돌아올 때까지 기다린다."""
    guild = bot.get_guild(guild_id)
    return guild is not None and not guild.unavailable


async def _calmly(plan_id: int, work: Awaitable[None]) -> None:
    """한 일정의 오류가 다음 일정을 막지 않는다."""
    try:
        await work
    except Exception as exc:
        log.warning("일정을 처리하지 못함 (%s): %s", plan_id, type(exc).__name__)


async def _remind(bot: discord.Client, deps: Deps, plan_id: int) -> None:
    async with post.held(plan_id):
        saved = await service.claim(deps.session_factory, plan_id, datetime.now(UTC))
        # 카드가 지워졌으면 취소한 것으로 보고 부르지 않는다
        if saved and await post.redraw_calmly(bot, plan_id):
            at = card.when(saved.plan.start_at, "R")
            await post.call(bot, saved, texts.PLAN_REMIND, at=at)


async def _renew(bot: discord.Client, deps: Deps, plan_id: int) -> None:
    new = await service.renew(deps.session_factory, plan_id, datetime.now(UTC))
    if new and not new.alone:
        await post.publish_next(bot, new.plan.id)


async def _mend(bot: discord.Client, plan_id: int) -> None:
    async with post.held(plan_id):
        await post.redraw_calmly(bot, plan_id)
