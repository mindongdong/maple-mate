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


def _bot(*guild_ids):
    """서버 목록만 있는 봇 — 채널을 찾거나 메시지를 보내려 하면 AttributeError 로 실패한다."""
    return SimpleNamespace(guilds=[SimpleNamespace(id=g) for g in guild_ids])


@pytest.fixture
def collected(monkeypatch):
    """서버별 등록 캐릭터와 수집 기록. 서버 0(DM)·3(떠난 서버)에도 등록이 남아 있다."""
    targets = {
        0: ["dm"],
        1: ["본캐", "부캐"],
        2: ["친구"],
        3: ["떠난 서버"],
        4: [],
    }
    calls: list = []

    async def get_all_character_targets(sf, guild_id, realm=None):
        assert realm is None  # 각 캐릭터가 자기 realm 으로 저장된다
        return targets[guild_id]

    async def backfill(deps, guild_id, targets):
        calls.append(("backfill", guild_id, targets))

    async def fetch_and_store(deps, guild_id, targets, date_iso):
        calls.append(("fetch", guild_id, targets))
        return 0

    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    monkeypatch.setattr(broadcast.service, "fetch_and_store", fetch_and_store)
    return calls


async def test_job_collects_every_character_of_guilds_the_bot_is_in(collected):
    # 알림 설정은 읽지 않는다(session_factory 가 object() 라 읽으면 실패한다).
    await broadcast.run_exp_snapshot_job(_bot(1, 2, 4), _deps())
    assert collected == [
        ("backfill", 1, ["본캐", "부캐"]),
        ("fetch", 1, ["본캐", "부캐"]),
        ("backfill", 2, ["친구"]),
        ("fetch", 2, ["친구"]),
    ]


async def test_one_failing_guild_does_not_stop_the_next(collected, monkeypatch):
    async def backfill(deps, guild_id, targets):
        if guild_id == 1:
            raise RuntimeError("boom")

    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.run_exp_snapshot_job(_bot(1, 2), _deps())
    assert collected == [("fetch", 2, ["친구"])]


# ── refresh_guild: 매 실행 멱등 백필 → D-1 적재 ──────────────────────────────


async def test_refresh_guild_always_backfills_then_fetches(monkeypatch):
    calls: list[str] = []

    async def backfill(deps, guild_id, targets):
        calls.append("backfill")

    async def fetch_and_store(deps, guild_id, targets, date_iso):
        calls.append("fetch")
        return 2

    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    monkeypatch.setattr(broadcast.service, "fetch_and_store", fetch_and_store)
    skipped = await broadcast.refresh_guild(_deps(), 1, [object()], date(2026, 6, 13))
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

    async def backfill(deps, guild_id, targets):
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

    async def backfill(deps, guild_id, targets):
        backfilled.append(len(targets))

    monkeypatch.setattr(
        broadcast, "get_all_character_targets", get_all_character_targets
    )
    monkeypatch.setattr(broadcast.service, "backfill", backfill)
    await broadcast.ensure_guild_data(_deps(), 1)
    assert backfilled == []  # 대상 0 → 백필 안 함
