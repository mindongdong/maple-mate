"""run_exp_snapshot_job 오케스트레이션 단위테스트 — 발송 없이 매일 기록만 모은다 (#129).

모든 I/O(DB·넥슨·디스코드)를 페이크로 막고 제어흐름만 검증한다.
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest

from maple_mate.leaderboard import broadcast
from maple_mate.registration.realm import Realm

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

    async def backfill(deps, targets):
        calls.append(("backfill", [t.ocid for t in targets]))

    async def fetch_and_store(deps, targets, date_iso):
        calls.append(("fetch", [t.ocid for t in targets]))
        return 0

    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    monkeypatch.setattr(broadcast.service, "fetch_and_store", fetch_and_store)
    return calls


async def test_job_collects_every_character_once(collected):
    # 알림 설정은 읽지 않는다(session_factory 가 object() 라 읽으면 실패한다).
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert collected == [
        (step, [ocid])
        for ocid in ("본캐", "부캐", "친구")
        for step in ("backfill", "fetch")
    ]


async def test_one_failing_character_does_not_stop_the_next(collected, monkeypatch):
    async def backfill(deps, targets):
        if targets[0].ocid == "본캐":
            raise RuntimeError("boom")

    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.run_exp_snapshot_job(_bot(), _deps())
    assert collected == [("fetch", ["부캐"]), ("fetch", ["친구"])]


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


# ── ensure_guild_data: 온디맨드(그 realm 빈 과거일 백필 — 표시는 build_payload 라이브) ──


async def test_ensure_guild_data_backfills_realm_gaps(monkeypatch):
    seen = {}

    async def get_all_character_targets(sf, guild_id, realm=None):
        seen["realm"] = realm
        # 같은 유저의 캐릭터 2개 — 수집은 대표만이 아니라 등록 전 캐릭터(ADR-0018 결정 5).
        return [
            SimpleNamespace(discord_user_id=10, nickname="손바", ocid="o1"),
            SimpleNamespace(discord_user_id=10, nickname="부캐", ocid="o2"),
        ]

    backfilled: list[int] = []

    async def backfill(deps, targets):
        backfilled.append(len(targets))

    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.ensure_guild_data(_deps(), 1, Realm.CHALLENGERS)
    assert seen["realm"] is Realm.CHALLENGERS  # 그 realm 캐릭터만(realm 혼합 없음)
    assert backfilled == [2]  # 전 캐릭터의 이력 공백만 메움(현재값은 라이브)


async def test_ensure_guild_data_noop_when_no_targets(monkeypatch):
    backfilled: list[int] = []

    async def get_all_character_targets(sf, guild_id, realm=None):
        return []  # 등록 캐릭터 없음

    async def backfill(deps, targets):
        backfilled.append(len(targets))

    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.ensure_guild_data(_deps(), 1)
    assert backfilled == []  # 대상 0 → 백필 안 함
