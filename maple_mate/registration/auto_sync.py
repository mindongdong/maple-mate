"""계정의 캐릭터를 알아서 저장하고 갱신한다 (ADR-0035 결정 4, #106 #109). 본인이 고르는 화면은 없다."""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence

import discord
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..nexon.client import NexonClient
from ..security.crypto import KeyCipher
from . import service
from .models import UserCharacter, UserProfile
from .realm import is_challengers
from .service import AccountCharacter

log = logging.getLogger(__name__)

# 한 사람에게 이만큼 있으면(뺀 것은 세지 않는다) 더 넣지 않는다. 지우는 것이 없어서 둔 끝이다. 캐릭터마다 매일
# 넥슨을 부르고, 스케줄러 홈과 선택 메뉴가 25개까지 보여 준다.
MAX_SAVED_CHARACTERS = 25


def pick_characters(
    account: Sequence[AccountCharacter], excluded: Collection[str]
) -> list[AccountCharacter]:
    """저장할 캐릭터 — 본인이 뺀 것(excluded)을 빼고 레벨 상위 10개. 동률은 닉네임 순.

    그 안에 챌린저스 캐릭터가 없으면 챌린저스에서 레벨이 가장 높은 하나를 더한다.
    """
    kept = [c for c in account if c.ocid not in excluded]
    kept.sort(key=lambda c: (-(c.level or 0), c.nickname))
    top = kept[: service.MAX_CHARACTERS_PER_USER]
    if not any(is_challengers(c.world) for c in top):
        top += [c for c in kept if is_challengers(c.world)][:1]
    return top


async def sync_characters(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
) -> bool:
    """저장된 키로 계정 목록을 받아(1콜) 고른 캐릭터를 넣고, 이미 있는 캐릭터는 이름·레벨·월드를 고친다.

    어떤 행도 지우지 않는다 — 순위에서 밀리거나 계정에서 없어진 캐릭터를 언제 지울지는 #108 이 정한다.
    대신 `MAX_SAVED_CHARACTERS` 까지만 넣는다. 목록을 받지 못했거나 일부라도 깨져서 왔거나 그 사이 키를
    지웠으면 아무것도 바꾸지 않고 False.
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
        # 레벨이나 월드를 못 읽었으면 저장된 값을 쓴다. 고를 때도 그 값으로 본다.
        account = [
            c.filled(level=row.level, world=row.world)
            if (row := saved.get(c.ocid))
            else c
            for c in account
        ]
        for c in account:
            if row := saved.get(c.ocid):
                row.maple_nickname, row.level, row.world = c.nickname, c.level, c.world
        excluded = {ocid for ocid, row in saved.items() if row.excluded}
        picked = pick_characters(account, excluded)
        room = max(MAX_SAVED_CHARACTERS - (len(saved) - len(excluded)), 0)
        new = [c for c in picked if c.ocid not in saved][:room]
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


async def run_account_sync_job(bot: discord.Client, deps: Deps) -> None:
    """매일 08:20 잡: 쓸 수 있는 키가 있는 유저 모두의 캐릭터를 갱신한다. 유저마다 넥슨 1콜.

    참여 여부는 보지 않는다 — 봇 DM 의 스케줄러만 쓰는 사람도 있다. 실패한 유저는 다음 날 다시 한다.
    키가 죽은 사람은 여기에서 알게 되는 일이 많다. 갱신을 마치면 키 통합 안내를 보낸다(한 번뿐, #109).
    """
    async with deps.session_factory() as session:
        users = await session.scalars(
            select(UserProfile.discord_user_id)
            .where(
                UserProfile.api_key_encrypted.is_not(None),
                UserProfile.key_invalid_at.is_(None),
            )
            .order_by(UserProfile.discord_user_id)
        )
        user_ids = list(users)
    done = 0
    for user_id in user_ids:
        try:
            done += await sync_characters(
                nexon=deps.nexon,
                cipher=deps.cipher,
                session_factory=deps.session_factory,
                discord_user_id=user_id,
            )
        except Exception:  # 한 명의 오류가 다음 사람의 갱신을 막지 않는다
            log.exception("캐릭터 갱신 실패 (user=%s)", user_id)
    log.info("캐릭터 갱신: 유저 %d/%d", done, len(user_ids))
    from ..onboarding.key_notice import send_merge_notices  # 순환 import 회피

    await send_merge_notices(bot, deps)
