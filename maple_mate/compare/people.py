"""비교할 사람을 DB 에서 읽는다. `/비교` 가 DB 를 읽는 곳은 여기뿐이다.

비교에 나오는 사람은 그 서버에 참여했고 유효한 키가 있는 사람이다(ADR-0035 결정 3). 지금 그 서버의 멤버인지는
부르는 쪽(`data.participants`)이 본다.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from enum import Enum, auto

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..leaderboard.models import UserExpSnapshot
from ..leaderboard.service import progress
from ..news.models import NewsMember
from ..news.service import is_member
from ..registration.models import UserProfile
from ..registration.realm import Realm
from ..registration.service import (
    Target,
    get_my_target,
    get_targets,
    has_personal_key,
)

SessionFactory = async_sessionmaker[AsyncSession]


class Standing(Enum):
    NO_KEY = auto()
    NOT_JOINED = auto()
    READY = auto()


async def participants(
    session_factory: SessionFactory, guild_id: int
) -> dict[Realm, list[Target]]:
    """월드 → 참여자마다 그 월드의 대표 캐릭터."""
    return {
        world: await get_targets(session_factory, guild_id, realm=world)
        for world in Realm
    }


async def luck_off(session_factory: SessionFactory, guild_id: int) -> set[int]:
    """이 서버의 강화 운을 끈 참여자(#287)."""
    async with session_factory() as session:
        return set(
            await session.scalars(
                select(NewsMember.discord_user_id).where(
                    NewsMember.guild_id == guild_id, ~NewsMember.luck_shown
                )
            )
        )


async def luck_on(
    session_factory: SessionFactory, user_id: int, api_key_encrypted: str
) -> bool:
    """강화 운을 켜고 참여한 서버가 하나라도 있고, 개인 키가 그대로인지(#400)."""
    async with session_factory() as session:
        found = await session.scalar(
            select(NewsMember.discord_user_id)
            .join(
                UserProfile, UserProfile.discord_user_id == NewsMember.discord_user_id
            )
            .where(
                NewsMember.discord_user_id == user_id,
                NewsMember.luck_shown,
                UserProfile.api_key_encrypted == api_key_encrypted,
                UserProfile.key_invalid_at.is_(None),
            )
            .limit(1)
        )
    return found is not None


async def ready_keys(
    session_factory: SessionFactory, user_ids: Iterable[int]
) -> dict[int, str]:
    """유저 → 쓸 수 있는 개인 키의 암호문. 키가 없거나 무효면 빠진다."""
    async with session_factory() as session:
        rows = await session.execute(
            select(UserProfile.discord_user_id, UserProfile.api_key_encrypted).where(
                UserProfile.discord_user_id.in_(list(user_ids)),
                UserProfile.api_key_encrypted.is_not(None),
                UserProfile.key_invalid_at.is_(None),
            )
        )
        return {uid: key for uid, key in rows}


async def standing(
    session_factory: SessionFactory, guild_id: int, user_id: int
) -> Standing:
    if not await has_personal_key(session_factory, user_id):
        return Standing.NO_KEY
    if not await is_member(session_factory, guild_id, user_id):
        return Standing.NOT_JOINED
    return Standing.READY


async def my_character(
    session_factory: SessionFactory, user_id: int
) -> tuple[Realm, Target] | None:
    """참여하지 않은 사람의 대표 캐릭터. 본서버가 먼저다."""
    for world in Realm:
        if target := await get_my_target(session_factory, user_id, world):
            return world, target
    return None


async def progress_on(
    session_factory: SessionFactory, target: Target, day: date
) -> float | None:
    """그 날 마감 때의 레벨과 경험치. 매일 모아 둔 기록만 읽고, 없으면 None."""
    async with session_factory() as session:
        found = await session.execute(
            select(UserExpSnapshot.character_level, UserExpSnapshot.exp_rate).where(
                UserExpSnapshot.discord_user_id == target.discord_user_id,
                UserExpSnapshot.ocid == target.ocid,
                UserExpSnapshot.snapshot_date == day,
            )
        )
        row = found.one_or_none()
    if row is None or row[1] is None:
        return None
    return progress(*row)
