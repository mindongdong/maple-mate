"""계정의 캐릭터를 알아서 저장하고 갱신한다 (ADR-0035 결정 4, #106 #108 #109). 본인이 고르는 화면은 없다."""

from __future__ import annotations

import logging
from collections.abc import Collection, Iterable, Sequence
from datetime import date, datetime

import discord
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..nexon.client import KST, NexonClient
from ..security.crypto import KeyCipher
from . import service
from .models import UserCharacter, UserProfile
from .realm import is_challengers
from .service import AccountCharacter

log = logging.getLogger(__name__)

# 한 사람에게 이만큼 있으면(뺀 것은 세지 않는다) 더 넣지 않는다. 캐릭터마다 매일 넥슨을 부르고, 스케줄러 홈과
# 선택 메뉴가 25개까지 보여 준다. 직접 등록한 것이 많거나 하루에 키를 여러 번 바꾼 사람만 닿는다.
MAX_SAVED_CHARACTERS = 25


# 어느 계정의 캐릭터인지 아직 모른다
_UNKNOWN = (service.KEY_CHANGED, service.EMPTY_ONCE)


def _today() -> date:
    return datetime.now(KST).date()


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


def _leaving(
    rows: Iterable[UserCharacter],
    wanted: Collection[str],
    *,
    count: bool,
    left: Collection[str],
) -> list[UserCharacter]:
    """지울 행 — 서로 다른 날의 온전한 목록에서 두 번 이어서 `wanted` 에 들지 못한 자동 저장 캐릭터 (#108).

    한 번 빠진 날은 `missed_on` 에 적고, 다시 들면 지운다. 넥슨이 덜 준 목록 한 번으로 캐릭터가 사라지지 않는다.
    매일 잡이 온전한 목록을 받았을 때만(`count`) 세고 지운다. 직접 등록한 것(`pinned`)과 본인이 뺀 것
    (`excluded`)은 남긴다 — 뺀 행을 지우면 다시 순위에 들 때 새 캐릭터로 들어와 보인다. 다른 계정의 키로 바꾸기 전의
    캐릭터(`OTHER_ACCOUNT`)는 뺀 것이라도 지운다. 이 목록을 받기 전에 이미 가려져 있던 것(`left`)만이다.
    """
    today, leaving = _today(), []
    for row in rows:
        if row.missed_on in _UNKNOWN:
            continue
        if row.missed_on == service.OTHER_ACCOUNT:
            if row.ocid in left:
                leaving.append(row)
        elif row.ocid in wanted or row.pinned or row.excluded:
            row.missed_on = None
        elif not count:
            continue
        elif row.missed_on is None:
            row.missed_on = today
        elif row.missed_on < today:
            leaving.append(row)
    return leaving


def _judge_changed_key(
    rows: Collection[UserCharacter],
    account: Collection[AccountCharacter],
    *,
    whole: bool,
    daily: bool,
) -> None:
    """키를 바꾼 뒤의 첫 목록으로 같은 계정의 새 키인지 가린다.

    앞 키의 캐릭터가 하나라도 있으면 같은 계정이고, 온전한 목록(whole)에 하나도 없으면 다른 계정이다. 빈 목록은
    매일 갱신이 두 번 이어서 받아야 다른 계정으로 본다. 모르면 표시를 그대로 두고 다음 목록에서 본다. 월드를 옮기면
    ocid 가 바뀌므로 이름으로도 견준다.
    """
    ocids, names = {c.ocid for c in account}, {c.nickname for c in account}
    listed = [r for r in rows if r.ocid in ocids or r.maple_nickname in names]
    changed = [row for row in rows if row.missed_on in _UNKNOWN]
    if any(row in listed for row in changed):
        for row in changed:
            row.missed_on = None
    elif whole and (account or daily):
        for row in changed:
            sure = account or row.missed_on == service.EMPTY_ONCE
            row.missed_on = service.OTHER_ACCOUNT if sure else service.EMPTY_ONCE
    for row in listed:  # 원래 계정의 키로 돌아왔다
        if row.missed_on == service.OTHER_ACCOUNT:
            row.missed_on = None


