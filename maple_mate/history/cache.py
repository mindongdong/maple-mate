"""history_cache TTL 판정 (빌드 단위 #4, design §5②).

핵심은 순수함수 `is_cache_fresh` — 단위테스트 대상. 오늘(KST)은 5분 TTL, 과거 일자는 그 날이
끝난 뒤에 받은 것만 확정본이다. DB 적재/조회(service)는 Phase 3 이력류 명령에서.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import ColumnElement, func

KST = timezone(timedelta(hours=9))
TODAY_TTL = timedelta(minutes=5)
# 넥슨 반영 지연의 공식 최댓값(큐브·잠재 재설정 30분). 이만큼 지나야 전날 기록이 다 들어온다.
SETTLE_DELAY = timedelta(minutes=30)


def is_cache_fresh(
    query_date: date,
    fetched_at: datetime,
    now: datetime,
    ttl: timedelta = TODAY_TTL,
) -> bool:
    """캐시 항목이 아직 신선한지 판정 (순수함수).

    - query_date 가 (KST) 오늘보다 과거 → 그 날이 끝나고 SETTLE_DELAY 뒤에 받았으면 확정본: 항상 True.
      그 전에 받은 것은 이후 기록이 빠졌을 수 있다(예: 당일 14시에 받은 캐시) → ttl 로 판정.
    - query_date == (KST) 오늘 → (now - fetched_at) < ttl 이면 True.
    - query_date 가 미래 → 캐시 의미 없음: False.

    now, fetched_at 은 tz-aware 여야 한다(서로 빼므로).
    """
    today_kst = now.astimezone(KST).date()
    if query_date > today_kst:
        return False
    settled_at = (
        datetime.combine(query_date + timedelta(days=1), time(), tzinfo=KST)
        + SETTLE_DELAY
    )
    return fetched_at >= settled_at or (now - fetched_at) < ttl


def is_settled(
    query_date: ColumnElement[date], fetched_at: ColumnElement[datetime]
) -> ColumnElement[bool]:
    """지난 날짜의 확정본인지. `is_cache_fresh` 의 규칙을 DB 에서 센다."""
    settled_at = query_date + (timedelta(days=1) + SETTLE_DELAY)
    return fetched_at >= func.timezone("Asia/Seoul", settled_at)
