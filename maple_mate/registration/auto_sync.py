"""계정의 캐릭터를 알아서 저장한다 (ADR-0035 결정 4, #106). 본인이 고르는 화면은 없다."""

from __future__ import annotations

from collections.abc import Collection, Sequence

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..nexon.client import NexonClient
from ..security.crypto import KeyCipher
from . import service
from .models import UserCharacter, UserProfile
from .service import AccountCharacter


def pick_characters(
    account: Sequence[AccountCharacter], excluded: Collection[str]
) -> list[AccountCharacter]:
    """저장할 캐릭터 — 본인이 뺀 것(excluded)을 빼고 레벨 상위 10개. 동률은 닉네임 순."""
    kept = [c for c in account if c.ocid not in excluded]
    kept.sort(key=lambda c: (-(c.level or 0), c.nickname))
    return kept[: service.MAX_CHARACTERS_PER_USER]


async def sync_characters(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
) -> bool:
    """저장된 키로 계정 목록을 받아(1콜) 상위 캐릭터를 넣고, 이미 있는 캐릭터는 값만 고친다.

    지우는 것은 없다. 목록을 받지 못했거나 그 사이 키를 지웠으면 아무것도 바꾸지 않고 False.
    """
    account, _ = await service.fetch_account_characters(
        nexon=nexon,
        cipher=cipher,
        session_factory=session_factory,
        discord_user_id=discord_user_id,
    )
    if account is None:
        return False
    async with session_factory() as session:
        # 키 삭제와 겹치면 지운 사람의 캐릭터가 되살아난다. 프로필을 잠그고 다시 본다.
        profile = await session.get(UserProfile, discord_user_id, with_for_update=True)
        if profile is None or profile.api_key_encrypted is None:
            return False
        rows = await session.scalars(
            select(UserCharacter).where(
                UserCharacter.discord_user_id == discord_user_id
            )
        )
        saved = {row.ocid: row for row in rows}
        for c in account:
            if row := saved.get(c.ocid):
                row.maple_nickname, row.world = c.nickname, c.world
                if c.level is not None:  # 레벨을 못 읽었으면 저장된 값을 둔다
                    row.level = c.level
        picked = pick_characters(account, {o for o, r in saved.items() if r.excluded})
        new = [c for c in picked if c.ocid not in saved]
        if new:
            await session.execute(
                pg_insert(UserCharacter)
                .values(
                    [
                        {
                            "discord_user_id": discord_user_id,
                            "ocid": c.ocid,
                            "maple_nickname": c.nickname,
                            "level": c.level,
                            "world": c.world,
                        }
                        for c in new
                    ]
                )
                .on_conflict_do_nothing()  # 그 사이 다른 화면에서 넣었다
            )
        await session.commit()
    return True
