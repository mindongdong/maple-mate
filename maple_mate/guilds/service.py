"""봇이 있던 서버의 표시와, 나간 서버의 행 지우기 (전달-무관, #149).

표시는 `notice_state`의 `guild:<서버 ID>` 행이고, 값은 그 서버에 있는 봇의 ID 목록이다(공백으로 나눈다).
서버에 없는 것을 확인한 봇은 `-<봇 ID>`로 바꿔 적는다. 정말 나갔는지는 `cleanup`이 확인한다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy import ColumnElement, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..news.models import (
    COUNTED_KEY,
    FIRST_PAIR_KEY,
    GRAPH_KEY,
    NEWS_OFF_KEY,
    SHARE_TOLD_KEY,
    GuildWelcome,
    NewsCardDay,
    NewsMember,
    NewsPairState,
    NewsPending,
    NewsState,
)
from ..notification.models import ChannelSettings, NoticeState
from ..plan.models import Plan
from ..share import service as share
from ..share.models import ShareLink

SessionFactory = async_sessionmaker[AsyncSession]

GUILD_KEY = "guild:"
_BOTS = NoticeState.last_identifier
# 두 번의 확인 사이. 장애로 연결이 거듭 끊기면 `on_ready`가 몇 초 만에 또 온다
CONFIRM_GAP = timedelta(hours=1)

# `guild_id` 열이 있는 표는 둘 중 하나에 든다(tests/db/test_guild_cleanup.py가 확인한다). `share_link`만 다르다.
# 행을 바로 지우면 저장소의 파일이 남아 `forget`이 따로 닫는다(#367).
FORGET = (
    ChannelSettings,
    NewsMember,
    GuildWelcome,
    NewsState,
    NewsPairState,
    NewsPending,
    NewsCardDay,
    Plan,  # 들어온 사람(`plan_member`)도 함께 지워진다
)
_LEGACY = "되돌리기용 보관. 2027-01-24 뒤 따로 동의를 받아 테이블째 지운다"
KEEP = {
    "error_log": "90일 뒤 지운다",
    "registration": _LEGACY,
    "character": _LEGACY,
    "exp_snapshot": _LEGACY,
    "scheduler_subscription": _LEGACY,
    "notification_subscription": _LEGACY,
}


def _has(name: str) -> ColumnElement[bool]:
    return (" " + _BOTS + " ").contains(f" {name} ")


async def mark(sf: SessionFactory, bot_id: int, guild_ids: Iterable[int]) -> None:
    """이 봇이 있는 서버로 적는다. 없다고 적은 것은 지우고, 다른 봇이 적은 것은 남긴다."""
    me = str(bot_id)
    others = func.replace(" " + _BOTS + " ", f" -{me} ", " ")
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
                set_={"last_identifier": func.trim(others + me)},
                where=~_has(me),
            )
        )
        await session.commit()


async def marked(sf: SessionFactory, bot_id: int) -> set[int]:
    """이 봇이 있다고 적었거나, 없는 것을 확인하고 아직 정리를 마치지 않은 서버."""
    async with sf() as session:
        rows = await session.scalars(
            select(NoticeState.category).where(
                NoticeState.category.startswith(GUILD_KEY),
                or_(_has(str(bot_id)), _has(f"-{bot_id}")),
            )
        )
        return {int(category.removeprefix(GUILD_KEY)) for category in rows}


async def forget(
    sf: SessionFactory,
    bot_id: int,
    guild_id: int,
    *,
    signalled: bool,
    still_gone: Callable[[], bool],
) -> int | None:
    """나간 서버의 행을 한 트랜잭션으로 지우고 공유 링크를 닫는다. 지우거나 닫은 행 수.

    퇴장 신호가 없었으면(signalled 거짓) 처음에는 없다고 적기만 하고 None 을 준다. CONFIRM_GAP 이 지난
    다음 확인에도 없을 때 지운다. 다른 봇이 적힌 서버면 표시에서 이 봇만 뺀다.
    지운 뒤에도 표시를 남긴다 — 돌던 소식 확인이 뒤늦게 저장한 행을 다음 확인이 지우고, 지울 것이 없을
    때 표시도 지운다. 커밋 직전에 still_gone 이 거짓이면(그 사이 다시 초대됨) 모두 되돌린다.
    """
    absent = f"-{bot_id}"
    async with sf() as session:
        row = await session.get(
            NoticeState, f"{GUILD_KEY}{guild_id}", with_for_update=True
        )
        bots = {*(row.last_identifier or "").split()} if row else set()
        others = bots - {str(bot_id), absent}
        again = absent in bots and row.updated_at <= datetime.now(UTC) - CONFIRM_GAP
        deleted = closed = 0
        if not (signalled or again):
            deleted = None
            if row:
                row.last_identifier = " ".join(sorted(others | {absent}))
        elif others:
            row.last_identifier = " ".join(sorted(others))
        else:
            for table in FORGET:
                result = await session.execute(
                    delete(table).where(table.guild_id == guild_id)
                )
                deleted += result.rowcount
            keys = (
                *(FIRST_PAIR_KEY, GRAPH_KEY, NEWS_OFF_KEY, COUNTED_KEY),
                SHARE_TOLD_KEY,
            )
            marks = [f"{key}{guild_id}" for key in keys]
            result = await session.execute(
                delete(NoticeState).where(NoticeState.category.in_(marks))
            )
            deleted += result.rowcount
            closed = await share.close(session, ShareLink.guild_id == guild_id)
            deleted += closed
            if row and again and not deleted:
                await session.delete(row)
            elif row:
                row.last_identifier = absent
        await session.flush()
        if not still_gone():
            return 0
        await session.commit()
    if closed:
        share.clear_soon()
    return deleted
