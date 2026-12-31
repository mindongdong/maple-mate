"""경험치 리더보드 페치·집계·prune·백필 (전달-무관). discord/apscheduler 비의존.

- fetch_and_store: 대상별 character/basic(ocid, D-1) → 스냅샷 upsert(미준비는 스킵, ADR-0020).
- backfill: 과거 ~8일 중 빈 날만 멱등 적재(매 실행 호출 — 캐릭터(ocid)별 공백 자가복구).
- build_rows: 순수 — (레벨, 레벨내 exp%) 내림차순 정렬·순위 부여·미준비 제외 카운트(_rank_key).
- live_levels/with_live_levels/append_live_point: 표시 레벨을 character/basic 라이브(최신)로 덮어쓰기.
- sample_dates/history_progress: 그래프 기간(기본 30일)의 달력 앵커 샘플 날짜 → 캐릭터별 진행도 시계열.
- prune_old_snapshots: snapshot_date 가 90일 경과한 행 삭제(09:00 운영 잡 편승).

스냅샷 키 = (discord_user_id, ocid, snapshot_date) — 캐릭터(ocid) 차원 포함(ADR-0018), 서버와 무관(ADR-0035).
조회는 대상 캐릭터의 ocid 로 거른다.
집계·매칭 키도 전부 ocid 다(labels = ocid → 표시 라벨) — 같은 유저의 캐릭터 N개가 한 판에 나온다.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..error_log import service as error_log
from ..nexon.errors import NexonAPIError, to_error_log_type
from ..nexon.recent import Recent
from ..registration.realm import Realm, realm_of
from ..registration.service import Target
from .models import UserExpSnapshot

log = logging.getLogger(__name__)

KST = timezone(timedelta(hours=9))

# 백필 일수(작업지시서 Q11) — 과거 ~8일 창. 매 실행 빈 날만 멱등 적재(realm 별 공백 자가복구).
BACKFILL_DAYS = 8
# 그래프 기간(일) → 샘플 간격(일). 긴 기간은 달력 앵커 샘플 날짜만 조회·표시한다
# (docs/exp-period-work-order.md D6 — 30일 = 3일 간격 ~11점, 콜·마커 과밀 절감).
PERIOD_STEPS = {30: 3, 14: 2, 7: 1}
# 기본 기간(명령 무지정) — 고레벨의 완만한 상승이 보이도록 30일(D5).
DEFAULT_PERIOD_DAYS = 30
# 스냅샷 보존 일수(작업지시서 Q12) — 09:00 운영 잡에 편승해 prune.
RETENTION_DAYS = 90
# 사람이 누른 조회가 채우지 못한 날을 다시 묻기까지(초). 매일 잡은 보지 않는다.
_UNFILLED_FOR = 300.0
_unfilled: Recent[bool] = Recent()  # (ocid, 날짜)


@dataclass(frozen=True)
class LeaderRow:
    """순위표 1행(전달 계층이 표로 렌더).

    ocid 는 라이브 레벨 덮어쓰기(with_live_levels)의 매칭 키(캐릭터 차원, ADR-0018 —
    한 유저의 캐릭터 N행이라 유저 키로는 구분 불가). nickname 은 표시 라벨
    (캐릭터 닉). exp_rate 는 레벨 내 경험치 백분율(있을 때만
    'Lv.287 (45.2%)'). level·exp_rate 는 표시 시 character/basic 라이브 값으로 덮어써진다.
    """

    ocid: str
    rank: int
    nickname: str
    level: int
    exp_rate: float | None


def yesterday_kst(now: datetime) -> date:
    """발송 기준일 D-1(KST). 누적은 D-1 마감값(작업지시서 기준일 라벨)."""
    return now.astimezone(KST).date() - timedelta(days=1)


def snapshot_cutoff(now: datetime) -> date:
    """prune 기준일(오늘 KST − 90일). snapshot_date 가 이 값 **미만**인 행이 삭제 대상(순수)."""
    return now.astimezone(KST).date() - timedelta(days=RETENTION_DAYS)


# ── 페치·적재 (전달-무관) ───────────────────────────────────────────────────


async def _upsert_snapshot(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    discord_user_id: int,
    ocid: str,
    snapshot_date: date,
    realm: str,
    character_level: int,
    exp_rate: float | None,
) -> None:
    """character/basic 응답 1건 → (user, ocid, date) 스냅샷 upsert(재실행 시 최신값 덮어씀).

    realm 은 캐릭터 world 에서 파생된 디스크리미넌트(본서버/챌린저스) — PK 에서 강등된 일반
    컬럼이라 set_ 에도 포함해 최신 판정을 따라간다(ADR-0018).
    """
    async with session_factory() as session:
        stmt = (
            pg_insert(UserExpSnapshot)
            .values(
                discord_user_id=discord_user_id,
                ocid=ocid,
                snapshot_date=snapshot_date,
                realm=realm,
                character_level=character_level,
                exp_rate=exp_rate,
            )
            .on_conflict_do_update(
                index_elements=["discord_user_id", "ocid", "snapshot_date"],
                set_={
                    "realm": realm,
                    "character_level": character_level,
                    "exp_rate": exp_rate,
                    "fetched_at": func.now(),
                },
            )
        )
        await session.execute(stmt)
        await session.commit()


async def _fetch_one_day(
    deps: Deps,
    target: Target,
    snapshot_date: date,
) -> bool:
    """대상 1명의 1일치 character/basic(date) 조회→upsert. 미준비는 False(스킵), 성공은 True.

    단일 소스 = character/basic — 레벨과 레벨 내 exp% 가 **같은 시점**(그날 마감) 값이라 그래프
    progress(레벨+exp%/100)의 두 성분이 정합한다(ADR-0020). 종전 주 소스 ranking/overall 의
    레벨은 하루 뒤처진 값(그날 아침 발표 = 전날 마감 집계)이라, 레벨업 날 exp% 리셋과 짝지어져
    가짜 하락점을 만들었다. 실패한 날은 행을 만들지 않는다 — 멱등 backfill 이 다음 실행에서 그
    빈 날을 재시도해 자가복구한다(exp_rate=None 행을 남기던 종전 구조는 결손이 영구였다).
    넥슨 장애(타임아웃·429·5xx)·앱키 실패만 error_log.record, 미준비(00009)는 조용히 스킵.
    """
    date_iso = snapshot_date.isoformat()
    try:
        basic = await deps.nexon.character_basic(target.ocid, date_iso)
    except NexonAPIError as exc:
        log_type = to_error_log_type(exc.error_class)
        if (
            log_type is not None
        ):  # 넥슨 가용성·앱키 실패만 적재(미준비/잘못된 파라미터는 제외)
            await error_log.record(
                deps.session_factory,
                error_type=log_type,
                command="경험치",
                guild_id=target.guild_id,
                discord_user_id=target.discord_user_id,
                target_ocid=target.ocid,
                detail=f"{date_iso} {exc.code}: {exc.message}"[:500],
            )
        return False
    raw_level = basic.get("character_level")
    if raw_level is None:  # 응답형 이상 → 그날 그 캐릭 제외(에러 아님)
        return False
    raw_rate = basic.get("character_exp_rate")
    try:
        exp_rate = float(raw_rate) if raw_rate is not None else None
    except (TypeError, ValueError):
        log.debug(
            "character_exp_rate 파싱 실패(exp_rate 생략) ocid=%s raw=%r",
            target.ocid,
            raw_rate,
        )
        exp_rate = None
    await _upsert_snapshot(
        deps.session_factory,
        discord_user_id=target.discord_user_id,
        ocid=target.ocid,
        snapshot_date=snapshot_date,
        realm=realm_of(
            target.world
        ).value,  # 캐릭터 world → realm 디스크리미넌트(ADR-0009)
        character_level=int(raw_level),
        exp_rate=exp_rate,
    )
    return True


async def fetch_and_store(
    deps: Deps,
    targets: Sequence[Target],
    date_iso: str,
) -> int:
    """대상 전원의 date 스냅샷 조회→upsert. 미준비로 건너뛴 대상 수(스킵 카운트) 반환."""
    snapshot_date = date.fromisoformat(date_iso)
    skipped = 0
    for target in targets:
        stored = await _fetch_one_day(deps, target, snapshot_date)
        if not stored:
            skipped += 1
    return skipped


async def _existing_dates(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    ocid: str,
    dates: Sequence[date],
) -> set[date]:
    """캐릭터 1개(ocid)에 이미 적재된 snapshot_date 집합(백필 중복 콜 방지).

    멱등 판정 키 = 날짜×ocid(ADR-0018). ocid 가 캐릭터를 유일하게 집으므로 종전의 realm
    필터(dual-realm 대표가 서로의 빈 날을 가리는 구멍 방지)는 자연히 포섭된다.
    """
    async with session_factory() as session:
        stmt = select(UserExpSnapshot.snapshot_date).where(
            UserExpSnapshot.discord_user_id == discord_user_id,
            UserExpSnapshot.ocid == ocid,
            UserExpSnapshot.snapshot_date.in_(list(dates)),
        )
        rows = (await session.execute(stmt)).scalars().all()
    return set(rows)


async def backfill(
    deps: Deps,
    targets: Sequence[Target],
    days: int = BACKFILL_DAYS,
    *,
    dates: Sequence[date] | None = None,
    pressed: bool = False,
) -> None:
    """과거 D-1~D-`days`(또는 지정한 `dates`) 중 **빈 날만** 대상별로 적재(멱등 — 이미 있으면 건너뜀).

    `dates` 는 그래프 기간의 샘플 날짜(`sample_dates`) — 순위용 최근 8일과 별개로, 표시 대상의
    긴 기간 이력만 달력 앵커 날짜로 채운다(작업지시서 D7 ②). 이때는 **최신 → 과거**로 조회하다
    첫 실패에서 그 캐릭터를 멈춘다: 실패한 날은 행이 안 생겨(ADR-0020) 캐릭터 생성 전·데이터 없는
    과거 날짜가 매 호출 재조회되는 것을 막는다(헛콜 ≤ 캐릭터당 1). 일시 장애였다면 다음 호출이
    그 날부터 다시 시도해 자가복구한다.

    매 실행 호출해도 안전하다(작업지시서 Q11 의 '첫 실행 1회' 게이트 폐기) — _existing_dates 가
    캐릭터(ocid)별로 이미 있는 날을 빼므로 정상 상태(8일 다 참)엔 넥슨 콜 0건이고, 빈 날(봇
    미가동·뒤늦게 추가된 캐릭터·일시 실패로 못 만든 행)만 채워 공백이 자가복구된다. 과거일도
    character/basic(date) 로 그날 마감 (레벨, exp%) 를 수집한다(_fetch_one_day 단일 경로,
    ADR-0020). 미준비·넥슨 장애는 _fetch_one_day 가 처리.

    pressed = 사람이 누른 조회. 방금 채우지 못한 날은 잠깐 다시 묻지 않는다.
    """
    stop_at_gap = dates is not None
    if dates is None:
        today = datetime.now(KST).date()
        dates = [today - timedelta(days=d) for d in range(1, days + 1)]
    else:
        dates = sorted(dates, reverse=True)  # 최신 → 과거(첫 실패에서 멈춤)
    for target in targets:
        existing = await _existing_dates(
            deps.session_factory,
            target.discord_user_id,
            target.ocid,  # 멱등 판정 = 날짜×캐릭터(ADR-0018)
            dates,
        )
        for snapshot_date in dates:
            if snapshot_date in existing:
                continue
            key = target.ocid, snapshot_date
            stored = False
            if not (pressed and _unfilled.get(key)):
                stored = await _fetch_one_day(deps, target, snapshot_date)
                if pressed and not stored:
                    _unfilled.put(key, True, _UNFILLED_FOR)
            if not stored and stop_at_gap:
                break


# ── 조회 + 순수 집계 ────────────────────────────────────────────────────────


async def latest_snapshot_date(
    session_factory: async_sessionmaker[AsyncSession],
    ocids: Sequence[str],
    on_or_before: date,
    realm: Realm | None = None,
) -> date | None:
    """대상 캐릭터들의 가장 최근 스냅샷 일자(≤ on_or_before). 스냅샷 0건이면 None.

    넥슨 전일 데이터는 "다음날 오전 1시 이후" 생성이지만 경계가 soft 라(01:10 에도 미준비
    실측 — docs/api/README.md) 자정~생성 사이엔 D-1 행이 없다. 유니온의 D-2 폴백과 같은
    취지로, 게이트·표시 기준일을 특정 시각 가정 없이 '가장 최근 있는 날'로 낮춰 어떤
    시각에도 리더보드가 뜨게 한다(표시 레벨은 어차피 라이브 덮어쓰기라 신선도 무손실).
    """
    async with session_factory() as session:
        stmt = select(func.max(UserExpSnapshot.snapshot_date)).where(
            UserExpSnapshot.ocid.in_(list(ocids)),
            UserExpSnapshot.snapshot_date <= on_or_before,
        )
        if realm is not None:
            stmt = stmt.where(UserExpSnapshot.realm == realm.value)
        return (await session.execute(stmt)).scalar()


async def snapshots_on(
    session_factory: async_sessionmaker[AsyncSession],
    ocids: Sequence[str],
    snapshot_date: date,
    realm: Realm | None = None,
) -> list[UserExpSnapshot]:
    """대상 캐릭터들의 특정 일자 스냅샷(순서 무관 — build_rows 가 정렬). realm 지정 시 그 realm 만(누수 0)."""
    async with session_factory() as session:
        stmt = select(UserExpSnapshot).where(
            UserExpSnapshot.ocid.in_(list(ocids)),
            UserExpSnapshot.snapshot_date == snapshot_date,
        )
        if realm is not None:
            stmt = stmt.where(UserExpSnapshot.realm == realm.value)
        return list((await session.execute(stmt)).scalars().all())


def progress(level: int, rate: float) -> float:
    """레벨 + 레벨 내 %/100. 반올림은 글로 적을 때만 한다.

    지금 값과 기록, 모든 화면이 이것을 쓴다. 한쪽만 먼저 반올림하면 같은 만큼이 화면마다 다르게 적힌다(#377).
    """
    return level + rate / 100


def _rank_key(level: int, exp_rate: float | None) -> tuple[int, float]:
    """통일 순위 키 — (레벨, 레벨 내 exp%). 그래프의 줄 순서와 선이 **한 공식**을 공유한다.

    레벨 1차, 같은 레벨이면 exp%(레벨 내 진행) 2차(exp_rate None 은 레벨 내 최하 -1.0). total_exp 는
    쓰지 않는다 — 그래프(progress=레벨+exp%/100)가 볼 수 없는 키라, 두 표시면을 한 공식으로 맞춘다.
    챌린저스 **버닝**(레벨 부스트)은 누적과 무관하게 레벨을 올려 total_exp 순위를 뒤집으므로, 레벨
    우선 키가 본서버(누적=레벨 단조)·챌린저스 모두 올바르고 그래프 순위와 일치한다(ADR-0011).
    """
    return (level, exp_rate if exp_rate is not None else -1.0)


def build_rows(
    today_snaps: Sequence[UserExpSnapshot],
    *,
    labels: dict[str, str],
) -> tuple[list[LeaderRow], int]:
    """순수: 오늘 스냅샷을 (레벨, 레벨 내 exp%) 내림차순 정렬·순위 부여. (행, 미준비수) 반환.

    labels = ocid → 표시 라벨(캐릭터 닉) — 매칭 키가 캐릭터(ocid)라
    같은 유저의 캐릭터 N행이 공존한다(ADR-0018). 정렬 키 = `_rank_key`(레벨, exp%). 같은 (레벨, exp%)면 안정 정렬로 입력 순서를 유지한다. 미준비 제외 카운트 =
    labels 중 today_snaps 에 없는 캐릭터 수.
    """
    ordered = sorted(
        today_snaps,
        key=lambda s: _rank_key(s.character_level, s.exp_rate),
        reverse=True,
    )
    rows = [
        LeaderRow(
            ocid=snap.ocid,
            rank=rank,
            nickname=labels.get(snap.ocid, "?"),
            level=snap.character_level,
            exp_rate=snap.exp_rate,  # character/basic 의 그날 마감 exp%(없으면 None)
        )
        for rank, snap in enumerate(ordered, start=1)
    ]
    ranked_ocids = {s.ocid for s in today_snaps}
    excluded = sum(1 for ocid in labels if ocid not in ranked_ocids)
    return rows, excluded


# ── 라이브 레벨(표시 전용 — character/basic 무지정=최신) ─────────────────────


async def live_levels(
    deps: Deps, targets: Sequence[Target]
) -> dict[str, tuple[int, float | None]]:
    """대상별 character/basic(date 무지정=최신) → {ocid: (레벨, exp%)}. 표시용 라이브 레벨.

    스냅샷(전일 D-1 마감)과 달리 character/basic 무지정은 **최신** 캐릭터 상태(현재 레벨·레벨 내 exp%)를
    준다 — 리더보드 표시값을 '오늘 현재'로 만든다(정렬·게이트·그래프 이력은 여전히 스냅샷 기반).
    best-effort: 호출/파싱 실패한 대상은 결과에서 빠져 호출측이 D-1 스냅샷으로 폴백한다.
    """
    out: dict[str, tuple[int, float | None]] = {}
    for target in targets:
        try:
            basic = await deps.nexon.character_basic(target.ocid)  # 무지정=최신
        except NexonAPIError as exc:
            log.debug(
                "character/basic 라이브 실패(D-1 폴백) ocid=%s: %s", target.ocid, exc
            )
            continue
        raw_level = basic.get("character_level")
        if raw_level is None:
            continue
        raw_rate = basic.get("character_exp_rate")
        try:
            rate = float(raw_rate) if raw_rate is not None else None
        except (TypeError, ValueError):
            rate = None
        out[target.ocid] = (int(raw_level), rate)
    return out


def with_live_levels(
    rows: Sequence[LeaderRow], live: dict[str, tuple[int, float | None]]
) -> list[LeaderRow]:
    """rows 의 레벨·exp% 를 live(ocid 키)로 덮어쓰고 (레벨, exp%) 재정렬·재순위(순수).

    live 에 없는 행(라이브 조회 실패)은 D-1 스냅샷 값을 유지한다. 순위(rank)는 덮어쓴 값 기준으로
    1부터 재부여 — 표시 순위가 라이브 레벨과 일치한다(`_rank_key` 통일 공식). 값이 같으면 공동 순위다.
    """
    updated = [
        replace(r, level=live[r.ocid][0], exp_rate=live[r.ocid][1])
        if r.ocid in live
        else r
        for r in rows
    ]
    updated.sort(key=lambda r: _rank_key(r.level, r.exp_rate), reverse=True)
    keys = [_rank_key(r.level, r.exp_rate) for r in updated]
    return [replace(r, rank=keys.index(k) + 1) for r, k in zip(updated, keys)]


def climbs(
    series: Sequence[Sequence[tuple[date, float | None]]], ranks: Sequence[int]
) -> list[int]:
    """순수: 그래프의 첫날보다 오른 순위. 오르지 않았거나 내려갔으면 0.

    series 와 ranks 는 그래프에 나오는 사람만이 아니라 **순위를 매긴 모두**의 것이다. 한 사람이라도
    첫날 기록이 없으면 첫날의 순위를 알 수 없어 모두 0이다.
    """
    known = [{d: v for d, v in points if v is not None} for points in series]
    start = min((min(days) for days in known if days), default=None)
    firsts = [days.get(start) for days in known]
    if None in firsts:
        return [0] * len(firsts)
    return [
        max(0, 1 + sum(other > first for other in firsts) - rank)
        for first, rank in zip(firsts, ranks, strict=True)
    ]


def append_live_point(
    series: dict[str, list[tuple[date, float | None]]],
    labels: dict[str, str],
    live: dict[str, tuple[int, float | None]],
    today: date,
) -> dict[str, list[tuple[date, float | None]]]:
    """이력 시계열 끝에 오늘(today) 라이브 점을 붙인다(표시 전용, 미저장).

    labels = ocid → 표시 라벨(series 의 키), live = ocid → (레벨, exp%). progress =
    레벨 + exp%/100(스냅샷 이력과 동일 지표). 라이브 조회 실패거나 exp% None 이면
    (today, None) 이다(이력과 동일 규칙). 라벨로 ocid 를 못 찾으면 None.
    """
    label_to_ocid = {label: ocid for ocid, label in labels.items()}
    out: dict[str, list[tuple[date, float | None]]] = {}
    for label, pts in series.items():
        lv = live.get(label_to_ocid.get(label, ""))
        point = progress(*lv) if lv is not None and lv[1] is not None else None
        out[label] = [*pts, (today, point)]
    return out


def sample_dates(ref_date: date, days: int) -> list[date]:
    """순수: 그래프 기간 `ref_date-(days-1)..ref_date` 의 샘플 날짜(오름차순, 끝 = ref_date).

    간격 = PERIOD_STEPS[days]. **달력 앵커**(`toordinal() % step == 0`)라 기준일이 하루씩 밀려도
    같은 날짜가 계속 뽑힌다 — 한 번 받은 스냅샷을 재사용한다(D6). 기간의 첫날과 기준일(가장 최근
    스냅샷)은 앵커와 무관하게 항상 포함한다. 첫날을 빼면 오른 만큼이 0~2일 치 적다(#377). 매일 모은
    기록이 기간보다 짧은 동안에는 첫날을 하루 캐릭터당 1번 더 받는다. 7일 = 간격 1 = 매일(종전과 동일).
    """
    step = PERIOD_STEPS[days]
    start = ref_date - timedelta(days=days - 1)
    window = [start + timedelta(days=i) for i in range(days)]
    return [d for d in window if d.toordinal() % step == 0 or d in (start, ref_date)]


async def history_progress(
    session_factory: async_sessionmaker[AsyncSession],
    labels: dict[str, str],
    dates: Sequence[date],
    *,
    realm: Realm | None = None,
) -> dict[str, list[tuple[date, float | None]]]:
    """그래프용 캐릭터별 진행도 시계열(라벨 → [(날짜, progress|None), ...]) — `dates` 만 조회.

    labels = ocid → 표시 라벨. 조회도 그 ocid 들만(수집이 전 캐릭터로 확장돼도 표시 대상은
    호출측이 정한다 — ADR-0018).
    `dates` = 그래프 기간의 샘플 날짜(`sample_dates`, 오름차순, 끝 = 기준일). 각 날짜 d 의
    progress = character_level + exp_rate/100(예: Lv.287 45.2% → 287.452) — 레벨업을 넘어
    연속이다. exp_rate 가 없거나 그날 스냅샷이 없으면 None(그래프는 앞뒤 점을 잇는다). 절대 progress 만 반환한다.
    labels 의 캐릭터 전원을 키로 낸다.
    """
    display_dates = list(dates)
    async with session_factory() as session:
        stmt = select(
            UserExpSnapshot.ocid,
            UserExpSnapshot.snapshot_date,
            UserExpSnapshot.character_level,
            UserExpSnapshot.exp_rate,
        ).where(
            UserExpSnapshot.ocid.in_(list(labels)),
            UserExpSnapshot.snapshot_date.in_(display_dates),
        )
        if realm is not None:
            stmt = stmt.where(UserExpSnapshot.realm == realm.value)
        rows = (await session.execute(stmt)).all()

    by_ocid: dict[str, dict[date, float]] = {}
    for ocid, snap_date, level, exp_rate in rows:
        if exp_rate is None:  # exp_rate 결손이면 진행도 미산출(그날 점 없음)
            continue
        by_ocid.setdefault(ocid, {})[snap_date] = progress(level, exp_rate)

    series: dict[str, list[tuple[date, float | None]]] = {}
    for ocid, label in labels.items():
        progress_by_date = by_ocid.get(ocid, {})
        series[label] = [(d, progress_by_date.get(d)) for d in display_dates]
    return series


async def history_of(
    session_factory: async_sessionmaker[AsyncSession],
    whose: Sequence[tuple[int, str]],
    dates: Sequence[date],
) -> dict[tuple[int, str], list[tuple[date, float | None]]]:
    """(유저, 캐릭터)마다 `dates` 의 진행도. 값은 `history_progress` 와 같고, 기록이 없는 날은 None 이다.

    기본 키가 유저부터라 쌍으로 찾는다. 두 사람이 같은 캐릭터를 두었어도 섞이지 않는다.
    """
    snap = UserExpSnapshot
    async with session_factory() as session:
        rows = await session.execute(
            select(
                *(snap.discord_user_id, snap.ocid, snap.snapshot_date),
                *(snap.character_level, snap.exp_rate),
            ).where(
                tuple_(snap.discord_user_id, snap.ocid).in_(whose),
                snap.snapshot_date.in_(dates),
            )
        )
        found = {
            (user, ocid, day): progress(level, rate)
            for user, ocid, day, level, rate in rows
            if rate is not None
        }
    return {key: [(day, found.get((*key, day))) for day in dates] for key in whose}


# ── prune (09:00 운영 잡 편승) ───────────────────────────────────────────────


async def prune_old_snapshots(
    session_factory: async_sessionmaker[AsyncSession],
    now: datetime,
    days: int = RETENTION_DAYS,
) -> int:
    """snapshot_date 가 90일 경과한 user_exp_snapshot 행 단일 DELETE. 삭제 행수 반환(작업지시서 Q12)."""
    cutoff = now.astimezone(KST).date() - timedelta(days=days)
    async with session_factory() as session:
        result = await session.execute(
            delete(UserExpSnapshot).where(UserExpSnapshot.snapshot_date < cutoff)
        )
        await session.commit()
        return result.rowcount or 0
