"""봇이 있던 서버의 표시와, 나간 서버의 행 지우기 (전달-무관, #149).

표시는 `notice_state`의 `guild:<서버 ID>` 행이고, 값은 그 서버에 있는 봇의 ID 목록이다(공백으로 나눈다).
정말 나갔는지는 `cleanup`이 확인한다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from sqlalchemy import ColumnElement, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..news.models import (
    GuildWelcome,
    NewsCardDay,
    NewsMember,
    NewsPairState,
    NewsPending,
    NewsState,
)
from ..notification.models import ChannelSettings, NoticeState

SessionFactory = async_sessionmaker[AsyncSession]

GUILD_KEY = "guild:"
_BOTS = NoticeState.last_identifier

# `guild_id` 열이 있는 표는 둘 중 하나에 든다(tests/db/test_guild_cleanup.py가 확인한다).
FORGET = (
    ChannelSettings,
    NewsMember,
    GuildWelcome,
    NewsState,
    NewsPairState,
    NewsPending,
    NewsCardDay,
)
_LEGACY = "되돌리기용 보관. 전환 2주 뒤 테이블째 지운다"
KEEP = {
    "error_log": "90일 뒤 지운다",
    "registration": _LEGACY,
    "character": _LEGACY,
    "exp_snapshot": _LEGACY,
    "scheduler_subscription": _LEGACY,
    "notification_subscription": _LEGACY,
}


def _has(bot_id: str) -> ColumnElement[bool]:
    return (" " + _BOTS + " ").contains(f" {bot_id} ")


async def mark(sf: SessionFactory, bot_id: int, guild_ids: Iterable[int]) -> None:
    """이 봇이 있는 서버로 적는다. 다른 봇이 적은 것은 남긴다."""
    me = str(bot_id)
    rows = [
        {"category": f"{GUILD_KEY}{guild_id}", "last_identifier": me}
        for guild_id in guild_ids
    ]
    if not rows:
        return
    async with sf() as session:
        await session.execute(
            pg_insert(NoticeState)
            .values(rows)
            .on_conflict_do_update(
                index_elements=["category"],
                set_={"last_identifier": _BOTS + " " + me},
                where=~_has(me),
            )
        )
        await session.commit()


async def marked(sf: SessionFactory, bot_id: int) -> set[int]:
    """이 봇이 있다고 적은 서버."""
    async with sf() as session:
        rows = await session.scalars(
            select(NoticeState.category).where(
                NoticeState.category.startswith(GUILD_KEY),
                _has(str(bot_id)),
            )
        )
        return {int(category.removeprefix(GUILD_KEY)) for category in rows}


async def forget(
    sf: SessionFactory, bot_id: int, guild_id: int, *, still_gone: Callable[[], bool]
) -> int:
    """나간 서버의 행을 한 트랜잭션으로 지운다. 지운 행 수.

    다른 봇이 아직 있다고 적은 서버면 표시에서 이 봇만 뺀다. 지운 것이 있으면 표시를 남긴다 — 돌던 소식
    확인이 뒤늦게 저장한 행을 다음 확인이 지우고, 지울 것이 없을 때 표시도 지운다.
    커밋 직전에 still_gone 이 거짓이면(그 사이 다시 초대됨) 모두 되돌린다.
    """
    async with sf() as session:
        row = await session.get(
            NoticeState, f"{GUILD_KEY}{guild_id}", with_for_update=True
        )
        others = {*(row.last_identifier or "").split()} - {str(bot_id)} if row else ()
        deleted = 0
        if others:
            row.last_identifier = " ".join(sorted(others))
        else:
            for table in FORGET:
                result = await session.execute(
                    delete(table).where(table.guild_id == guild_id)
                )
                deleted += result.rowcount
            if row and not deleted:
                await session.delete(row)
        await session.flush()
        if not still_gone():
            return 0
        await session.commit()
    return deleted
