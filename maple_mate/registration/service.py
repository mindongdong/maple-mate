"""registration 비즈니스 로직 (전달-무관). discord/http 타입에 의존하지 않는다.

키·캐릭터·대표는 유저에 하나다(ADR-0035). 서버에서든 DM 에서든 같은 데이터를 보고, 서버에는 참여 동의만 남는다.

- register_key: 개인 키 검증/암호화 → user_profile upsert(키만). delete_user: 그 유저의 모든 것을 지운다.
- 대표 해석(pick_representative): 지정 우선 → 레벨 최고(타이브레이크 created_at·ocid) → 없으면 None.
- 본인 것은 유저 id 로, 서버의 비교 대상(get_targets 등)은 참여자(`participants`)만 고른다.

결과는 dataclass 로 반환하고, 전달 계층(commands/views)이 렌더링한다.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Protocol

from sqlalchemy import (
    ARRAY,
    Select,
    Text,
    cast,
    delete,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..bot import texts
from ..error_log import service as error_log
from ..history.models import HistoryCache
from ..leaderboard.models import UserExpSnapshot
from ..news.models import (
    GuildWelcome,
    NewsBest,
    NewsEnhanceMark,
    NewsGameAchievement,
    NewsMember,
    NewsPairState,
    NewsPending,
    NewsState,
)
from ..nexon.client import NexonClient
from ..nexon.errors import ErrorClass, NexonAPIError, to_error_log_type
from ..notification.models import (
    APART_KEY,
    NoticeState,
    UserDmBlock,
    UserNotification,
)
from ..notification.service import lock_marks
from ..plan import service as plans
from ..plan.models import PlanMember
from ..scheduler.models import ALERTED_KEY, UserSchedulerSubscription
from ..security.crypto import InvalidToken, KeyCipher
from ..share import service as share
from . import legacy
from .key_state import watch
from .models import UserCharacter, UserProfile
from .participants import participants
from .realm import Realm, in_realm

log = logging.getLogger(__name__)

# 유저당 캐릭터 등록 상한(그릴링 9). 환경 무관 고정 규칙이라 모듈 상수로 둔다.
MAX_CHARACTERS_PER_USER = 10
# 키로 받는 모양 — 공백 없는 영문·숫자·기호 200자까지. 아니면 넥슨에 보내지 않는다.
_KEY_SHAPE = re.compile(r"[!-~]{1,200}")
# 넥슨이 받지 않는 키(`KeyRegisterResult.error`). 시작하기는 이 값으로 다른 오류와 가른다.
KEY_REJECTED = texts.START_KEY_REJECTED
# `_forget_history` 의 DB 잠금 번호(이슈 번호, 0). 정수가 둘이라 하나인 `lock_marks`, 스케줄러 잡과 겹치지 않는다
_FORGET_LOCK = (374, 0)
# 키를 바꾼 사람의 캐릭터에 적는 `missed_on` 의 세 표시. 실제 날짜와 겹치지 않게 옛날 날짜를 쓴다.
KEY_CHANGED = date(1970, 1, 1)  # 같은 계정의 새 키인지 새 목록으로 아직 보지 못했다
OTHER_ACCOUNT = date(1970, 1, 2)  # 다른 계정의 키로 바꾸기 전의 캐릭터다. 보이지 않는다
EMPTY_ONCE = date(1970, 1, 3)  # KEY_CHANGED 에서 매일 갱신이 빈 목록을 한 번 받았다
NOT_LEFT = UserCharacter.missed_on.is_distinct_from(OTHER_ACCOUNT)


# ── 결과 DTO ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class KeyRegisterResult:
    """키 등록 결과. ok=False 면 error 만 의미 있음."""

    ok: bool
    error: str | None = None


@dataclass(frozen=True)
class CharacterInfo:
    """캐릭터 1개 표시용 스냅샷."""

    ocid: str
    nickname: str
    level: int | None
    is_representative: bool
    world: str | None = (
        None  # realm 신호(ADR-0009). NULL=본서버. 목록에 챌린저스만 표기.
    )
    excluded: bool = False  # 본인이 뺀 캐릭터. `with_excluded` 로 읽을 때만 나온다
    scheduler_hidden: bool = False  # 스케줄러에서만 뺀 캐릭터


# ── ocid / 키 검증 (재사용) ──────────────────────────────────────────────────


def looks_like_key(text: str) -> bool:
    """키의 모양인지. 아니면 넥슨에 보내지 않는다."""
    return _KEY_SHAPE.fullmatch(text) is not None


async def verify_and_encrypt_key(
    nexon: NexonClient, cipher: KeyCipher, api_key: str
) -> tuple[str | None, str | None]:
    """개인 키 검증 후 암호문. 성공 시 (암호문, None), 무효/오류 시 (None, 사용자메시지)."""
    try:
        valid = looks_like_key(api_key) and await nexon.verify_personal_key(api_key)
    except NexonAPIError as exc:
        log.warning("키 검증 중 API 오류: %s", exc)
        return (
            None,
            texts.START_KEY_UNCHECKED,
        )
    if not valid:
        return None, KEY_REJECTED
    return cipher.encrypt(api_key), None


# ── 등록 (캐릭터 / 키) ────────────────────────────────────────────────────────


async def _ensure_profile(session: AsyncSession, discord_user_id: int) -> None:
    """부모 행 자동 생성(키·대표는 건드리지 않음)."""
    await session.execute(
        pg_insert(UserProfile)
        .values(discord_user_id=discord_user_id)
        .on_conflict_do_nothing()
    )


async def register_key(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    api_key: str,
) -> KeyRegisterResult:
    """개인 키 등록·교체. 유효성 검증 + Fernet 암호화 → user_profile upsert(키만).

    무효 표시와 키 통합 안내 표시를 지운다. 다른 키면 등록 시각을 새로 적고, 이전 키의 이력 캐시와
    강화 소식이 어디까지 봤는지, 이룬 메이플 업적을 지운다. 같은 계정의 새 키인지는 키로 알 수 없어, 캐릭터에
    표시만 해 두고 `sync_characters` 가 새 목록으로 가린다.
    """
    api_key_encrypted, err = await verify_and_encrypt_key(nexon, cipher, api_key)
    if api_key_encrypted is None:
        return KeyRegisterResult(ok=False, error=err)

    account_key = cipher.account_key(api_key)
    async with session_factory() as session:
        await _ensure_profile(session, discord_user_id)
        old = await session.scalar(
            select(UserProfile.api_key_encrypted)
            .where(UserProfile.discord_user_id == discord_user_id)
            .with_for_update()
        )
        await _forget_history(session, cipher, discord_user_id, keep=account_key)
        values: dict[str, Any] = {
            "api_key_encrypted": api_key_encrypted,
            "key_invalid_at": None,
            "key_merge_notice": False,
        }
        if old is None or _account_key(cipher, old) != account_key:
            values["key_registered_at"] = func.now()
            for table in (NewsEnhanceMark, NewsGameAchievement):
                await session.execute(
                    delete(table).where(table.discord_user_id == discord_user_id)
                )
            if old is not None:
                await session.execute(
                    update(UserCharacter)
                    .where(
                        UserCharacter.discord_user_id == discord_user_id,
                        UserCharacter.pinned.is_(False),
                        UserCharacter.missed_on.is_distinct_from(OTHER_ACCOUNT),
                        UserCharacter.missed_on.is_distinct_from(EMPTY_ONCE),
                    )
                    .values(missed_on=KEY_CHANGED)
                )
        await session.execute(
            update(UserProfile)
            .where(UserProfile.discord_user_id == discord_user_id)
            .values(**values)
        )
        await legacy.replace_keys(session, discord_user_id, api_key_encrypted)
        await session.commit()
    return KeyRegisterResult(ok=True)


def _account_key(cipher: KeyCipher, api_key_encrypted: str) -> str | None:
    """암호문 → 계정 식별자(이력 캐시의 이름표, ADR-0024). 읽지 못하면 None."""
    try:
        return cipher.account_key(cipher.decrypt(api_key_encrypted))
    except InvalidToken:  # 마스터 키 불일치
        return None


async def _forget_history(
    session: AsyncSession,
    cipher: KeyCipher,
    discord_user_id: int,
    *,
    keep: str | None = None,
) -> None:
    """이 유저가 쓰던 키의 이력 캐시를 지운다. 이관 때 고르지 않은 서버별 키도 포함한다.

    keep = 계속 쓸 계정. 다른 유저가 같은 키를 쓰는 계정도 남긴다. 키를 덮거나 지우기 전에 부른다.
    본인의 프로필을 잠근 뒤에 부른다. 그 밖의 행을 먼저 잠그면 교착이 날 수 있다.
    """
    # 한 번에 한 사람만 한다. 같은 키를 쓰는 두 사람이 겹치면 서로 상대가 아직 쓴다고 보고 둘 다 남긴다 (#374)
    await session.execute(select(func.pg_advisory_xact_lock(*_FORGET_LOCK)))
    current = await session.execute(
        select(UserProfile.discord_user_id, UserProfile.api_key_encrypted).where(
            UserProfile.api_key_encrypted.is_not(None)
        )
    )
    stored = [(uid, key) for uid, key in current] + await legacy.stored_keys(session)
    gone = {_account_key(cipher, k) for uid, k in stored if uid == discord_user_id}
    gone -= {keep, None}
    if gone:
        gone -= {_account_key(cipher, k) for uid, k in stored if uid != discord_user_id}
    if gone:
        await session.execute(
            delete(HistoryCache).where(HistoryCache.account_key.in_(gone))
        )


# ── 대표 해석 ─────────────────────────────────────────────────────────────────


class _CharacterLike(Protocol):
    ocid: str
    level: int | None
    created_at: Any  # datetime (정렬 가능하면 무엇이든 — 순수 단위테스트 용이)
    world: str | None  # realm 신호(ADR-0009). realm 인자 지정 시에만 접근.


def _auto_key(c: _CharacterLike) -> tuple:
    """자동 대표 정렬 키: 레벨 내림차순 → created_at 오름차순 → ocid. 첫 원소가 대표."""
    level = c.level if c.level is not None else -1
    return (-level, c.created_at, c.ocid)


def pick_representative(
    characters: Sequence[_CharacterLike],
    representative_ocid: str | None,
    realm: Realm | None = None,
) -> _CharacterLike | None:
    """대표 해석 규칙(작업지시서). 순수함수 — 단위테스트 대상.

    realm 지정 시 그 realm 캐릭터만 후보로 본다(결정 4 — realm 인지 해석). 수동 핀은 가리키는
    캐릭터가 그 realm 에 있을 때만 효력, 반대 realm 핀은 무시되고 그 realm 내 자동 대표가 된다.

    1. representative_ocid 가 set 이고 (realm) 후보에 존재 → 그 캐릭터(수동 지정).
    2. NULL 이거나 가리키는 캐릭터가 후보에 없음 → level 최고값(동률·NULL 은 created_at/ocid).
    3. (realm) 후보 0개 → None.
    """
    pool = (
        list(characters)
        if realm is None
        else [c for c in characters if in_realm(c.world, realm)]
    )
    if not pool:
        return None
    if representative_ocid is not None:
        match = next((c for c in pool if c.ocid == representative_ocid), None)
        if match is not None:
            return match
    return sorted(pool, key=_auto_key)[0]


def realm_representatives(characters: Sequence[CharacterInfo]) -> set[str]:
    """본서버·챌린저스 각각의 대표 ocid(순수). characters = get_characters 결과(자동 대표 순).

    공개 명령은 realm 마다 pick_representative 로 대표를 따로 고른다. 전체 대표가 그 realm 에
    없으면 핀이 무시되고 자동 순서의 첫 캐릭터가 대표라, 목록만으로 같은 답이 나온다.
    """
    picked: set[str] = set()
    for realm in Realm:
        pool = [c for c in characters if in_realm(c.world, realm)]
        if pool:
            picked.add(next((c for c in pool if c.is_representative), pool[0]).ocid)
    return picked


async def _load_user_characters(
    session: AsyncSession, discord_user_id: int, *, with_excluded: bool = False
) -> list[UserCharacter]:
    """본인의 캐릭터. 뺀 캐릭터는 `with_excluded` 일 때만 들고, 앞 계정의 캐릭터는 들지 않는다."""
    stmt = select(UserCharacter).where(
        UserCharacter.discord_user_id == discord_user_id, NOT_LEFT
    )
    if not with_excluded:
        stmt = stmt.where(UserCharacter.excluded.is_(False))
    return list((await session.execute(stmt)).scalars().all())


async def get_characters(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    *,
    with_excluded: bool = False,
) -> list[CharacterInfo]:
    """본인 캐릭터 목록(레벨 내림차순, 뺀 캐릭터 제외). 대표 1명은 is_representative=True."""
    async with session_factory() as session:
        chars = await _load_user_characters(
            session, discord_user_id, with_excluded=with_excluded
        )
        profile = await session.get(UserProfile, discord_user_id)
    rep_ocid = profile.representative_ocid if profile is not None else None
    rep = pick_representative([c for c in chars if not c.excluded], rep_ocid)
    rep_id = rep.ocid if rep is not None else None
    return [
        CharacterInfo(
            ocid=c.ocid,
            nickname=c.maple_nickname,
            level=c.level,
            is_representative=c.ocid == rep_id,
            world=c.world,
            excluded=c.excluded,
            scheduler_hidden=c.scheduler_hidden,
        )
        for c in sorted(chars, key=_auto_key)
    ]


async def set_representative(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    ocid: str,
) -> str | None:
    """대표 캐릭터 수동 지정. ocid 가 본인 캐릭터면 그 닉네임 반환, 아니면 None(설정 안 함)."""
    async with session_factory() as session:
        # 프로필을 먼저 잠근다. 매일 갱신이 그 사이 지운 캐릭터를 가리키지 않게
        await session.execute(
            pg_insert(UserProfile)
            .values(discord_user_id=discord_user_id, representative_ocid=ocid)
            .on_conflict_do_update(
                index_elements=["discord_user_id"], set_={"representative_ocid": ocid}
            )
        )
        char = await session.get(UserCharacter, (discord_user_id, ocid))
        if char is None or char.excluded or char.missed_on == OTHER_ACCOUNT:
            return None  # 커밋하지 않아 지정도 취소된다
        await session.commit()
        return char.maple_nickname


async def chosen_representative(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> str | None:
    """직접 고른 대표의 ocid. 자동이면 None."""
    async with session_factory() as session:
        profile = await session.get(UserProfile, discord_user_id)
    return profile and profile.representative_ocid


# ── 관리 허브: 캐릭터 빼기 · 대표 자동 복귀 · 키 삭제 (ADR-0023·0035) ─────────


async def exclude_characters(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    ocids: Sequence[str],
) -> tuple[list[str], bool]:
    """본인 캐릭터 빼기. (뺀 캐릭터 닉네임 목록, 스케줄러알림을 껐는지).

    행은 남기고 `excluded` 로 표시한다 — 자동 갱신이 되살리지 않고, 다시 등록하거나 가져오면 돌아온다.
    본인 것이 아닌 ocid 는 무시. 대표로 지정된 캐릭터를 빼면 대표 포인터를 NULL(자동=최고 레벨)로
    되돌린다. 남은 캐릭터가 0개가 되면 스케줄러알림도 끈다(캐릭터 없이 매시 잡이 조용히 건너뛰기만
    하는 상태 방지). 경험치 스냅샷은 남긴다 — 90일 prune 이 정리하며, 재등록 시 추이가 이어진다.
    내가 나온 친구의 공유 링크는 닫는다(#367). 링크에는 어느 캐릭터인지 적지 않아 모두 닫는다.
    """
    wanted = set(ocids)
    if not wanted:
        return [], False
    async with session_factory() as session:
        chars = await _load_user_characters(session, discord_user_id)
        targets = [c for c in chars if c.ocid in wanted]
        if not targets:
            return [], False
        removed = [c.ocid for c in targets]
        await session.execute(
            update(UserCharacter)
            .where(
                UserCharacter.discord_user_id == discord_user_id,
                UserCharacter.ocid.in_(removed),
            )
            .values(excluded=True)
        )
        await session.execute(
            update(UserProfile)
            .where(
                UserProfile.discord_user_id == discord_user_id,
                UserProfile.representative_ocid.in_(removed),
            )
            .values(representative_ocid=None)
        )
        closed = await share.close(session, share.showing(discord_user_id))
        unsubscribed = False
        if len(targets) == len(chars):  # 전부 뺌 → 캐릭터가 필요한 알림도 끈다
            result = await session.execute(
                update(UserSchedulerSubscription)
                .where(
                    UserSchedulerSubscription.discord_user_id == discord_user_id,
                    UserSchedulerSubscription.enabled.is_(True),
                )
                .values(enabled=False)
            )
            unsubscribed = (result.rowcount or 0) > 0
        await session.commit()
    if closed:
        share.clear_soon()
    return [c.maple_nickname for c in targets], unsubscribed


async def show_characters(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    offered: Collection[str],
    chosen: Collection[str],
) -> bool:
    """메뉴에 있던 캐릭터(offered) 중 고른 것만 남기고 나머지는 뺀다. 메뉴에 없던 캐릭터는 그대로 둔다.

    하나도 안 골랐거나 메뉴나 본인 캐릭터에 없는 값이 섞였으면 아무것도 바꾸지 않고 False. 대표를 빼면
    자동으로 돌아간다. 새로 뺀 것이 있으면 내가 나온 친구의 공유 링크를 닫는다(#367).
    """
    chosen = set(chosen)
    async with session_factory() as session:
        # 매일 갱신(`sync_characters`)과 같은 차례로 잠근다
        profile = await session.get(UserProfile, discord_user_id, with_for_update=True)
        mine = await session.scalars(
            select(UserCharacter)
            .where(UserCharacter.discord_user_id == discord_user_id, NOT_LEFT)
            .with_for_update()
        )
        menu = {c.ocid: c for c in mine if c.ocid in offered}
        if not chosen or not chosen <= menu.keys():
            return False
        left_out = any(not menu[ocid].excluded for ocid in menu.keys() - chosen)
        for ocid, character in menu.items():
            changed = character.missed_on in (KEY_CHANGED, EMPTY_ONCE)
            if character.excluded and ocid in chosen and not changed:
                character.missed_on = None  # 다시 넣으면 처음부터 센다 (#108)
            character.excluded = ocid not in chosen
        if profile is not None and profile.representative_ocid in menu.keys() - chosen:
            profile.representative_ocid = None
        closed = 0
        if left_out:
            closed = await share.close(session, share.showing(discord_user_id))
        await session.commit()
    if closed:
        share.clear_soon()
    return True


async def show_in_scheduler(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    offered: Collection[str],
    chosen: Collection[str],
) -> bool:
    """메뉴에 있던 캐릭터(offered) 중 고른 것만 스케줄러에 남긴다. 비교와 소식은 그대로다.

    하나도 안 골랐거나 메뉴나 본인 캐릭터에 없는 값, 비교에서도 뺀 캐릭터가 섞였으면 아무것도 바꾸지 않고 False.
    """
    chosen = set(chosen)
    async with session_factory() as session:
        # 매일 갱신(`sync_characters`)과 같은 차례로 잠근다
        await session.get(UserProfile, discord_user_id, with_for_update=True)
        mine = await session.scalars(
            select(UserCharacter)
            .where(
                UserCharacter.discord_user_id == discord_user_id,
                UserCharacter.excluded.is_(False),
                NOT_LEFT,
            )
            .with_for_update()
        )
        menu = {c.ocid: c for c in mine if c.ocid in offered}
        if not chosen or not chosen <= menu.keys():
            return False
        for ocid, character in menu.items():
            character.scheduler_hidden = ocid not in chosen
        await session.commit()
    return True


async def reset_representative(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> None:
    """대표 수동 지정 해제 → 자동(저장 레벨 최고) 선택으로 되돌린다."""
    async with session_factory() as session:
        await session.execute(
            update(UserProfile)
            .where(UserProfile.discord_user_id == discord_user_id)
            .values(representative_ocid=None)
        )
        await session.commit()


# 유저마다 행이 있는 테이블. 키 삭제가 모두 지운다
_OWNED = (
    NewsMember,
    NewsEnhanceMark,
    NewsGameAchievement,
    GuildWelcome,
    UserNotification,
    UserDmBlock,
    UserSchedulerSubscription,
    UserExpSnapshot,
    UserCharacter,
    UserProfile,
    PlanMember,
)


async def has_saved_data(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> bool:
    """이 유저에게 지울 것이 있는지. 키 없이 캐릭터나 알림만 있는 유저도 참이다."""
    found = [exists().where(t.discord_user_id == discord_user_id) for t in _OWNED]
    apart = f"{APART_KEY}{discord_user_id}"  # 알림을 모두 꺼도 남는다
    found.append(exists().where(NoticeState.category == apart))
    found.append(exists().where(plans.made_by(discord_user_id)))  # 만들고 빠진 일정
    async with session_factory() as session:
        return bool(await session.scalar(select(or_(*found))))


async def _forget_rival(session: AsyncSession, ocids: list[str]) -> None:
    """남의 넘친 순위 소식(#128)에 상대로 적힌 캐릭터를 뺀다. 상대가 남지 않는 줄은 지운다."""
    others = NewsPending.detail["others"]
    named = others.has_any(cast(ocids, ARRAY(Text)))
    await session.execute(delete(NewsPending).where(named, others.contained_by(ocids)))
    left = others.op("-")(cast(ocids, ARRAY(Text)))
    await session.execute(
        update(NewsPending)
        .where(named)
        .values(detail=func.jsonb_set(NewsPending.detail, ["others"], left))
    )


async def forget_news(session: AsyncSession, gone: Collection[str]) -> None:
    """행을 지운 캐릭터의 소식 기억(직전 값, 최고값, 보낼 줄)을 지운다. 같은 캐릭터를 둔 다른 유저가 있으면 둔다.

    남겨 두면 그 뒤에 키를 삭제할 때 누구의 것인지 알 수 없어 함께 지우지 못한다.
    """
    kept = select(UserCharacter.ocid).where(UserCharacter.ocid.in_(gone))
    ocids = list(set(gone) - set(await session.scalars(kept)))
    if not ocids:
        return
    for table in (NewsState, NewsBest, NewsPending):
        await session.execute(delete(table).where(table.ocid.in_(ocids)))
    await session.execute(
        delete(NewsPairState).where(
            NewsPairState.ocid_a.in_(ocids) | NewsPairState.ocid_b.in_(ocids)
        )
    )
    await _forget_rival(session, ocids)


async def delete_user(
    session_factory: async_sessionmaker[AsyncSession],
    cipher: KeyCipher,
    discord_user_id: int,
) -> bool:
    """키 삭제 — 이 유저의 모든 것을 한 트랜잭션에서 지운다(ADR-0035 결정 5). 키가 있었으면 True.

    유저 단위 행 전부, 모든 서버의 참여와 환영 기록, 소식의 직전 값과 최고값,
    보낼 줄(남의 줄에 적힌 상대도), 강화 소식과 알림의 표시, 이력 캐시,
    보관 중인 서버별 테이블의 행이다. 내가 만들었거나 나온 공유 링크는 닫고, 저장소의 파일은 기다리지 않는다(#367).
    들어간 일정에서도 빠진다(#413). 다시 등록하면 새 유저다.
    """
    mine = UserCharacter.discord_user_id == discord_user_id
    ocids = select(UserCharacter.ocid).where(mine)
    guilds = select(NewsMember.guild_id).where(
        NewsMember.discord_user_id == discord_user_id
    )
    async with session_factory() as session:
        await lock_marks(session, discord_user_id)
        # 키 등록과 같은 차례로 잠근다. 행이 없으면 만들어서 잠그고 끝에서 함께 지운다
        await _ensure_profile(session, discord_user_id)
        profile = await session.get(UserProfile, discord_user_id, with_for_update=True)
        had_key = profile is not None and profile.api_key_encrypted is not None
        await _forget_history(session, cipher, discord_user_id)
        await session.execute(
            delete(NewsState).where(
                NewsState.guild_id.in_(guilds), NewsState.ocid.in_(ocids)
            )
        )
        await session.execute(
            delete(NewsPairState).where(
                NewsPairState.guild_id.in_(guilds),
                NewsPairState.ocid_a.in_(ocids) | NewsPairState.ocid_b.in_(ocids),
            )
        )
        for table in (NewsBest, NewsPending):
            await session.execute(delete(table).where(table.ocid.in_(ocids)))
        await _forget_rival(session, list(await session.scalars(ocids)))
        marks = [f"{key}{discord_user_id}" for key in (ALERTED_KEY, APART_KEY)]
        await session.execute(
            delete(NoticeState).where(NoticeState.category.in_(marks))
        )
        touched = await plans.forget(session, discord_user_id)
        for table in _OWNED:
            await session.execute(
                delete(table).where(table.discord_user_id == discord_user_id)
            )
        await legacy.delete_user(session, discord_user_id)
        closed = await share.close(session, share.involving(discord_user_id))
        await session.commit()
    if closed:
        share.clear_soon()
    plans.tell(touched)
    return had_key


# ── 계정 캐릭터 목록 (ADR-0025) ────────────────────────────────────────────────
#
# 넥슨 `character/list`(개인 키, 1콜). 저장된 캐릭터와 맞추는 일은 `auto_sync` 가 한다.


@dataclass(frozen=True)
class AccountCharacter:
    """계정 캐릭터 1개(`character/list` 항목)."""

    ocid: str
    nickname: str
    world: str | None
    job: str | None
    level: int | None
    mixed_level: bool = False  # 같은 ocid 가 다른 레벨로 또 왔다

    def filled(self, *, level: int | None, world: str | None) -> AccountCharacter:
        """목록에서 못 읽은 레벨과 월드를 저장된 값으로 채운다. 저장된 값을 지우지 않는다."""
        return replace(
            self,
            level=level if self.level is None else self.level,
            world=self.world or world,
        )


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _listed_level(value: Any) -> int | None:
    """1 이상의 정수(글자로 온 것도)가 아니면 못 읽은 것이다."""
    if isinstance(value, str) and value.isdecimal():
        value = int(value)
    return value if type(value) is int and value >= 1 else None


def to_account_characters(raw: Sequence[Any]) -> list[AccountCharacter] | None:
    """`character/list` 항목 → AccountCharacter(순수). 같은 ocid 가 또 오면 처음 것만 쓰고,
    레벨이 다르면 `mixed_level` 로 표시한다.

    ocid 나 이름이 없거나 글자가 아닌 항목이 하나라도 있으면 None — 깨진 목록은 믿지 않는다 (#109).
    """
    out: dict[str, AccountCharacter] = {}
    for item in raw:
        if not isinstance(item, dict):
            return None
        ocid, nickname = _text(item.get("ocid")), _text(item.get("character_name"))
        if ocid is None or nickname is None:
            return None
        character = AccountCharacter(
            ocid=ocid,
            nickname=nickname,
            world=_text(item.get("world_name")),
            job=item.get("character_class"),
            level=_listed_level(item.get("character_level")),
        )
        first = out.setdefault(ocid, character)
        if first.level != character.level:
            out[ocid] = replace(first, mixed_level=True)
    return list(out.values())


async def fetch_account_characters(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
) -> tuple[list[AccountCharacter] | None, str | None]:
    """개인 키로 계정 캐릭터 조회. 성공 (목록, None) / 실패 (None, 사용자 메시지). 무효인 키로는 부르지 않는다."""
    async with session_factory() as session:
        profile = await session.get(UserProfile, discord_user_id)
    if profile is None or profile.api_key_encrypted is None:
        return None, texts.ME_CHARACTER_NO_KEY
    if profile.key_invalid_at is not None:
        return None, texts.KEY_DEAD
    try:
        api_key = cipher.decrypt(profile.api_key_encrypted)
    except InvalidToken:
        return None, texts.KEY_DEAD
    try:
        async with watch(session_factory, discord_user_id, profile.api_key_encrypted):
            raw = await nexon.character_list(api_key)
    except NexonAPIError as exc:
        if exc.error_class is ErrorClass.AUTH_INVALID:
            return None, texts.KEY_DEAD
        log.warning("계정 캐릭터 조회 실패: %s", exc)
        return None, texts.COMPARE_UNAVAILABLE
    account = to_account_characters(raw)
    if account is None:
        log.warning("계정 캐릭터 목록이 깨져서 왔다")
        return None, texts.COMPARE_UNAVAILABLE
    return account, None


async def has_personal_key(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> bool:
    """이 유저에게 쓸 수 있는 개인 키가 있는지. 무효가 된 키는 없는 것으로 본다."""
    async with session_factory() as session:
        profile = await session.get(UserProfile, discord_user_id)
    return (
        profile is not None
        and profile.api_key_encrypted is not None
        and profile.key_invalid_at is None
    )


# ── 비교 대상(target) 해석 + ocid lazy 갱신 + 부분 성공 수집 (handoff §2·§4) ──
#
# 비교, 소식, 내 캐릭터 화면이 함께 쓴다. user_profile 이 대표 포인터를
# 소유하므로 여기 둔다. 유저별 대표 1명을 Target(닉·ocid)으로 산출한다.


@dataclass(frozen=True)
class Target:
    """비교 대상 1명(유저의 대표 캐릭터 스냅샷). ORM 분리 — 전달 계층이 자유롭게 쓴다."""

    guild_id: int | None  # 오류 기록용. 서버의 비교가 아니면 None
    discord_user_id: int
    nickname: str
    ocid: str
    world: str | None = None  # 대표의 realm 신호(ADR-0009) — 리더보드 적재·라벨용
    level: int | None = None  # 대표 레벨 — 무인자 상한 선정 기준(ADR-0008)


@dataclass(frozen=True)
class TargetOutcome:
    """대상 1명의 조회 결과. ok=True 면 data, 실패면 error(사용자 메시지)."""

    target: Target
    data: Any | None = None
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None


async def get_targets(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    user_ids: Sequence[int] | None = None,
    realm: Realm | None = None,
) -> list[Target]:
    """비교 대상 해석 — 참여자별 대표 1명(CONTEXT.md 용어 '대상').

    user_ids 없으면 그 서버의 참여자 전원(각자 대표), 지정 시 그중 참여자만. 캐릭터 0개 유저는 제외.
    user_ids 지정 시 입력 순서를 보존(비교 가독성).

    realm 지정 시 그 realm 캐릭터만으로 대표를 해석한다(결정 5 — 본서버 모드는 챌린저스 제외,
    챌린저스 모드는 챌린저스만). 그 realm 캐릭터가 없는 유저는 대상에서 빠진다(누수 0).
    """
    users = participants(guild_id)
    if user_ids is not None:
        users = users.where(NewsMember.discord_user_id.in_(list(user_ids)))
    targets = await _representatives(session_factory, users, realm, guild_id=guild_id)
    if user_ids is not None:
        order = {uid: i for i, uid in enumerate(user_ids)}
        targets.sort(key=lambda t: order.get(t.discord_user_id, len(order)))
    return targets


async def get_my_target(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    realm: Realm | None = None,
) -> Target | None:
    """본인의 대표 1명. 참여했는지는 보지 않는다. 그 realm 캐릭터가 없으면 None."""
    targets = await _representatives(session_factory, [discord_user_id], realm)
    return targets[0] if targets else None


async def _representatives(
    session_factory: async_sessionmaker[AsyncSession],
    users: Select[tuple[int]] | Sequence[int],
    realm: Realm | None,
    *,
    guild_id: int | None = None,
) -> list[Target]:
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(UserCharacter, UserProfile.representative_ocid)
                .join(
                    UserProfile,
                    UserProfile.discord_user_id == UserCharacter.discord_user_id,
                )
                .where(
                    UserCharacter.discord_user_id.in_(users),
                    UserCharacter.excluded.is_(False),
                    NOT_LEFT,
                )
            )
        ).all()

    by_user: dict[int, list[UserCharacter]] = {}
    rep_by_user: dict[int, str | None] = {}
    for char, rep_ocid in rows:
        by_user.setdefault(char.discord_user_id, []).append(char)
        rep_by_user[char.discord_user_id] = rep_ocid

    targets: list[Target] = []
    for uid, clist in by_user.items():
        rep = pick_representative(clist, rep_by_user[uid], realm)
        if rep is None:
            continue
        targets.append(
            Target(
                guild_id=guild_id,
                discord_user_id=uid,
                nickname=rep.maple_nickname,
                ocid=rep.ocid,
                world=rep.world,
                level=rep.level,
            )
        )
    return targets


def _my_character_targets(
    characters: Sequence[UserCharacter],
    discord_user_id: int,
    ocids: Sequence[str] | None = None,
) -> list[Target]:
    """캐릭터 목록 → 캐릭터당 Target 1개(순수함수 — 단위테스트 대상).

    무지정 = 등록 레벨 내림차순(동률 시 닉 오름차순). ocids 지정 시 그 캐릭터만,
    입력 순서 보존(get_targets 의 user_ids 순서 보존 관행) + 중복 제거.
    본인 것이 아닌 ocid 는 무시.
    """
    if ocids is not None:
        by_ocid = {c.ocid: c for c in characters}
        picked = []
        seen: set[str] = set()
        for o in ocids:
            if o in by_ocid and o not in seen:
                seen.add(o)
                picked.append(by_ocid[o])
    else:
        picked = sorted(
            characters,
            key=lambda c: (-(c.level if c.level is not None else -1), c.maple_nickname),
        )
    return [
        Target(
            guild_id=None,
            discord_user_id=discord_user_id,
            nickname=c.maple_nickname,
            ocid=c.ocid,
            world=c.world,
        )
        for c in picked
    ]


async def get_my_character_targets(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    ocids: Sequence[str] | None = None,
) -> list[Target]:
    """내 캐릭터끼리의 비교 대상 해석 — 이 유저의 등록 캐릭터를 캐릭터당 Target 1개로.

    realm 필터 없음(본인 캐릭끼리라 공정성 전제가 없음 — ADR-0018 결정 7, 챌린저스 혼합).
    기존 Target 을 그대로 재사용하므로 비교 렌더 경로가 무수정으로 받는다.
    """
    async with session_factory() as session:
        chars = await _load_user_characters(session, discord_user_id)
    return _my_character_targets(chars, discord_user_id, ocids)


def _all_character_targets(characters: Sequence[UserCharacter]) -> list[Target]:
    """캐릭터 목록 → 캐릭터당 Target 1개(순수함수 — 단위테스트 대상).

    정렬 = (유저, ocid) 오름차순 — 수집(넥슨 콜) 순서 결정성.
    """
    return [
        Target(
            guild_id=None,
            discord_user_id=c.discord_user_id,
            nickname=c.maple_nickname,
            ocid=c.ocid,
            world=c.world,
        )
        for c in sorted(characters, key=lambda c: (c.discord_user_id, c.ocid))
    ]


async def get_all_character_targets(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[Target]:
    """경험치 **수집** 대상 해석 — 저장된 캐릭터 전부(뺀 것 제외), 캐릭터당 Target 1개(ADR-0018 결정 5).

    매일 10시 잡이 쓴다. 여러 서버에 있어도 유저당 한 번이다.
    """
    stmt = select(UserCharacter).where(UserCharacter.excluded.is_(False), NOT_LEFT)
    async with session_factory() as session:
        chars = (await session.execute(stmt)).scalars().all()
    return _all_character_targets(chars)


async def get_representatives(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[Target]:
    """어느 서버든 참여한 사람의 월드별 대표 캐릭터. 여러 서버에 참여해도 한 번이다."""
    return [
        target
        for realm in Realm
        for target in await _representatives(session_factory, participants(), realm)
    ]


async def refresh_ocid(
    session_factory: async_sessionmaker[AsyncSession],
    nexon: NexonClient,
    cipher: KeyCipher,
    target: Target,
) -> str | None:
    """넥슨이 모르는 ocid 의 캐릭터를 다시 찾아 저장된 것을 바꾼다. 성공 시 새 ocid, 못 찾으면 None.

    같은 이름을 그 사이 남이 가져갔을 수 있다. 키가 있으면 본인 계정의 목록에서만 찾고, 없으면 닉네임으로 찾되
    저장된 월드와 레벨에 맞을 때만 바꾼다.
    """
    user_id = target.discord_user_id
    async with session_factory() as session:
        profile = await session.get(UserProfile, user_id)
        saved = await session.get(UserCharacter, (user_id, target.ocid))
    if saved is None:
        return None
    key = profile and profile.api_key_encrypted
    if key is not None:
        account, _ = await fetch_account_characters(
            nexon=nexon,
            cipher=cipher,
            session_factory=session_factory,
            discord_user_id=user_id,
        )
        names = {c.nickname: c.ocid for c in account or ()}
        found = names.get(saved.maple_nickname)
    else:
        found = await _same_character(nexon, saved)
    if found is None or found == target.ocid:
        return None
    async with session_factory() as session:
        # 매일 갱신과 같은 차례로 잠근다. 그 사이 키를 바꿨으면 앞 계정의 목록으로 찾은 것이다
        profile = await session.get(UserProfile, user_id, with_for_update=True)
        if (profile and profile.api_key_encrypted) != key:
            return None
        await move_character(session, user_id, target.ocid, found)
        await session.commit()
    return found


async def _same_character(nexon: NexonClient, saved: UserCharacter) -> str | None:
    """이 닉네임을 지금 쓰는 캐릭터의 ocid. 저장된 월드와 다르거나 레벨이 더 낮으면 남의 것으로 보고 None."""
    try:
        ocid = await nexon.get_ocid(saved.maple_nickname)
        basic = await nexon.character_basic(ocid)
    except NexonAPIError:
        return None
    level = _listed_level(basic.get("character_level"))
    if saved.world is None or basic.get("world_name") != saved.world:
        return None
    return ocid if level is not None and level >= (saved.level or 0) else None


async def move_character(
    session: AsyncSession, discord_user_id: int, old_ocid: str, new_ocid: str
) -> None:
    """캐릭터의 ocid 를 바꾼다. 대표 포인터도 따라간다.

    서버마다 옛 ocid 와 새 ocid 로 따로 등록했던 캐릭터는 이관 뒤 두 행이다. 새 행이 있으면 옛 행을 지우고
    `pinned` 를 넘긴다.
    """
    old = await session.get(UserCharacter, (discord_user_id, old_ocid))
    new = await session.get(UserCharacter, (discord_user_id, new_ocid))
    if old is None:
        return
    if new is None:
        old.ocid = new_ocid
    else:
        new.pinned = new.pinned or old.pinned
        await session.delete(old)
    await session.execute(
        update(UserProfile)
        .where(
            UserProfile.discord_user_id == discord_user_id,
            UserProfile.representative_ocid == old_ocid,
        )
        .values(representative_ocid=new_ocid)
    )


_STALE_OCID = (ErrorClass.INVALID_PARAM, ErrorClass.INVALID_ID)


def classify_target_error(exc: NexonAPIError) -> str:
    """넥슨 에러 → 대상별 사용자 메시지(부분 성공 행). 순수함수 — 단위테스트 대상."""
    if exc.error_class is ErrorClass.DATA_NOT_READY:
        return texts.ME_NOT_UPDATED
    if exc.error_class in _STALE_OCID:  # 다시 찾아도 없다
        return texts.ME_NOT_FOUND
    return texts.COMPARE_UNAVAILABLE


async def _fetch_one(
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    target: Target,
    command: str,
    fetch: Callable[[str], Awaitable[Any]],
) -> TargetOutcome:
    """대상 1명 조회. 캐싱 ocid → 실패 시 다시 찾기 1회 → 재시도 → 분류/적재."""
    ocid = target.ocid
    refreshed = False
    while True:
        try:
            data = await fetch(ocid)
            return TargetOutcome(target=target, data=data)
        except NexonAPIError as exc:
            # 1) 스테일 ocid(없는 닉/잘못된 ocid=OPENAPI00004) → 다시 찾기 1회
            if exc.error_class in _STALE_OCID and not refreshed:
                refreshed = True
                new_ocid = await refresh_ocid(session_factory, nexon, cipher, target)
                if new_ocid is not None:
                    ocid = new_ocid
                    continue
                return TargetOutcome(target=target, error=texts.ME_NOT_FOUND)
            # 2) 하드 실패 → (적재 대상이면) error_log + 사용자 메시지
            log_type = to_error_log_type(exc.error_class)
            if log_type is not None:
                await error_log.record(
                    session_factory,
                    error_type=log_type,
                    command=command,
                    guild_id=target.guild_id,
                    discord_user_id=target.discord_user_id,
                    target_ocid=ocid,
                    detail=f"{exc.code}: {exc.message}"[:500],
                )
            return TargetOutcome(target=target, error=classify_target_error(exc))


async def fetch_each(
    *,
    targets: Sequence[Target],
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    command: str,
    fetch: Callable[[str], Awaitable[Any]],
) -> list[TargetOutcome]:
    """대상 전원을 순차 조회(클라이언트 스로틀이 rate limit 보호). 부분 성공 허용.

    fetch(ocid) 는 도메인 조회 함수(성공 시 결과, 실패 시 NexonAPIError raise).
    """
    outcomes: list[TargetOutcome] = []
    for target in targets:
        outcomes.append(
            await _fetch_one(nexon, cipher, session_factory, target, command, fetch)
        )
    return outcomes
