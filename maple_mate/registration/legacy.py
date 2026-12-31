"""보관 중인 서버별 테이블 — 되돌리기용 (docs/account-model-migration-plan.md의 '보관과 삭제').

봇이 옛 테이블을 다루는 곳은 여기뿐이다. 키를 등록·교체·삭제할 때만 고쳐서, 되돌린 뒤에도 지운 키가 살아나거나
이전 키의 암호문이 남지 않게 한다. 2027-01-24 뒤 따로 동의를 받아 테이블과 함께 지운다.
"""

from __future__ import annotations

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..leaderboard.models import ExpSnapshot
from ..notification.models import NotificationSubscription
from ..scheduler.models import SchedulerSubscription
from .models import Character, Registration


async def stored_keys(session: AsyncSession) -> list[tuple[int, str]]:
    """(유저, 키 암호문) 전부. 서버마다 키가 다른 유저는 여러 번 나온다."""
    rows = await session.execute(
        select(Registration.discord_user_id, Registration.api_key_encrypted).where(
            Registration.api_key_encrypted.is_not(None)
        )
    )
    return [(user_id, encrypted) for user_id, encrypted in rows]


async def replace_keys(
    session: AsyncSession, discord_user_id: int, api_key_encrypted: str
) -> None:
    """이 유저의 서버별 키를 모두 새 키로 덮는다."""
    await session.execute(
        update(Registration)
        .where(Registration.discord_user_id == discord_user_id)
        .values(
            api_key_encrypted=api_key_encrypted,
            # 그대로 둔다. 되돌렸다가 다시 이관할 때 이 시각으로 대표를 고른다
            updated_at=Registration.updated_at,
        )
    )


async def delete_user(session: AsyncSession, discord_user_id: int) -> None:
    for table in (
        Registration,
        Character,
        SchedulerSubscription,
        NotificationSubscription,
        ExpSnapshot,
    ):
        await session.execute(
            delete(table).where(table.discord_user_id == discord_user_id)
        )
