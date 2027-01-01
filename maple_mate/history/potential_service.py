"""잠재(큐브+메소재설정) 이력 페치·캐시 (전달-무관). discord/http 타입 비의존.

레전드리 소식(`news/enhance.py`)이 쓴다. 스타포스(service.py)와 쌍둥이 구조이나 두 엔드포인트를
합산한다 — `history/cube` + `history/potential` 둘 다 페치(캐시 type 둘).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..registration.key_state import hold_key, watch
from .cache import is_cache_fresh
from .models import HistoryCache
from .service import HistoryTarget

log = logging.getLogger(__name__)

CUBE_TYPE = "cube"
RESET_TYPE = "potential_reset"

# 잠재 등급 순서(낮음→높음)
GRADE_ORDER = {"레어": 1, "에픽": 2, "유니크": 3, "레전드리": 4}


# ── 파싱 dataclass (frozen, 순수) ──────────────────────────────────────────


@dataclass(frozen=True)
class CubeRecord:
    """큐브 사용 1건(집계용 스냅샷). before/after 는 잠재옵션 등급 목록(등급 내림차순)."""

    cube_type: str
    item_level: int
    item_part: str
    target_item: str
    result: str  # "성공"/"실패"
    pot_grade: str  # potential_option_grade(잠재)
    add_grade: str  # additional_potential_option_grade(에디)
    before_pot: tuple[str, ...]
    after_pot: tuple[str, ...]
    before_add: tuple[str, ...]
    after_add: tuple[str, ...]
    date_create: str
    character_name: str = ""  # 계정 전체 기록에서 누구의 것인지
    # 굴린 쪽 잠재의 (등급, 옵션의 글). 같은 아이템인지 이어 볼 때 쓴다(`news/rolls.py`)
    before_lines: tuple[tuple[str, str], ...] = ()
    after_lines: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ResetRecord:
    """메소 잠재 재설정 1건. 큐브와 거의 동일하나 cube_type 대신 potential_type."""

    potential_type: str  # "잠재능력"/"에디셔널 잠재능력"
    item_level: int
    item_part: str
    target_item: str
    result: str
    pot_grade: str
    add_grade: str
    before_pot: tuple[str, ...]
    after_pot: tuple[str, ...]
    before_add: tuple[str, ...]
    after_add: tuple[str, ...]
    date_create: str
    character_name: str = ""  # 계정 전체 기록에서 누구의 것인지
    # 굴린 쪽 잠재의 (등급, 옵션의 글). 같은 아이템인지 이어 볼 때 쓴다(`news/rolls.py`)
    before_lines: tuple[tuple[str, str], ...] = ()
    after_lines: tuple[tuple[str, str], ...] = ()


# ── 잠재 종류 판정 (단일 출처, ADR-0015) ────────────────────────────────────
#
# 잠재는 잠재능력(pot)/에디셔널 잠재능력(add) 두 종류다. 큐브는 cube_type, 메소 재설정은
# potential_type 에 종류가 담긴다.

POTENTIAL_KIND = "잠재능력"
ADDITIONAL_KIND = "에디셔널 잠재능력"


def _kind(label: str) -> str:
    return ADDITIONAL_KIND if "에디" in label else POTENTIAL_KIND


def _kind_of(record: "CubeRecord | ResetRecord") -> str:
    """레코드가 굴린 잠재 종류. 큐브는 cube_type, 메소 재설정은 potential_type 으로 판정."""
    label = (
        record.cube_type if isinstance(record, CubeRecord) else record.potential_type
    )
    return _kind(label)


def _grades(options: object) -> tuple[str, ...]:
    """넥슨 옵션 배열 → 등급 문자열 튜플. 이상치(비-dict/비-list)는 건너뜀."""
    if not isinstance(options, list):
        return ()
    return tuple(o.get("grade", "") for o in options if isinstance(o, dict))


def _lines(record: dict, side: str, label: str) -> tuple[tuple[str, str], ...]:
    """label 이 굴린 쪽 잠재의 (등급, 옵션의 글). side = before / after."""
    prefix = "additional_" if _kind(label) == ADDITIONAL_KIND else ""
    options = record.get(f"{side}_{prefix}potential_option")
    if not isinstance(options, list):
        return ()
    return tuple(
        (o.get("grade") or "", o.get("value") or "")
        for o in options
        if isinstance(o, dict)
    )


def _int(value: object) -> int:
    try:
        return int(value)  # type: ignore[arg-type]
    except (ValueError, TypeError):
        return 0


# 큐브 이력에 섞여 오는 특수 재화 재설정(넥슨 2026-09-17 — "큐브 및 특수 재화 사용 결과 조회").
# 펄스 인핸서는 어센던트 펄스 링 전용 재화라 큐브로 세지 않는다(실측 cube_type).
_NON_CUBE_TYPES = frozenset({"펄스 인핸서"})


def parse_cube_records(records: Sequence[dict]) -> list[CubeRecord]:
    """넥슨 cube 레코드 → CubeRecord 목록(계정 전체, 순수). character_name 보존.

    특수 재화 재설정(_NON_CUBE_TYPES, 펄스 인핸서)은 큐브가 아니라 제외한다.
    """
    out: list[CubeRecord] = []
    for r in records:
        if r.get("cube_type", "") in _NON_CUBE_TYPES:
            continue
        out.append(
            CubeRecord(
                cube_type=r.get("cube_type", ""),
                item_level=_int(r.get("item_level")),
                item_part=r.get("item_equipment_part", ""),
                target_item=r.get("target_item", ""),
                result=r.get("item_upgrade_result", ""),
                pot_grade=r.get("potential_option_grade", ""),
                add_grade=r.get("additional_potential_option_grade", ""),
                before_pot=_grades(r.get("before_potential_option")),
                after_pot=_grades(r.get("after_potential_option")),
                before_add=_grades(r.get("before_additional_potential_option")),
                after_add=_grades(r.get("after_additional_potential_option")),
                date_create=r.get("date_create", ""),
                character_name=r.get("character_name", ""),
                before_lines=_lines(r, "before", r.get("cube_type", "")),
                after_lines=_lines(r, "after", r.get("cube_type", "")),
            )
        )
    return out


def parse_reset_records(records: Sequence[dict]) -> list[ResetRecord]:
    """넥슨 potential 레코드 → ResetRecord 목록(계정 전체, 순수). character_name 보존."""
    out: list[ResetRecord] = []
    for r in records:
        out.append(
            ResetRecord(
                potential_type=r.get("potential_type", ""),
                item_level=_int(r.get("item_level")),
                item_part=r.get("item_equipment_part", ""),
                target_item=r.get("target_item", ""),
                result=r.get("item_upgrade_result", ""),
                pot_grade=r.get("potential_option_grade", ""),
                add_grade=r.get("additional_potential_option_grade", ""),
                before_pot=_grades(r.get("before_potential_option")),
                after_pot=_grades(r.get("after_potential_option")),
                before_add=_grades(r.get("before_additional_potential_option")),
                after_add=_grades(r.get("after_additional_potential_option")),
                date_create=r.get("date_create", ""),
                character_name=r.get("character_name", ""),
                before_lines=_lines(r, "before", r.get("potential_type", "")),
                after_lines=_lines(r, "after", r.get("potential_type", "")),
            )
        )
    return out


# ── 페치 + 캐시 (type 둘: cube / potential_reset) ──────────────────────────


async def _cached(
    session_factory: async_sessionmaker[AsyncSession],
    account_key: str,
    cache_type: str,
    query_date: date,
    now: datetime,
) -> list[dict] | None:
    """캐시가 신선하면 그 날짜·type 의 레코드 목록, 아니면 None."""
    async with session_factory() as session:
        row = await session.get(HistoryCache, (account_key, cache_type, query_date))
    if row is None or not is_cache_fresh(query_date, row.fetched_at, now):
        return None
    page = row.payload.get(cache_type) if isinstance(row.payload, dict) else None
    return page if isinstance(page, list) else []


async def _store(
    session_factory: async_sessionmaker[AsyncSession],
    account_key: str,
    cache_type: str,
    query_date: date,
    records: list[dict],
    now: datetime,
    target: HistoryTarget,
) -> None:
    """history_cache upsert(payload={type: records}, fetched_at 갱신). 받는 사이 키를 바꾸거나 지웠으면 적지 않는다."""
    async with session_factory() as session:
        if not await hold_key(
            session, target.discord_user_id, target.api_key_encrypted
        ):
            return
        stmt = (
            pg_insert(HistoryCache)
            .values(
                account_key=account_key,
                type=cache_type,
                date=query_date,
                payload={cache_type: records},
                fetched_at=now,
            )
            .on_conflict_do_update(
                index_elements=["account_key", "type", "date"],
                set_={"payload": {cache_type: records}, "fetched_at": now},
            )
        )
        await session.execute(stmt)
        await session.commit()


async def fetch_potential_records(
    deps: Deps,
    target: HistoryTarget,
    dates: Sequence[date],
    *,
    now: datetime | None = None,
) -> tuple[list[CubeRecord], list[ResetRecord]]:
    """기간 내 등록 캐릭터의 (큐브, 메소재설정) 기록. 날짜·type별 캐시 → 미스 시 개인 키 호출.

    target.api_key_encrypted 가 있어야 한다(호출자가 키 미등록 분리). 하드 실패는
    NexonAPIError 로 전파(명령 계층이 대상별 부분 성공 처리). fetch_starforce_records 패턴 차용.
    """
    if target.api_key_encrypted is None:
        raise ValueError("개인 키 없는 대상은 호출 전 분리해야 합니다")
    now = now or datetime.now(timezone.utc)
    api_key = deps.cipher.decrypt(target.api_key_encrypted)
    account_key = deps.cipher.account_key(api_key)  # 캐시 이름표 = 키(계정), ADR-0024

    cube_raw: list[dict] = []
    reset_raw: list[dict] = []
    for query_date in dates:
        date_iso = query_date.isoformat()

        cached_cube = await _cached(
            deps.session_factory, account_key, CUBE_TYPE, query_date, now
        )
        if cached_cube is None:
            async with watch(
                deps.session_factory, target.discord_user_id, target.api_key_encrypted
            ):
                cached_cube = await deps.nexon.cube_history(api_key, date_iso)
            await _store(
                deps.session_factory,
                account_key,
                CUBE_TYPE,
                query_date,
                cached_cube,
                now,
                target,
            )
        cube_raw.extend(cached_cube)

        cached_reset = await _cached(
            deps.session_factory, account_key, RESET_TYPE, query_date, now
        )
        if cached_reset is None:
            async with watch(
                deps.session_factory, target.discord_user_id, target.api_key_encrypted
            ):
                cached_reset = await deps.nexon.potential_history(api_key, date_iso)
            await _store(
                deps.session_factory,
                account_key,
                RESET_TYPE,
                query_date,
                cached_reset,
                now,
                target,
            )
        reset_raw.extend(cached_reset)

    return (
        parse_cube_records(cube_raw),  # 계정 전체(닉 필터 없음)
        parse_reset_records(reset_raw),
    )


# ── 등급 (순수) ────────────────────────────────────────────────────────────


def _from_grade(before_pot: tuple[str, ...]) -> str | None:
    """등업 전 등급(from) = before 잠재옵션의 최고 등급. 알 수 없으면 None."""
    valid = [g for g in before_pot if g in GRADE_ORDER]
    if not valid:
        return None
    return max(valid, key=lambda g: GRADE_ORDER[g])
