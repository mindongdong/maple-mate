"""개인 키의 상태 — 죽은 키를 알아채 표시하고, 표시된 키는 쓰지 않는다 (ADR-0035 결정 5, #109).

개인 키로 넥슨을 부르는 곳은 모두 `watch` 로 감싼다. 표시는 새 키를 등록하면 지워진다(`service.register_key`).
디스코드는 모른다. 본인에게 알리는 함수는 봇이 켜질 때 `on_dead` 에 건다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from enum import Enum, auto

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..nexon.errors import NexonAPIError, is_dead_key
from ..notification.models import NoticeState
from .models import UserProfile

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]

# 키가 새로 무효가 됐을 때 그 유저 id 로 한 번 부른다
on_dead: Callable[[int], Awaitable[object]] | None = None

_marking: set[asyncio.Task] = set()  # 끝나기 전에 사라지지 않게 잡아 둔다


class KeyState(Enum):
    NONE = auto()
    INVALID = auto()
    READY = auto()


@dataclass(frozen=True)
class KeyInfo:
    """키 자체는 담지 않는다."""

    state: KeyState
    registered_at: datetime | None = None  # 이관된 키는 등록 시각을 모른다


async def key_info(session_factory: SessionFactory, user_id: int) -> KeyInfo:
    async with session_factory() as session:
        profile = await session.get(UserProfile, user_id)
    if profile is None or profile.api_key_encrypted is None:
        return KeyInfo(KeyState.NONE)
    state = KeyState.READY if profile.key_invalid_at is None else KeyState.INVALID
    return KeyInfo(state, profile.key_registered_at)


async def key_state(session_factory: SessionFactory, user_id: int) -> KeyState:
    return (await key_info(session_factory, user_id)).state


async def hold_key(
    session: AsyncSession, user_id: int, api_key_encrypted: str | None
) -> bool:
    """이 유저의 키가 아직 그대로면 True. 그때는 이 트랜잭션이 끝날 때까지 바꾸거나 지우지 못한다.

    개인 키로 받은 것을 적기 직전에 부른다. 키의 등록과 삭제도 프로필부터 잠근다.
    """
    held = await session.scalar(
        select(UserProfile.discord_user_id)
        .where(
            UserProfile.discord_user_id == user_id,
            UserProfile.api_key_encrypted == api_key_encrypted,
        )
        .with_for_update(read=True)
    )
    return held is not None


# ── 죽은 키 ─────────────────────────────────────────────────────────────────


@asynccontextmanager
async def watch(
    session_factory: SessionFactory, user_id: int, api_key_encrypted: str
) -> AsyncIterator[None]:
    """저장된 개인 키로 넥슨을 부르는 곳. 죽은 키라는 답이면 표시하고 알린 뒤 그 오류를 그대로 올린다."""
    try:
        yield
    except NexonAPIError as exc:
        if is_dead_key(exc):
            # 옆의 조회나 시간 제한이 이 조회를 취소해도 표시와 안내는 끝까지 한다
            marking = asyncio.create_task(
                _bury(session_factory, user_id, api_key_encrypted)
            )
            _marking.add(marking)
            marking.add_done_callback(_marking.discard)
            await asyncio.shield(marking)
        raise


async def _bury(
    session_factory: SessionFactory, user_id: int, api_key_encrypted: str
) -> None:
    try:
        newly = await mark_invalid(session_factory, user_id, api_key_encrypted)
        if newly and on_dead is not None:
            await on_dead(user_id)
    except Exception as exc:  # 오류의 원문에는 암호문이 들어 있을 수 있다
        log.error("죽은 키 처리 실패 (user=%s): %s", user_id, type(exc).__name__)


async def mark_invalid(
    session_factory: SessionFactory, user_id: int, api_key_encrypted: str
) -> bool:
    """무효로 표시한다. 이번에 새로 표시했으면 True.

    이미 표시됐거나 그 사이 키를 바꾸거나 지웠으면 아무것도 하지 않는다.
    """
    async with session_factory() as session:
        marked = await session.execute(
            update(UserProfile)
            .where(
                UserProfile.discord_user_id == user_id,
                UserProfile.api_key_encrypted == api_key_encrypted,
                UserProfile.key_invalid_at.is_(None),
            )
            .values(key_invalid_at=func.now())
        )
        await session.commit()
    return marked.rowcount == 1


# ── 키 통합 안내 ────────────────────────────────────────────────────────────

_MERGE_SENT = "key_merge_notice"  # notice_state 의 행. DM 을 한 바퀴 돌렸다

_UNTOLD = (
    UserProfile.key_merge_notice.is_(True),
    UserProfile.api_key_encrypted.is_not(None),
    UserProfile.key_invalid_at.is_(None),
)


async def merge_notice_users(session_factory: SessionFactory) -> list[int]:
    """키 통합 안내를 DM 으로 받을 유저. 한 바퀴 돌고 나면 비어 있다."""
    async with session_factory() as session:
        if await session.get(NoticeState, _MERGE_SENT):
            return []
        users = select(UserProfile.discord_user_id).where(*_UNTOLD)
        return list(await session.scalars(users.order_by(UserProfile.discord_user_id)))


async def finish_merge_notice(session_factory: SessionFactory, now: datetime) -> None:
    async with session_factory() as session:
        await session.execute(
            pg_insert(NoticeState)
            .values(category=_MERGE_SENT, updated_at=now)
            .on_conflict_do_nothing()
        )
        await session.commit()


async def tell_merge(
    session_factory: SessionFactory, user_id: int, send: Callable[[], Awaitable[bool]]
) -> bool:
    """아직 알리지 않은 유저면 `send` 를 부른다. 보냈으면 True.

    먼저 표시를 꺼서 DM 과 화면이 겹쳐도 한 번만 보낸다. 보내지 못했으면 다시 켠다.
    """
    async with session_factory() as session:
        key = await session.scalar(
            update(UserProfile)
            .where(UserProfile.discord_user_id == user_id, *_UNTOLD)
            .values(key_merge_notice=False)
            .returning(UserProfile.api_key_encrypted)
        )
        await session.commit()
    if key is None:
        return False
    sent = False
    try:
        sent = await send()
    finally:
        if not sent:
            async with session_factory() as session:
                await session.execute(
                    update(UserProfile)
                    .where(
                        UserProfile.discord_user_id == user_id,
                        UserProfile.api_key_encrypted == key,  # 그 사이 바꿨으면 끝
                    )
                    .values(key_merge_notice=True)
                )
                await session.commit()
    return sent
