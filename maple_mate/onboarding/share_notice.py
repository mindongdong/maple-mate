"""기존 참여자에게 공유 링크를 알린다 (#369, ADR-0038).

`SHARE_LINKS=1` 이고 `SHARE_NOTICE=1` 일 때만, 안내 전인 참여자가 있는 서버의 소식 채널에 한 번 올린다. 올라간 것을
확인한 서버만 안내 전인 사람을 `나옴` 으로 바꾼다. 소식 채널이 없거나 쓸 수 없는 서버는 그대로 가려지고, 채널을 고르면
그다음 확인에서 올린다. 올리는 때와 길은 개편 안내(`renewal_notice`)와 같다. 개편 안내를 지울 때 함께 쓰는 것은 옮긴다.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import discord
from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .. import switches
from ..bot import texts
from ..bot.embeds import make_embed
from ..dependencies import Deps
from ..news import service as news
from ..news.models import SHARE_TOLD_KEY, NewsMember
from ..news.service import SessionFactory
from ..nexon.client import KST
from ..notification.models import NoticeState
from ..share import service as share
from . import renewal_notice
from .renewal_notice import _VIEW_TIMEOUT, HOURS, PACE, _writable
from .start import settings_button

log = logging.getLogger(__name__)

_SENT = "sent"


async def start(deps: Deps) -> None:
    """봇이 켜질 때 한 번. 안내가 나갔는지 모르는 채로 남은 서버의 수를 알린다. 저절로 다시 나가지 않는다."""
    try:
        if unsent := await _unsent(deps.session_factory):
            log.warning(
                "공유 링크 안내: 올라갔는지 몰라 가린 채로 둔 서버 %d곳"
                " (docs/STATE.md 의 `공유 링크 켜기`)",
                unsent,
            )
    except Exception:
        log.exception("공유 링크 안내의 표시를 읽지 못함")


async def _unsent(session_factory: SessionFactory) -> int:
    """표시만 적고 올라간 것을 확인하지 못했고, 안내 전인 참여자가 남은 서버의 수."""
    waiting = select(func.concat(SHARE_TOLD_KEY, NewsMember.guild_id)).where(
        NewsMember.share_shown.is_(None)
    )
    async with session_factory() as session:
        return await session.scalar(
            select(func.count())
            .select_from(NoticeState)
            .where(
                NoticeState.last_identifier.is_(None), NoticeState.category.in_(waiting)
            )
        )


async def run(bot: discord.Client, deps: Deps) -> None:
    """소식 확인(15분마다)이 부른다. 여기서 난 오류는 소식을 막지 않는다."""
    # 한 번만 가는 글이다. 링크를 만드는 비교 화면이 켜질 때까지 기다린다
    if not renewal_notice.settled() or switches.is_off("compare"):
        return
    try:
        on = deps.config.share_notice and share.is_on(deps) and bot.is_ready()
        if on and datetime.now(KST).hour in HOURS:
            await _check(bot, deps.session_factory)
    except Exception:
        log.exception("공유 링크 안내 확인 실패")


async def _check(bot: discord.Client, session_factory: SessionFactory) -> None:
    waiting, done = await _waiting(session_factory), set()
    for guild_id, channel_id in await news.enabled_channels(session_factory):
        if guild_id not in waiting or guild_id in done:
            continue
        guild = bot.get_guild(guild_id)
        if guild is None or guild.unavailable or guild.me is None:
            continue
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
        except discord.HTTPException as exc:
            log.debug("공유 링크 안내의 채널을 찾지 못함 (guild=%s): %s", guild_id, exc)
            continue
        if not _writable(channel):
            continue
        if done:
            await asyncio.sleep(PACE)
        done.add(guild_id)
        await _tell(session_factory, guild_id, channel)


async def _waiting(session_factory: SessionFactory) -> set[int]:
    """안내 전인 참여자가 있고 안내를 올린 적 없는 서버."""
    async with session_factory() as session:
        hidden = await session.scalars(
            select(NewsMember.guild_id).where(NewsMember.share_shown.is_(None))
        )
        marks = await session.scalars(
            select(NoticeState.category).where(
                NoticeState.category.startswith(SHARE_TOLD_KEY)
            )
        )
        return {*hidden} - {int(mark.removeprefix(SHARE_TOLD_KEY)) for mark in marks}


async def _tell(
    session_factory: SessionFactory, guild_id: int, channel: discord.abc.Messageable
) -> None:
    """먼저 적고 올린다. 그래서 다시 켜지거나 두 봇이 함께 떠도 두 번 올라가지 않는다."""
    mark = NoticeState.category == f"{SHARE_TOLD_KEY}{guild_id}"
    async with session_factory() as session:
        mine = await session.scalar(
            pg_insert(NoticeState)
            .values(category=f"{SHARE_TOLD_KEY}{guild_id}")
            .on_conflict_do_nothing()
            .returning(NoticeState.category)
        )
        await session.commit()
    if mine is None:
        return
    try:
        await channel.send(**_message())
    except Exception as exc:
        # 디스코드가 거절했으면 올라가지 않은 것이라 다음 확인에서 다시 올린다. 나머지는 이미 올라갔을 수 있어
        # 다시 올리지 않고, 확인하지 못했으니 가린 채로 둔다
        refused = isinstance(exc, discord.HTTPException) and exc.status < 500
        if refused:
            async with session_factory() as session:
                await session.execute(delete(NoticeState).where(mark))
                await session.commit()
        log.warning(
            "공유 링크 안내 실패 (guild=%s, %s): %s",
            guild_id,
            "다음에 다시 올림" if refused else "올라갔는지 몰라 가린 채로 둠",
            type(exc).__name__,
        )
        return
    async with session_factory() as session:
        await session.execute(
            update(NewsMember)
            .where(NewsMember.guild_id == guild_id, NewsMember.share_shown.is_(None))
            .values(share_shown=True)
        )
        await session.execute(
            update(NoticeState)
            .where(mark)
            .values(last_identifier=_SENT, updated_at=func.now())
        )
        await session.commit()
    log.info("공유 링크 안내를 올림 (guild=%s)", guild_id)


def _message() -> dict:
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(settings_button())
    return {"embed": make_embed(texts.SHARE_TOLD_TITLE, texts.SHARE_TOLD), "view": view}
