"""유니온 조회 단위테스트 — D-1 을 명시해 부르고, 없으면 D-2 로 한 번 더 본다."""

from __future__ import annotations

from datetime import datetime

import pytest

from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.union.service import union_latest

NOW = datetime(2026, 6, 19, 12, 0, tzinfo=KST)  # D-1 = 06-18, D-2 = 06-17
_EMPTY = {"union_level": None}


class _Nexon:
    """날짜 → 응답. 응답이 예외면 그대로 던진다."""

    def __init__(self, by_date: dict) -> None:
        self._by_date = by_date
        self.dates: list[str] = []

    async def union(self, ocid, date=None):
        self.dates.append(date)
        payload = self._by_date[date]
        if isinstance(payload, Exception):
            raise payload
        return payload


async def test_union_is_asked_with_explicit_yesterday():
    # 넥슨이 date 무지정 user/union 을 200+null 로 회귀시킴 → D-1 을 명시 호출해야 한다.
    nexon = _Nexon({"2026-06-18": {"union_level": 9333}})
    assert (await union_latest(nexon, "oc1", NOW))["union_level"] == 9333
    assert nexon.dates == ["2026-06-18"]


@pytest.mark.parametrize(
    "yesterday",
    [
        _EMPTY,  # 200+null(넥슨 회귀)
        # 새벽 0~2시 D-1 미생성(OPENAPI00009) — stale ocid 로 오분류하지 않는다
        NexonAPIError("OPENAPI00009", "x", error_class=ErrorClass.DATA_NOT_READY),
    ],
)
async def test_union_falls_back_to_the_day_before(yesterday):
    nexon = _Nexon({"2026-06-18": yesterday, "2026-06-17": {"union_level": 9000}})
    assert (await union_latest(nexon, "oc1", NOW))["union_level"] == 9000
    assert nexon.dates == ["2026-06-18", "2026-06-17"]


async def test_union_without_data_is_returned_as_is():
    nexon = _Nexon({"2026-06-18": _EMPTY, "2026-06-17": _EMPTY})
    assert await union_latest(nexon, "oc1", NOW) == _EMPTY


async def test_union_propagates_invalid_ocid():
    # 잘못된 ocid(INVALID_ID)는 흡수하지 말고 raise → 호출자(_fetch_one)가 닉 재조회.
    bad = NexonAPIError("OPENAPI00003", "x", error_class=ErrorClass.INVALID_ID)
    nexon = _Nexon({"2026-06-18": bad})
    with pytest.raises(NexonAPIError):
        await union_latest(nexon, "stale", NOW)
    assert nexon.dates == ["2026-06-18"]  # 폴백 없이 즉시 전파
