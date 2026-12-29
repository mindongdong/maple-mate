"""비교할 사람을 DB 에서 읽는다. `/비교` 가 DB 를 읽는 곳은 여기뿐이다.

비교에 나오는 사람은 그 서버에 참여했고 키가 있는 사람이다(ADR-0035 결정 3). 지금 그 서버의 멤버인지는
부르는 쪽(`data.participants`)이 본다.
"""

from __future__ import annotations

from datetime import date
from enum import Enum, auto

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..leaderboard.models import ExpSnapshot
from ..news.service import is_member, member_ids
from ..registration.realm import Realm
from ..registration.service import Target, get_targets, has_personal_key

SessionFactory = async_sessionmaker[AsyncSession]


class Standing(Enum):
    NO_KEY = auto()
    NOT_JOINED = auto()
    READY = auto()


async def participants(
    session_factory: SessionFactory, guild_id: int
) -> dict[Realm, list[Target]]:
    """월드 → 참여자마다 그 월드의 대표 캐릭터."""
    user_ids = await member_ids(session_factory, guild_id)
    return {
        world: await get_targets(session_factory, guild_id, user_ids, world)
        for world in Realm
    }


async def standing(
    session_factory: SessionFactory, guild_id: int, user_id: int
) -> Standing:
    if not await has_personal_key(session_factory, guild_id, user_id):
        return Standing.NO_KEY
    if not await is_member(session_factory, guild_id, user_id):
        return Standing.NOT_JOINED
    return Standing.READY


async def progress_on(
    session_factory: SessionFactory, target: Target, day: date
) -> float | None:
    """그 날 마감 때의 레벨과 경험치. 매일 모아 둔 기록만 읽고, 없으면 None."""
    async with session_factory() as session:
        found = await session.execute(
            select(ExpSnapshot.character_level, ExpSnapshot.exp_rate).where(
                ExpSnapshot.guild_id == target.guild_id,
                ExpSnapshot.discord_user_id == target.discord_user_id,
                ExpSnapshot.ocid == target.ocid,
                ExpSnapshot.snapshot_date == day,
            )
        )
        row = found.one_or_none()
    if row is None or row[1] is None:
        return None
    return row[0] + row[1] / 100
