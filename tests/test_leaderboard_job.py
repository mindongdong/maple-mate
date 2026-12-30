"""run_exp_snapshot_job 오케스트레이션 단위테스트 — 매일 기록을 모은다 (#129).

모든 I/O(DB·넥슨·디스코드)를 페이크로 막고 제어흐름만 검증한다. 뒤이은 주간 그래프는 `test_weekly_graph.py`.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from maple_mate.leaderboard import broadcast

pytestmark = pytest.mark.usefixtures("challengers_enabled")


def _deps():
    return SimpleNamespace(session_factory=object(), nexon=SimpleNamespace())


def _bot():
    """채널을 찾거나 메시지를 보내려 하면 AttributeError 로 실패하는 봇."""
    return SimpleNamespace()


def _character(user_id, ocid):
    return SimpleNamespace(discord_user_id=user_id, ocid=ocid)


@pytest.fixture
def collected(monkeypatch):
    """저장된 캐릭터 셋과 수집 기록."""
    calls: list = []

    async def get_all_character_targets(sf, guild_id=None, realm=None):
        assert guild_id is None  # 서버와 상관없이 모든 유저
        assert realm is None  # 각 캐릭터가 자기 realm 으로 저장된다
        return [_character(10, "본캐"), _character(10, "부캐"), _character(20, "친구")]

    async def backfill(deps, targets, *, dates=None):
        step = "backfill" if dates is None else "month"
        calls.append((step, [t.ocid for t in targets]))

    async def get_representatives(sf):
        return [_character(10, "본캐"), _character(20, "친구")]

    async def fetch_and_store(deps, targets, date_iso):
        calls.append(("fetch", [t.ocid for t in targets]))
        return 0

    async def send_weekly(bot, deps):
        calls.append(("weekly", []))

    monkeypatch.setattr(broadcast, "send_weekly", send_weekly)
    monkeypatch.setattr(broadcast, "get_representatives", get_representatives)
    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    monkeypatch.setattr(broadcast.service, "fetch_and_store", fetch_and_store)
    return calls


# 30일 치는 참여자의 대표만, 주간 그래프가 나간 뒤에 채운다(#270)
_MONTHS = [("month", ["본캐"]), ("month", ["친구"])]


async def test_job_collects_every_character_once(collected):
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert collected == [
        (step, [ocid])
        for ocid in ("본캐", "부캐", "친구")
        for step in ("backfill", "fetch")
    ] + [("weekly", []), *_MONTHS]


async def test_paused_comparison_does_not_fill_the_month(collected, turn_off):
    """하루의 기록은 남는다. 빠지면 다시 켠 뒤의 그래프에 구멍이 난다."""
    turn_off("compare")
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert [step for step, _ in collected] == ["backfill", "fetch"] * 3 + ["weekly"]
    collected.clear()
    turn_off("news")
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert collected[-2:] == _MONTHS


async def test_one_failing_character_does_not_stop_the_next(collected, monkeypatch):
    fill = broadcast.service.backfill

    async def backfill(deps, targets, **kwargs):
        if targets[0].ocid == "본캐":
            raise RuntimeError("boom")
        await fill(deps, targets, **kwargs)

    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert collected == [
        *(("backfill", ["부캐"]), ("fetch", ["부캐"])),
        *(("backfill", ["친구"]), ("fetch", ["친구"])),
        *(("weekly", []), ("month", ["친구"])),
    ]


# ── refresh: 매 실행 멱등 백필 → D-1 적재 ────────────────────────────────────


async def test_refresh_always_backfills_then_fetches(monkeypatch):
    calls: list[str] = []

    async def backfill(deps, targets):
        calls.append("backfill")

    async def fetch_and_store(deps, targets, date_iso):
        calls.append("fetch")
        return 2

    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    monkeypatch.setattr(broadcast.service, "fetch_and_store", fetch_and_store)
    skipped = await broadcast.refresh(_deps(), [object()], date(2026, 6, 13))
    assert calls == ["backfill", "fetch"]  # 게이트 없이 항상 백필 → 적재
    assert skipped == 2
