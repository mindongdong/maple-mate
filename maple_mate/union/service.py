"""유니온 조회 (전달-무관) — 일일 소식의 유니온 업적이 쓴다."""

from __future__ import annotations

from datetime import datetime, timedelta

from ..nexon.client import KST, NexonClient
from ..nexon.errors import ErrorClass, NexonAPIError


async def union_latest(nexon: NexonClient, ocid: str, now: datetime) -> dict:
    """user/union 최신값을 **명시적 D-1(KST)** 로 가져온다(미준비면 D-2 폴백).

    ⚠️ 넥슨이 user/union 의 date 무지정(=최신) 호출을 2026-06 업데이트 이후 일부 캐릭터에
    대해 200 + 전부 null 로 회귀시켰다(실측: 단풍이·주황버섯). date 를 명시하면 정상 반환되므로
    항상 D-1 을 넘긴다. 오늘/미래 date 는 OPENAPI00004 로 거부되고(전일 데이터는 익일 02시부터),
    새벽 0~2시엔 D-1 이 아직 미생성일 수 있어 그 경우 D-2 로 1회 폴백한다.

    - 그 날짜만 미준비/무효(DATA_NOT_READY·INVALID_PARAM)면 하루 더 과거로 폴백.
    - 잘못된 ocid(INVALID_ID)·장애 등 하드 에러는 그대로 raise → 호출자(_fetch_one)가
      닉 재조회/실패 처리. (INVALID_PARAM 을 여기서 흡수하지 않으면 stale ocid 로 오분류된다.)
    - D-1·D-2 모두 200 이지만 null 이면(특수 직업군 등 유니온 데이터 없음) 마지막 응답을
      그대로 돌려 빈칸으로 렌더한다.
    """
    d1 = now.astimezone(KST).date() - timedelta(days=1)
    latest: dict | None = None
    last_exc: NexonAPIError | None = None
    for day in (d1, d1 - timedelta(days=1)):
        try:
            latest = await nexon.union(ocid, date=day.isoformat())
        except NexonAPIError as exc:
            if exc.error_class in (ErrorClass.DATA_NOT_READY, ErrorClass.INVALID_PARAM):
                last_exc = exc
                continue
            raise
        if latest.get("union_level") is not None:
            return latest
    if latest is not None:
        return latest
    raise last_exc  # type: ignore[misc]  # 두 날짜 모두 미준비 → DATA_NOT_READY 등으로 전파
