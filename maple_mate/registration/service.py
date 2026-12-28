"""registration 비즈니스 로직 (전달-무관). discord/http 타입에 의존하지 않는다.

멀티 캐릭터 모델(작업지시서): 유저당 캐릭터 N개(`character`) + 계정 레벨 1레코드(`registration`,
개인 키 + 대표 포인터). `/등록`(닉+키 한 방)은 `/캐릭터등록`·`/키등록`으로 분리됐다.

- register_character: 닉 → ocid 검증 → 레벨 스냅샷 → 상한 검사 → character upsert(+부모 자동 생성).
- register_key: 개인 키 검증/암호화 → registration upsert(키만, 부모 자동 생성).
- 대표 해석(pick_representative): 지정 우선 → 레벨 최고(타이브레이크 created_at·ocid) → 없으면 None.
- get_targets: 유저별 대표 1명을 비교용 Target(닉·ocid)으로 산출(스펙류·경험치의 단일 출처).

결과는 dataclass 로 반환하고, 전달 계층(commands/views)이 렌더링한다.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..error_log import service as error_log
from ..history.models import HistoryCache
from ..nexon.client import NexonClient
from ..nexon.errors import ErrorClass, NexonAPIError, to_error_log_type
from ..scheduler.models import SchedulerSubscription
from ..security.crypto import InvalidToken, KeyCipher
from .models import Character, Registration
from .realm import Realm, in_realm

log = logging.getLogger(__name__)

# 유저당 캐릭터 등록 상한(그릴링 9). 환경 무관 고정 규칙이라 모듈 상수로 둔다.
MAX_CHARACTERS_PER_USER = 10
# 메이플 닉네임 최대 글자 수(영문 12자, 한글 6자). 넘으면 없는 닉네임이라 넥슨에 묻지 않는다.
MAX_NICKNAME_LENGTH = 12
# 키로 받는 모양 — 공백 없는 영문·숫자·기호 200자까지. 아니면 넥슨에 보내지 않는다.
_KEY_SHAPE = re.compile(r"[!-~]{1,200}")


# ── 결과 DTO ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class CharacterRegisterResult:
    """`/캐릭터등록` 결과. ok=False 면 error(사용자 메시지)만 의미 있음."""

    ok: bool
    nickname: str | None = None
    level: int | None = None
    ocid: str | None = None
    error: str | None = None


@dataclass(frozen=True)
class KeyRegisterResult:
    """`/키등록` 결과. ok=False 면 error 만 의미 있음."""

    ok: bool
    error: str | None = None


@dataclass(frozen=True)
class CharacterInfo:
    """캐릭터 1개 표시용 스냅샷(/캐릭터목록·/대표지정 자동완성)."""

    ocid: str
    nickname: str
    level: int | None
    is_representative: bool
    world: str | None = (
        None  # realm 신호(ADR-0009). NULL=본서버. 목록에 챌린저스만 표기.
    )


# ── ocid / 키 검증 (재사용) ──────────────────────────────────────────────────


async def resolve_ocid(
    nexon: NexonClient, nickname: str
) -> tuple[str | None, str | None]:
    """닉 → ocid. 성공 시 (ocid, None), 실패 시 (None, 사용자메시지)."""
    if not 1 <= len(nickname) <= MAX_NICKNAME_LENGTH:
        return None, GUEST_NOT_FOUND
    try:
        ocid = await nexon.get_ocid(nickname)
        return ocid, None
    except NexonAPIError as exc:
        if exc.error_class in (ErrorClass.INVALID_PARAM, ErrorClass.INVALID_ID):
            return None, GUEST_NOT_FOUND
        log.warning("ocid 조회 실패: %s", exc)
        return None, "넥슨 API 오류로 등록하지 못했어요. 잠시 후 다시 시도해 주세요."


async def verify_and_encrypt_key(
    nexon: NexonClient, cipher: KeyCipher, api_key: str
) -> tuple[str | None, str | None]:
    """개인 키 검증 후 암호문. 성공 시 (암호문, None), 무효/오류 시 (None, 사용자메시지)."""
    well_formed = _KEY_SHAPE.fullmatch(api_key) is not None
    try:
        valid = well_formed and await nexon.verify_personal_key(api_key)
    except NexonAPIError as exc:
        log.warning("키 검증 중 API 오류: %s", exc)
        return (
            None,
            "키 검증 중 넥슨 API 오류가 발생했어요. 잠시 후 다시 시도해 주세요.",
        )
    if not valid:
        return (
            None,
            "API 키가 무효입니다. 키만 다시 확인해서 `/키등록`으로 등록해 주세요.",
        )
    return cipher.encrypt(api_key), None


async def _fetch_level_and_world(
    nexon: NexonClient, ocid: str
) -> tuple[int | None, str | None]:
    """등록 시 레벨·월드 스냅샷(best-effort, 한 콜). 실패·파싱오류는 (None, None)(등록은 진행).

    world_name 은 realm 신호(ADR-0009) — `챌린저스N` 이면 챌린저스 캐릭터로 자동 판별된다.
    """
    try:
        basic = await nexon.character_basic(ocid)
    except NexonAPIError as exc:
        log.debug("레벨/월드 스냅샷 실패(무시) ocid=%s: %s", ocid, exc)
        return None, None
    world = basic.get("world_name")
    raw = basic.get("character_level")
    if raw is None:
        return None, world
    try:
        return int(raw), world
    except (TypeError, ValueError):
        return None, world


# ── 등록 (캐릭터 / 키) ────────────────────────────────────────────────────────


async def register_character(
    *,
    nexon: NexonClient,
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    nickname: str,
) -> CharacterRegisterResult:
    """캐릭터 등록. ocid 검증 → 레벨 스냅샷 → 상한 검사 → character upsert + 부모 자동 생성.

    같은 ocid 재등록은 닉/레벨 갱신(upsert)이라 상한에 안 걸린다. 새 ocid 가 상한(10) 초과면 거부.
    """
    ocid, err = await resolve_ocid(nexon, nickname)
    if ocid is None:
        return CharacterRegisterResult(ok=False, error=err)
    level, world = await _fetch_level_and_world(nexon, ocid)

    async with session_factory() as session:
        existing = set(
            (
                await session.execute(
                    select(Character.ocid).where(
                        Character.guild_id == guild_id,
                        Character.discord_user_id == discord_user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        is_new = ocid not in existing
        if is_new and len(existing) >= MAX_CHARACTERS_PER_USER:
            return CharacterRegisterResult(
                ok=False,
                error=(
                    f"캐릭터는 최대 {MAX_CHARACTERS_PER_USER}개까지 등록할 수 있어요."
                    " 같은 캐릭터를 다시 등록하면 닉/레벨만 갱신돼요."
                ),
            )

        # 부모 registration 자동 생성(키·대표는 건드리지 않음).
        await session.execute(
            pg_insert(Registration)
            .values(guild_id=guild_id, discord_user_id=discord_user_id)
            .on_conflict_do_nothing(index_elements=["guild_id", "discord_user_id"])
        )
        # 캐릭터 upsert — 같은 ocid 면 닉/레벨 갱신.
        await session.execute(
            pg_insert(Character)
            .values(
                guild_id=guild_id,
                discord_user_id=discord_user_id,
                ocid=ocid,
                maple_nickname=nickname,
                level=level,
                world=world,
            )
            .on_conflict_do_update(
                index_elements=["guild_id", "discord_user_id", "ocid"],
                set_={
                    "maple_nickname": nickname,
                    "level": level,
                    "world": world,  # 재등록 시 realm 신호 lazy 갱신(레거시 NULL 백필)
                    "updated_at": func.now(),
                },
            )
        )
        await session.commit()

    return CharacterRegisterResult(ok=True, nickname=nickname, level=level, ocid=ocid)


async def register_key(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    api_key: str,
) -> KeyRegisterResult:
    """개인 키 등록. 유효성 검증 + Fernet 암호화 → registration upsert(키만, 부모 자동 생성)."""
    api_key_encrypted, err = await verify_and_encrypt_key(nexon, cipher, api_key)
    if api_key_encrypted is None:
        return KeyRegisterResult(ok=False, error=err)

    async with session_factory() as session:
        await session.execute(
            pg_insert(Registration)
            .values(
                guild_id=guild_id,
                discord_user_id=discord_user_id,
                api_key_encrypted=api_key_encrypted,
            )
            .on_conflict_do_update(
                index_elements=["guild_id", "discord_user_id"],
                set_={
                    "api_key_encrypted": api_key_encrypted,
                    "updated_at": func.now(),
                },
            )
        )
        await session.commit()
    return KeyRegisterResult(ok=True)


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
    session: AsyncSession, guild_id: int, discord_user_id: int
) -> list[Character]:
    rows = (
        await session.execute(
            select(Character).where(
                Character.guild_id == guild_id,
                Character.discord_user_id == discord_user_id,
            )
        )
    ).scalars()
    return list(rows.all())


async def get_characters(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
) -> list[CharacterInfo]:
    """본인 캐릭터 목록(레벨 내림차순). 대표 1명은 is_representative=True (대표 해석 반영)."""
    async with session_factory() as session:
        chars = await _load_user_characters(session, guild_id, discord_user_id)
        reg = await session.get(Registration, (guild_id, discord_user_id))
    rep_ocid = reg.representative_ocid if reg is not None else None
    rep = pick_representative(chars, rep_ocid)
    rep_id = rep.ocid if rep is not None else None
    return [
        CharacterInfo(
            ocid=c.ocid,
            nickname=c.maple_nickname,
            level=c.level,
            is_representative=c.ocid == rep_id,
            world=c.world,
        )
        for c in sorted(chars, key=_auto_key)
    ]


async def set_representative(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    ocid: str,
) -> str | None:
    """대표 캐릭터 수동 지정. ocid 가 본인 캐릭터면 그 닉네임 반환, 아니면 None(설정 안 함)."""
    async with session_factory() as session:
        char = await session.get(Character, (guild_id, discord_user_id, ocid))
        if char is None:
            return None
        await session.execute(
            pg_insert(Registration)
            .values(
                guild_id=guild_id,
                discord_user_id=discord_user_id,
                representative_ocid=ocid,
            )
            .on_conflict_do_update(
                index_elements=["guild_id", "discord_user_id"],
                set_={"representative_ocid": ocid, "updated_at": func.now()},
            )
        )
        await session.commit()
        return char.maple_nickname


# ── 관리 허브: 삭제 · 대표 자동 복귀 · 키 삭제 (ADR-0023) ──────────────────────


async def delete_characters(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    ocids: Sequence[str],
) -> tuple[list[str], bool]:
    """본인 캐릭터 삭제. (지운 캐릭터 닉네임 목록, 스케줄러알림 구독 해제 여부).

    본인 것이 아닌 ocid 는 무시. 대표로 지정된 캐릭터를 지우면 대표 포인터를 NULL(자동=최고 레벨)로
    되돌린다. 남은 캐릭터가 0개가 되면 스케줄러알림 구독도 지운다(캐릭터 없이 매시 잡이 조용히
    건너뛰기만 하는 상태 방지 — 키 삭제와 같은 이유). 경험치 스냅샷은 남긴다 — 리더보드는 현재 등록
    캐릭터만 보고, 90일 prune 이 정리하며, 재등록 시 추이가 이어진다.
    """
    wanted = set(ocids)
    if not wanted:
        return [], False
    async with session_factory() as session:
        chars = await _load_user_characters(session, guild_id, discord_user_id)
        targets = [c for c in chars if c.ocid in wanted]
        if not targets:
            return [], False
        removed = [c.ocid for c in targets]
        await session.execute(
            delete(Character).where(
                Character.guild_id == guild_id,
                Character.discord_user_id == discord_user_id,
                Character.ocid.in_(removed),
            )
        )
        await session.execute(
            update(Registration)
            .where(
                Registration.guild_id == guild_id,
                Registration.discord_user_id == discord_user_id,
                Registration.representative_ocid.in_(removed),
            )
            .values(representative_ocid=None, updated_at=func.now())
        )
        unsubscribed = False
        if len(targets) == len(chars):  # 전부 삭제 → 키 필요 구독도 정리
            result = await session.execute(
                delete(SchedulerSubscription).where(
                    SchedulerSubscription.guild_id == guild_id,
                    SchedulerSubscription.discord_user_id == discord_user_id,
                )
            )
            unsubscribed = (result.rowcount or 0) > 0
        await session.commit()
    return [c.maple_nickname for c in targets], unsubscribed


async def reset_representative(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
) -> None:
    """대표 수동 지정 해제 → 자동(저장 레벨 최고) 선택으로 되돌린다."""
    async with session_factory() as session:
        await session.execute(
            update(Registration)
            .where(
                Registration.guild_id == guild_id,
                Registration.discord_user_id == discord_user_id,
            )
            .values(representative_ocid=None, updated_at=func.now())
        )
        await session.commit()


async def remove_personal_key(
    session_factory: async_sessionmaker[AsyncSession],
    cipher: KeyCipher,
    guild_id: int,
    discord_user_id: int,
) -> tuple[bool, bool]:
    """개인 키 삭제 + 그 계정의 이력 캐시 삭제 + 스케줄러알림 구독 해제. (키가 있었는지, 구독을 지웠는지).

    - 이력 캐시(`history_cache`)는 키에서 만든 계정 식별자로 묶여 있다(ADR-0024) → 그 계정 행을 지운다.
      "키를 지우면 그 계정 기록도 사라진다"는 기대와 맞추고, 섞인 옛 캐시도 키 삭제 → 재등록으로 해소된다.
      같은 키를 다른 서버에도 등록했다면 그 서버는 다음 조회 때 새로 받는다(데이터는 같은 계정 것이라 무해).
    - 스케줄러알림 구독을 남기면 매시 잡이 키 없음으로 조용히 건너뛰기만 해 유저는 알림이 왜 끊겼는지
      모른다 → 함께 지우고 안내한다. 캐릭터는 유지(스펙류는 키 없이 조회된다).
    """
    async with session_factory() as session:
        reg = await session.get(Registration, (guild_id, discord_user_id))
        had_key = reg is not None and reg.api_key_encrypted is not None
        if had_key:
            try:
                account_key = cipher.account_key(cipher.decrypt(reg.api_key_encrypted))
            except InvalidToken:  # 복호화 불가(마스터 키 불일치) — 키 삭제만 진행
                account_key = None
            if account_key is not None:
                await session.execute(
                    delete(HistoryCache).where(HistoryCache.account_key == account_key)
                )
            await session.execute(
                update(Registration)
                .where(
                    Registration.guild_id == guild_id,
                    Registration.discord_user_id == discord_user_id,
                )
                .values(api_key_encrypted=None, updated_at=func.now())
            )
        result = await session.execute(
            delete(SchedulerSubscription).where(
                SchedulerSubscription.guild_id == guild_id,
                SchedulerSubscription.discord_user_id == discord_user_id,
            )
        )
        await session.commit()
    return had_key, (result.rowcount or 0) > 0


# ── 키 기반 계정 동기화 (ADR-0025) ─────────────────────────────────────────────
#
# 넥슨 `character/list`(개인 키, 1콜)로 계정 캐릭터를 받아 등록 캐릭터와 ocid 로 대조한다:
#   등록됨+계정에 있음 → 닉·레벨·월드 자동 갱신 / 계정에만 있음 → 가져오기 후보 /
#   등록됨+계정에 없음 → 정리 제안(자동 삭제 안 함 — 다른 계정·닉 직접 등록 캐릭터일 수 있음).


@dataclass(frozen=True)
class AccountCharacter:
    """계정 캐릭터 1개(`character/list` 항목). 가져오기·갱신에 추가 넥슨 호출이 필요 없다."""

    ocid: str
    nickname: str
    world: str | None
    job: str | None
    level: int | None


@dataclass(frozen=True)
class SyncPlan:
    """계정 대조 결과. candidates 는 레벨 내림차순(기등록 제외)."""

    updates: list[AccountCharacter]  # 등록됨 + 계정에 있음 + 닉/레벨/월드가 바뀜
    candidates: list[AccountCharacter]  # 계정에만 있음 — 가져오기 후보
    missing: list[CharacterInfo]  # 등록됨 + 계정에 없음 — 정리 제안


def to_account_characters(raw: Sequence[dict]) -> list[AccountCharacter]:
    """`character/list` 항목 → AccountCharacter(순수). ocid·닉 없는 항목은 건너뛴다."""
    out: list[AccountCharacter] = []
    for item in raw:
        ocid, nickname = item.get("ocid"), item.get("character_name")
        if not ocid or not nickname:
            continue
        try:
            level = int(item["character_level"])
        except (KeyError, TypeError, ValueError):
            level = None
        out.append(
            AccountCharacter(
                ocid=str(ocid),
                nickname=str(nickname),
                world=item.get("world_name"),
                job=item.get("character_class"),
                level=level,
            )
        )
    return out


def plan_sync(
    registered: Sequence[CharacterInfo], account: Sequence[AccountCharacter]
) -> SyncPlan:
    """등록 캐릭터 ↔ 계정 캐릭터 ocid 대조(순수함수 — 단위테스트 대상)."""
    by_ocid = {c.ocid: c for c in account}
    registered_ocids = {c.ocid for c in registered}
    updates = []
    for r in registered:
        a = by_ocid.get(r.ocid)
        if a is None:
            continue
        if a.level is None:  # 목록 레벨을 못 읽음 — 저장된 레벨을 지우지 않는다
            a = replace(a, level=r.level)
        if (a.nickname, a.level, a.world) != (r.nickname, r.level, r.world):
            updates.append(a)
    candidates = sorted(
        (a for a in account if a.ocid not in registered_ocids),
        key=lambda a: (-(a.level or 0), a.nickname),
    )
    missing = [r for r in registered if r.ocid not in by_ocid]
    return SyncPlan(updates=updates, candidates=candidates, missing=missing)


async def fetch_account_characters(
    *,
    nexon: NexonClient,
    cipher: KeyCipher,
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
) -> tuple[list[AccountCharacter] | None, str | None]:
    """개인 키로 계정 캐릭터 조회. 성공 (목록, None) / 실패 (None, 사용자 메시지)."""
    async with session_factory() as session:
        reg = await session.get(Registration, (guild_id, discord_user_id))
    if reg is None or reg.api_key_encrypted is None:
        return None, "개인 키가 없어요. `/키등록`으로 먼저 등록해 주세요."
    try:
        api_key = cipher.decrypt(reg.api_key_encrypted)
    except InvalidToken:
        return None, "저장된 키를 읽지 못했어요. `/키등록`으로 다시 등록해 주세요."
    try:
        raw = await nexon.character_list(api_key)
    except NexonAPIError as exc:
        if exc.error_class is ErrorClass.AUTH_INVALID:
            return None, "API 키가 무효예요. `/키등록`으로 다시 등록해 주세요."
        log.warning("계정 캐릭터 조회 실패: %s", exc)
        return None, "넥슨 API 오류로 불러오지 못했어요. 잠시 후 다시 시도해 주세요."
    return to_account_characters(raw), None


async def apply_account_updates(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    updates: Sequence[AccountCharacter],
) -> None:
    """등록 캐릭터의 닉·레벨·월드를 계정 목록 값으로 갱신(목록 레벨은 실시간 — G0 ③)."""
    if not updates:
        return
    async with session_factory() as session:
        for a in updates:
            await session.execute(
                update(Character)
                .where(
                    Character.guild_id == guild_id,
                    Character.discord_user_id == discord_user_id,
                    Character.ocid == a.ocid,
                )
                .values(
                    maple_nickname=a.nickname,
                    level=a.level,
                    world=a.world,
                    updated_at=func.now(),
                )
            )
        await session.commit()


async def import_characters(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    picks: Sequence[AccountCharacter],
) -> tuple[list[str], int]:
    """고른 계정 캐릭터 일괄 등록(넥슨 호출 0). (등록한 닉 목록, 자리가 없어 못 넣은 수).

    상한(10)은 커밋 직전에 다시 센다 — 메뉴를 띄운 사이 다른 경로로 등록돼 자리가 줄었으면 앞에서부터
    남은 자리만큼만 넣는다. 이미 등록된 ocid 는 건너뛴다(중복 클릭·동시 등록).
    """
    async with session_factory() as session:
        existing = {
            c.ocid
            for c in await _load_user_characters(session, guild_id, discord_user_id)
        }
        fresh = [p for p in picks if p.ocid not in existing]
        room = max(MAX_CHARACTERS_PER_USER - len(existing), 0)
        chosen, skipped = fresh[:room], len(fresh[room:])
        if chosen:
            await session.execute(
                pg_insert(Registration)
                .values(guild_id=guild_id, discord_user_id=discord_user_id)
                .on_conflict_do_nothing(index_elements=["guild_id", "discord_user_id"])
            )
            await session.execute(
                pg_insert(Character)
                .values(
                    [
                        {
                            "guild_id": guild_id,
                            "discord_user_id": discord_user_id,
                            "ocid": p.ocid,
                            "maple_nickname": p.nickname,
                            "level": p.level,
                            "world": p.world,
                        }
                        for p in chosen
                    ]
                )
                .on_conflict_do_nothing(
                    index_elements=["guild_id", "discord_user_id", "ocid"]
                )
            )
            await session.commit()
    return [p.nickname for p in chosen], skipped


async def has_personal_key(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
) -> bool:
    """이 유저가 개인 키를 등록했는지(/캐릭터목록 표시용)."""
    async with session_factory() as session:
        reg = await session.get(Registration, (guild_id, discord_user_id))
    return reg is not None and reg.api_key_encrypted is not None


# ── 비교 대상(target) 해석 + ocid lazy 갱신 + 부분 성공 수집 (handoff §2·§4) ──
#
# 스펙류 비교 명령(/유니온·/스펙·/아이템)이 공유하는 머신. registration 이 대표 포인터를
# 소유하므로 여기 둔다. 유저별 대표 1명을 Target(닉·ocid)으로 산출한다.


@dataclass(frozen=True)
class Target:
    """비교 대상 1명(유저의 대표 캐릭터 스냅샷). ORM 분리 — 전달 계층이 자유롭게 쓴다."""

    guild_id: int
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
    """비교 대상 해석 — 유저별 대표 1명(CONTEXT.md 용어 '대상').

    user_ids 없으면 현재 서버 등록자 전원(각자 대표), 지정 시 그 유저들 중 캐릭터 보유자만.
    캐릭터 0개 유저(키만 등록 등)는 제외. user_ids 지정 시 입력 순서를 보존(비교 가독성).

    realm 지정 시 그 realm 캐릭터만으로 대표를 해석한다(결정 5 — 본서버 모드는 챌린저스 제외,
    챌린저스 모드는 챌린저스만). 그 realm 캐릭터가 없는 유저는 대상에서 빠진다(누수 0).
    """
    async with session_factory() as session:
        char_stmt = select(Character).where(Character.guild_id == guild_id)
        reg_stmt = select(
            Registration.discord_user_id, Registration.representative_ocid
        ).where(Registration.guild_id == guild_id)
        if user_ids is not None:
            ids = list(user_ids)
            char_stmt = char_stmt.where(Character.discord_user_id.in_(ids))
            reg_stmt = reg_stmt.where(Registration.discord_user_id.in_(ids))
        chars = (await session.execute(char_stmt)).scalars().all()
        rep_rows = (await session.execute(reg_stmt)).all()

    rep_by_user = {uid: rep_ocid for uid, rep_ocid in rep_rows}
    by_user: dict[int, list[Character]] = {}
    for c in chars:
        by_user.setdefault(c.discord_user_id, []).append(c)

    targets: list[Target] = []
    for uid, clist in by_user.items():
        rep = pick_representative(clist, rep_by_user.get(uid), realm)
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
    if user_ids is not None:
        order = {uid: i for i, uid in enumerate(user_ids)}
        targets.sort(key=lambda t: order.get(t.discord_user_id, len(order)))
    return targets


def _my_character_targets(
    characters: Sequence[Character],
    guild_id: int,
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
            guild_id=guild_id,
            discord_user_id=discord_user_id,
            nickname=c.maple_nickname,
            ocid=c.ocid,
            world=c.world,
        )
        for c in picked
    ]


async def get_my_character_targets(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    discord_user_id: int,
    ocids: Sequence[str] | None = None,
) -> list[Target]:
    """솔로 비교(`/내캐릭터`) 대상 해석 — 이 유저의 등록 캐릭터를 캐릭터당 Target 1개로.

    realm 필터 없음(본인 캐릭끼리라 공정성 전제가 없음 — ADR-0018 결정 7, 챌린저스 혼합).
    기존 Target 을 그대로 재사용하므로 비교 렌더 경로가 무수정으로 받는다.
    """
    async with session_factory() as session:
        chars = await _load_user_characters(session, guild_id, discord_user_id)
    return _my_character_targets(chars, guild_id, discord_user_id, ocids)


def _guild_character_targets(
    characters: Sequence[Character], realm: Realm | None = None
) -> list[Target]:
    """길드 캐릭터 목록 → 캐릭터당 Target 1개(순수함수 — 단위테스트 대상).

    realm 지정 시 그 realm 캐릭터만. 정렬 = (유저, ocid) 오름차순 — 수집(넥슨 콜) 순서 결정성.
    """
    pool = [c for c in characters if realm is None or in_realm(c.world, realm)]
    return [
        Target(
            guild_id=c.guild_id,
            discord_user_id=c.discord_user_id,
            nickname=c.maple_nickname,
            ocid=c.ocid,
            world=c.world,
        )
        for c in sorted(pool, key=lambda c: (c.discord_user_id, c.ocid))
    ]


async def get_all_character_targets(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    realm: Realm | None = None,
) -> list[Target]:
    """경험치 **수집** 대상 해석 — 길드의 등록 캐릭터 전부, 캐릭터당 Target 1개(ADR-0018 결정 5).

    표시 경로(서버 리더보드)는 여전히 `get_targets`(유저별 대표 1명)다 — 이 함수는 매일
    수집·백필 전용. realm 지정 시 그 realm 캐릭터만(`/경험치` 온디맨드가 그 realm 만 워밍),
    미지정 = 전 캐릭터(매일 10시 잡).
    """
    async with session_factory() as session:
        chars = (
            (
                await session.execute(
                    select(Character).where(Character.guild_id == guild_id)
                )
            )
            .scalars()
            .all()
        )
    return _guild_character_targets(chars, realm)


# ── 닉네임 직접 지정 (ADR-0021) ───────────────────────────────────────────────
#
# 비교 명령의 `닉네임` 파라미터. 이 서버 등록 캐릭터와 일치하면 그 캐릭터(소유자 태그·비대표 지정),
# 아니면 `/id` 로 해석한 **게스트 대상**(미등록 캐릭터, 비저장, discord_user_id=0).

GUEST_USER_ID = 0  # 게스트 대상 표식 — 디스코드 스노우플레이크에 0 없음


def is_guest(target: Target) -> bool:
    """미등록 캐릭터를 닉네임으로 지정한 게스트 대상인가(ADR-0021)."""
    return target.discord_user_id == GUEST_USER_ID


def _match_nicknames(
    characters: Sequence[Character], nicknames: Sequence[str]
) -> dict[str, Target]:
    """등록 캐릭터 중 닉 일치(대소문자 무시) → {소문자 닉: Target}(순수함수 — 단위테스트 대상).

    같은 닉이 여럿이면(서버 내 닉 중복 허용) (유저, ocid) 오름차순 첫 행. 대표 여부·realm 무관 —
    닉 지정은 명시적 의도라 그 캐릭터를 그대로 쓴다.
    """
    wanted = {n.lower() for n in nicknames}
    matched: dict[str, Target] = {}
    for c in sorted(characters, key=lambda c: (c.discord_user_id, c.ocid)):
        key = c.maple_nickname.lower()
        if key in wanted and key not in matched:
            matched[key] = Target(
                guild_id=c.guild_id,
                discord_user_id=c.discord_user_id,
                nickname=c.maple_nickname,
                ocid=c.ocid,
                world=c.world,
                level=c.level,
            )
    return matched


async def find_guild_characters_by_nicknames(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    nicknames: Sequence[str],
) -> dict[str, Target]:
    """이 서버 등록 캐릭터 중 닉 일치분 → {소문자 닉: Target}. 넥슨 호출 없음."""
    if not nicknames:
        return {}
    lowered = [n.lower() for n in nicknames]
    async with session_factory() as session:
        chars = (
            (
                await session.execute(
                    select(Character).where(
                        Character.guild_id == guild_id,
                        func.lower(Character.maple_nickname).in_(lowered),
                    )
                )
            )
            .scalars()
            .all()
        )
    return _match_nicknames(chars, nicknames)


async def search_guild_nicknames(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    needle: str,
    *,
    limit: int = 25,
) -> list[str]:
    """이 서버 등록 캐릭터 닉네임 부분일치(대소문자 무시) — 닉네임 자동완성용(ADR-0027).

    레벨 높은 순, 상한 25(디스코드 자동완성 상한). 넥슨 호출 없음.
    """
    stmt = select(Character.maple_nickname).where(Character.guild_id == guild_id)
    if needle:
        stmt = stmt.where(
            func.lower(Character.maple_nickname).contains(
                needle.lower(), autoescape=True
            )
        )
    stmt = stmt.order_by(
        Character.level.desc().nulls_last(), Character.maple_nickname
    ).limit(limit)
    async with session_factory() as session:
        return list((await session.execute(stmt)).scalars().all())


GUEST_NOT_FOUND = "캐릭터를 찾을 수 없어요. 닉네임을 확인해 주세요."


async def resolve_guest_target(
    nexon: NexonClient,
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    nickname: str,
    *,
    command: str | None = None,
) -> TargetOutcome:
    """미등록 닉 → 게스트 Target(`/id` 1콜). 실패면 부분성공 행(ocid 빈 Target + error).

    가용성 오류(장애·타임아웃·rate limit 등)는 `_fetch_one` 과 같은 기준으로 error_log 에 적재한다
    (운영 요약 집계 — 게스트라 discord_user_id 없음).
    """
    if len(nickname) > MAX_NICKNAME_LENGTH:
        return TargetOutcome(
            target=Target(
                guild_id=guild_id,
                discord_user_id=GUEST_USER_ID,
                nickname=nickname[:MAX_NICKNAME_LENGTH] + "…",
                ocid="",
            ),
            error=GUEST_NOT_FOUND,
        )
    try:
        ocid = await nexon.get_ocid(nickname)
    except NexonAPIError as exc:
        log_type = to_error_log_type(exc.error_class)
        if log_type is not None:
            await error_log.record(
                session_factory,
                error_type=log_type,
                command=command,
                guild_id=guild_id,
                discord_user_id=None,
                detail=f"{exc.code}: {exc.message}"[:500],
            )
        error = (
            GUEST_NOT_FOUND
            if exc.error_class in _STALE_OCID
            else classify_target_error(exc)
        )
        return TargetOutcome(
            target=Target(
                guild_id=guild_id,
                discord_user_id=GUEST_USER_ID,
                nickname=nickname,
                ocid="",
            ),
            error=error,
        )
    return TargetOutcome(
        target=Target(
            guild_id=guild_id,
            discord_user_id=GUEST_USER_ID,
            nickname=nickname,
            ocid=ocid,
        )
    )


async def refresh_ocid(
    session_factory: async_sessionmaker[AsyncSession],
    nexon: NexonClient,
    target: Target,
) -> str | None:
    """닉 → ocid 재조회 후 DB 갱신(handoff §4 lazy 갱신). 성공 시 새 ocid, 실패 시 None.

    대표 캐릭터의 ocid(character PK) 를 갱신하고, 대표 포인터가 옛 ocid 를 가리켰다면 함께 정합한다.
    닉 자체가 사라졌으면(닉 변경) get_ocid 가 NexonAPIError → None 반환.
    """
    try:
        new_ocid = await nexon.get_ocid(target.nickname)
    except NexonAPIError:
        return None
    if new_ocid and new_ocid != target.ocid:
        async with session_factory() as session:
            await session.execute(
                update(Character)
                .where(
                    Character.guild_id == target.guild_id,
                    Character.discord_user_id == target.discord_user_id,
                    Character.ocid == target.ocid,
                )
                .values(ocid=new_ocid, updated_at=func.now())
            )
            await session.execute(
                update(Registration)
                .where(
                    Registration.guild_id == target.guild_id,
                    Registration.discord_user_id == target.discord_user_id,
                    Registration.representative_ocid == target.ocid,
                )
                .values(representative_ocid=new_ocid, updated_at=func.now())
            )
            await session.commit()
    return new_ocid


_STALE_OCID = (ErrorClass.INVALID_PARAM, ErrorClass.INVALID_ID)


def classify_target_error(exc: NexonAPIError) -> str:
    """넥슨 에러 → 대상별 사용자 메시지(부분 성공 행). 순수함수 — 단위테스트 대상."""
    cls = exc.error_class
    if cls is ErrorClass.DATA_NOT_READY:
        return "아직 데이터가 준비되지 않았어요(전일 미생성)."
    if cls is ErrorClass.AUTH_INVALID:
        return "조회 권한 오류가 발생했어요."
    if cls in (ErrorClass.RATE_LIMIT, ErrorClass.TIMEOUT, ErrorClass.NEXON_API):
        return "넥슨 API 오류로 조회하지 못했어요. 잠시 후 다시 시도해 주세요."
    # INVALID_PARAM/INVALID_ID(스테일 ocid 복구 실패 포함)·UNKNOWN
    return "조회에 실패했어요. 닉네임/등록 상태를 확인해 주세요."


async def _fetch_one(
    nexon: NexonClient,
    session_factory: async_sessionmaker[AsyncSession],
    target: Target,
    command: str,
    fetch: Callable[[str], Awaitable[Any]],
) -> TargetOutcome:
    """대상 1명 조회. 캐싱 ocid → 실패 시 닉 재조회 1회 → 재시도 → 분류/적재."""
    ocid = target.ocid
    refreshed = False
    while True:
        try:
            data = await fetch(ocid)
            return TargetOutcome(target=target, data=data)
        except NexonAPIError as exc:
            # 0) 게스트(미등록 닉 지정)는 방금 /id 로 받은 ocid — 재조회·DB 갱신 대상이 아님
            if exc.error_class in _STALE_OCID and is_guest(target):
                return TargetOutcome(target=target, error=GUEST_NOT_FOUND)
            # 1) 스테일 ocid(없는 닉/잘못된 ocid=OPENAPI00004) → 닉 재조회 1회
            if exc.error_class in _STALE_OCID and not refreshed:
                refreshed = True
                new_ocid = await refresh_ocid(session_factory, nexon, target)
                if new_ocid is not None:
                    ocid = new_ocid
                    continue
                return TargetOutcome(
                    target=target,
                    error="닉 변경 가능성이 있어요. `/캐릭터등록`으로 닉네임을 갱신해 주세요.",
                )
            # 2) 하드 실패 → (적재 대상이면) error_log + 사용자 메시지
            log_type = to_error_log_type(exc.error_class)
            if log_type is not None:
                await error_log.record(
                    session_factory,
                    error_type=log_type,
                    command=command,
                    guild_id=target.guild_id,
                    discord_user_id=None
                    if is_guest(target)
                    else target.discord_user_id,
                    target_ocid=ocid,
                    detail=f"{exc.code}: {exc.message}"[:500],
                )
            return TargetOutcome(target=target, error=classify_target_error(exc))


async def fetch_each(
    *,
    targets: Sequence[Target],
    nexon: NexonClient,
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
            await _fetch_one(nexon, session_factory, target, command, fetch)
        )
    return outcomes