async def sync_characters(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    daily: bool = False,
) -> bool:
    """저장된 키로 계정 목록을 받아(1콜) 저장된 캐릭터를 맞춘다. 한 트랜잭션이다.

    고른 캐릭터(`pick_characters`)를 `MAX_SAVED_CHARACTERS` 까지 넣고, 이미 있는 캐릭터는 이름·레벨·월드를
    고친다. 고른 것에 들지 못한 캐릭터는 매일 잡(`daily`)에서만 `_leaving` 이 가려 지운다 — 키를 등록할 때도
    세면 몇 분 사이에 두 번이 된다. 다른 계정의 키로 바꿨으면 앞 계정의 대표는 자동으로 돌리고, 앞 계정의
    캐릭터는 그 뒤의 매일 갱신에서 지운다. 목록을 받지 못했거나 일부라도 깨져서 왔거나 그 사이 키를 지우거나
    바꿨으면 아무것도 바꾸지 않고 False.
    """
    async with session_factory() as session:
        key = await session.scalar(
            select(UserProfile.api_key_encrypted).where(
                UserProfile.discord_user_id == discord_user_id
            )
        )
    account, _ = await service.fetch_account_characters(
        nexon=nexon,
        cipher=cipher,
        session_factory=session_factory,
        discord_user_id=discord_user_id,
    )
    if account is None:
        return False
    async with session_factory() as session:
        # 키 삭제와 겹치면 지운 사람의 캐릭터가 되살아나고, 키 교체와 겹치면 옛 목록으로 새 계정의 캐릭터를 센다.
        # 프로필을 잠그고 다시 본다.
        profile = await session.get(UserProfile, discord_user_id, with_for_update=True)
        if profile is None or profile.api_key_encrypted != key:
            return False
        rows = await session.scalars(
            select(UserCharacter)
            .where(UserCharacter.discord_user_id == discord_user_id)
            .with_for_update()
        )
        saved = {row.ocid: row for row in rows}
        # 레벨이나 월드를 못 읽었거나 레벨이 엇갈린 캐릭터가 하나라도 있으면 순위가 틀릴 수 있다
        whole = all(
            c.level is not None and c.world is not None and not c.mixed_level
            for c in account
        )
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
        # 한 번 잘못 온 목록으로 지우지 않게, 이번에 가린 것은 다음 목록에서도 없을 때 지운다
        left = {o for o, row in saved.items() if row.missed_on == service.OTHER_ACCOUNT}
        _judge_changed_key(saved.values(), account, whole=whole, daily=daily)
        top = saved.get(profile.representative_ocid)
        if top is not None and top.missed_on == service.OTHER_ACCOUNT:
            profile.representative_ocid = None
        excluded = {ocid for ocid, row in saved.items() if row.excluded}
        picked = pick_characters(account, excluded)
        wanted = {c.ocid for c in picked} | {profile.representative_ocid}
        # 고른 것이 없으면(빈 목록, 모두 뺀 계정) 세지 않는다. 남은 캐릭터까지 사라진다.
        count = daily and whole and bool(picked)
        left = left if daily and whole else set()
        leaving = _leaving(saved.values(), wanted, count=count, left=left)
        for row in leaving:
            await session.delete(row)
        if leaving:
            await session.flush()
            await service.forget_news(session, [row.ocid for row in leaving])
        visible = sum(not row.excluded for row in saved.values() if row not in leaving)
        room = max(MAX_SAVED_CHARACTERS - visible, 0)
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
                daily=True,
            )
        except Exception:  # 한 명의 오류가 다음 사람의 갱신을 막지 않는다
            log.exception("캐릭터 갱신 실패 (user=%s)", user_id)
    log.info("캐릭터 갱신: 유저 %d/%d", done, len(user_ids))
    from ..onboarding.key_notice import send_merge_notices  # 순환 import 회피

    await send_merge_notices(bot, deps)
