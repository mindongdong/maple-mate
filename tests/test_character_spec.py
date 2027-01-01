"""스펙 변환 로직 단위테스트 (handoff §6: 전투력 추출)."""

from __future__ import annotations

import asyncio
import time
from datetime import date

import pytest

from maple_mate.character import service
from maple_mate.character.service import (
    extract_combat_power,
    fetch_combat_power_on,
    fetch_weekly_max_power,
    format_eok,
    format_power_behind,
    format_power_lead,
)
from maple_mate.nexon import recent
from maple_mate.nexon.errors import ErrorClass, NexonAPIError


def test_extract_combat_power_finds_entry():
    stat = {
        "final_stat": [
            {"stat_name": "최대 HP", "stat_value": "99999"},
            {"stat_name": "전투력", "stat_value": "12345678901"},
        ]
    }
    assert extract_combat_power(stat) == "12345678901"


def test_extract_combat_power_missing_returns_none():
    assert (
        extract_combat_power({"final_stat": [{"stat_name": "마력", "stat_value": "1"}]})
        is None
    )
    assert extract_combat_power({}) is None


@pytest.mark.parametrize(
    ("ahead", "behind", "lead", "short"),
    [
        (482_100_000, 410_500_000, "+7160만", "−7160만"),
        # 카드에 적힌 두 수를 뺀 값이다
        (482_100_000, 410_509_999, "+7160만", "−7160만"),
        (482_100_000, 324_000_000, "+1억 5810만", "−1.6억"),
        (524_000_000, 324_000_000, "+2억", "−2억"),
        (410_509_999, 410_500_000, "+9999", "−9999"),
        (410_500_000, 410_500_000, "동률", "동률"),
    ],
)
def test_power_gaps(ahead, behind, lead, short):
    """둘이면 앞선 만큼을 다 적고, 단상에는 1억부터 한 자리로 짧게 적는다."""
    assert format_power_lead(ahead, behind) == lead
    assert format_power_behind(ahead, behind) == short


def test_format_eok():
    assert format_eok("12345678901") == "123억 4567만"
    assert format_eok(50000) == "5만"
    assert format_eok("5000") == "5000"
    assert format_eok(0) == "0"
    assert format_eok(None) == "—"
    assert format_eok("비수치") == "비수치"

    # 비교용 타입묶음/트리플도 채워진다(정수 튜플).


# ── 주간(7일) 최고 전투력 + (ocid, date) 인메모리 캐시 ──────────────────────


class _FakeStatClient:
    """character_stat(ocid, date)만 흉내. date→전투력 문자열 매핑, not_ready 집합은 00009 raise."""

    def __init__(self, by_date, *, not_ready=()):
        self._by_date = by_date
        self._not_ready = set(not_ready)
        self.calls: list[str | None] = []  # 호출된 date 기록(캐시 검증용)

    async def character_stat(self, ocid, date=None):
        self.calls.append(date)
        if date in self._not_ready:
            raise NexonAPIError(
                "OPENAPI00009", "wait", error_class=ErrorClass.DATA_NOT_READY
            )
        raw = self._by_date.get(date)
        if raw is None:
            return {"final_stat": []}
        return {"final_stat": [{"stat_name": "전투력", "stat_value": raw}]}


async def test_fetch_combat_power_on_parses_and_caches():
    client = _FakeStatClient({"2026-06-01": "180000000"})
    cache: dict = {}
    assert (
        await fetch_combat_power_on(client, "oc1", "2026-06-01", cache=cache)
        == 180000000
    )
    assert cache[("oc1", "2026-06-01")] == 180000000
    # 두 번째 호출은 캐시 히트 → API 추가 호출 없음(과거 스냅샷 불변).
    assert (
        await fetch_combat_power_on(client, "oc1", "2026-06-01", cache=cache)
        == 180000000
    )
    assert client.calls == ["2026-06-01"]


