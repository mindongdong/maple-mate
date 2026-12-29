"""참여자 — 서버의 비교와 소식에 나오는 사람 (ADR-0035 결정 3)."""

from __future__ import annotations

from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..news.models import NewsMember
from .models import UserProfile


def participants(guild_id: int) -> Select[tuple[int]]:
    """참여자의 유저 id 를 고르는 쿼리: 참여에 동의했고, 키가 있고, 그 키가 무효가 아니다.

    서버를 떠나도 동의는 남는다. 지금 서버에 있는지는 부르는 쪽이 `guild.get_member` 로 확인한다.
    """
    return (
        select(NewsMember.discord_user_id)
        .join(UserProfile, UserProfile.discord_user_id == NewsMember.discord_user_id)
        .where(
            NewsMember.guild_id == guild_id,
            UserProfile.api_key_encrypted.is_not(None),
            UserProfile.key_invalid_at.is_(None),
        )
    )


async def participant_ids(
    session_factory: async_sessionmaker[AsyncSession], guild_id: int
) -> list[int]:
    """참여자의 유저 id. 참여를 누른 순서다."""
    stmt = participants(guild_id).order_by(
        NewsMember.created_at, NewsMember.discord_user_id
    )
    async with session_factory() as session:
        return list((await session.execute(stmt)).scalars())