async def test_fetch_combat_power_on_not_ready_returns_none_and_not_cached():
    client = _FakeStatClient({}, not_ready={"2026-06-01"})
    cache: dict = {}
    assert await fetch_combat_power_on(client, "oc1", "2026-06-01", cache=cache) is None
    assert cache == {}  # 미준비는 캐시 안 함 → 다음에 재시도


async def test_a_day_without_a_value_is_not_asked_again_for_a_while(monkeypatch):
    client = _FakeStatClient({}, not_ready={"2026-06-02"})
    cache: dict = {}
    for _ in range(3):
        for day in ("2026-06-01", "2026-06-02"):
            assert await fetch_combat_power_on(client, "oc1", day, cache=cache) is None
    assert client.calls == ["2026-06-01", "2026-06-02"]
    now = time.monotonic()
    monkeypatch.setattr(recent.time, "monotonic", lambda: now + 1801)
    await fetch_combat_power_on(client, "oc1", "2026-06-01", cache=cache)
    assert len(client.calls) == 3


async def test_a_failed_day_is_asked_again_soon(monkeypatch):
    class Failing:
        calls = 0

        async def character_stat(self, ocid, date=None):
            self.calls += 1
            raise NexonAPIError("OPENAPI00001", "x")

    client, cache = Failing(), {}
    for _ in range(2):
        await fetch_weekly_max_power(client, "oc1", date(2026, 6, 8), cache=cache)
    assert client.calls == 7
    now = time.monotonic()
    monkeypatch.setattr(recent.time, "monotonic", lambda: now + 31)
    await fetch_weekly_max_power(client, "oc1", date(2026, 6, 8), cache=cache)
    assert client.calls == 14


async def test_a_failed_material_stops_the_rest():
    """하나를 못 받으면 계산하지 못한다. 나머지를 기다리거나 끝까지 부르지 않는다."""
    stopped = []

    class Nexon:
        async def character_stat(self, ocid, date=None):
            raise NexonAPIError("OPENAPI00001", "x")

        def __getattr__(self, name):
            async def slow(*args):
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    stopped.append(name)
                    raise

            return slow

    basic = {"character_class": "나이트로드", "character_level": 280}
    with pytest.raises(NexonAPIError):
        await service._fetch_power_materials(Nexon(), "oc1", basic)
    await asyncio.sleep(0)
    assert len(stopped) == 11  # 길드가 없는 캐릭터


async def test_fetch_weekly_max_power_picks_max_over_window():
    # today=2026-06-08 → D-1..D-7 = 06-07 … 06-01
    by_date = {
        "2026-06-07": "150000000",
        "2026-06-06": "210000000",  # 그 주 메인 프리셋 켠 날 = 최고
        "2026-06-05": "140000000",
    }
    not_ready = {"2026-06-04", "2026-06-03", "2026-06-02", "2026-06-01"}
    client = _FakeStatClient(by_date, not_ready=not_ready)
    got = await fetch_weekly_max_power(
        client, "oc1", date(2026, 6, 8), latest=145000000
    )
    assert got == 210000000


async def test_fetch_weekly_max_power_falls_back_to_latest():
    # 7일치가 모두 latest 보다 낮거나 미준비 → latest 유지(그레이스풀 폴백).
    client = _FakeStatClient(
        {"2026-06-07": "100000000"},
        not_ready={f"2026-06-0{d}" for d in range(1, 7)},  # 06-01..06-06
    )
    got = await fetch_weekly_max_power(
        client, "oc1", date(2026, 6, 8), latest=185000000
    )
    assert got == 185000000


async def test_fetch_weekly_max_power_none_when_no_data_and_no_latest():
    client = _FakeStatClient({}, not_ready={f"2026-06-0{d}" for d in range(1, 8)})
    assert (
        await fetch_weekly_max_power(client, "oc1", date(2026, 6, 8), latest=None)
        is None
    )
