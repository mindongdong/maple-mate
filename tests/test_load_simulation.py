"""동시 부하 시뮬레이션 (스케일 튜닝 3-6, D7) — deploy-plan 단계 2 완료 기준의 코드화.

httpx MockTransport 에 인위 지연(100ms)을 넣은 가짜 넥슨으로 **동시 20명령**
(스펙류 19건 + 여섯 명의 강화 기록 미리 받기 12일치 1건)을 투입한다. 라이브 부하테스트 없음(넥슨 한도·약관).

단언: ① 미리 받기 진행 중에도 스펙류 전부 완료(키별 버킷 = 전역 비차단, ADR-0004)
② 같은 개인 키 호출 시작 간격 ≥ 0.2초, 함께 받는 사람은 다섯까지 ③ 전 명령 완료(유실 없음).
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import httpx
import pytest

from maple_mate.compare import data, warm
from maple_mate.compare.context import Context
from maple_mate.history import luck
from maple_mate.nexon.client import NexonClient
from maple_mate.registration.realm import Realm

from .compare_helpers import Click, personal_key

_LATENCY = 0.1  # 가짜 넥슨 응답 지연
_APP_THROTTLE = 0.05  # 앱 키 간격(시뮬용 — 실값 0.25 면 테스트가 5초+)
_SPEC_COMMANDS = 19
_PEOPLE = 6
_COLD_DAYS = 12  # 하루 몫(400번)의 축소판 — 개인 키의 간격 때문에 12일 ≈ 2.4초


def _handler(requests: dict[str, list[float]]):
    async def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["x-nxopen-api-key"]
        requests.setdefault(key, []).append(time.monotonic())
        await asyncio.sleep(_LATENCY)
        return httpx.Response(
            200, json={"date": None, "starforce_history": [], "next_cursor": None}
        )

    return handler


async def _spec_command(client: NexonClient, i: int, done: list[float]) -> str:
    """스펙류 명령 1건: 앱 키 + 고유 ocid(캐시 비적중) 조회."""
    await client.character_basic(f"ocid-{i}")
    done.append(time.monotonic())
    return f"spec-{i}"


async def _fill_history(server) -> str:
    """강화 기록 미리 받기 1건: 배포한 직후처럼 모두가 한꺼번에 시작한다."""
    await warm.run_luck_job(SimpleNamespace(guilds=[server.guild]), server.deps)
    return "history-fill"


@pytest.mark.slow
async def test_spec_commands_complete_while_the_history_is_filled(server, monkeypatch):
    monkeypatch.setattr(luck, "FILL_PER_DAY", _COLD_DAYS)
    server.fill(_PEOPLE)
    server.unfilled = set(range(1, _PEOPLE + 1))
    requests: dict[str, list[float]] = {}
    client = NexonClient(
        "app_key",
        throttle=_APP_THROTTLE,
        retry_wait=0.0,
        transport=httpx.MockTransport(_handler(requests)),
    )
    server.deps.nexon = client
    spec_done: list[float] = []

    t0 = time.monotonic()
    async with client:
        results = await asyncio.gather(
            *(_spec_command(client, i, spec_done) for i in range(_SPEC_COMMANDS)),
            _fill_history(server),
        )
    total = time.monotonic() - t0

    # ③ 전 명령 완료(유실 없음): 결과 20건 + HTTP 호출 수 일치.
    assert len(results) == _SPEC_COMMANDS + 1
    assert sorted(results)[:2] == ["history-fill", "spec-0"]
    assert len(requests["app_key"]) == _SPEC_COMMANDS
    everyone = [requests[personal_key(uid)] for uid in range(1, _PEOPLE + 1)]
    assert {len(personal) for personal in everyone} == {_COLD_DAYS}

    # ② 같은 개인 키 호출 시작 간격 ≥ 0.2초(5/s 선제 준수). 여섯째는 앞의 한 사람이 끝난 뒤 시작한다.
    for personal in everyone:
        assert all(b - a >= 0.2 - 0.02 for a, b in zip(personal, personal[1:]))
    assert max(p[0] for p in everyone) >= min(p[-1] for p in everyone)

    # ① 전역 비차단: 미리 받기(≥ 11×0.2s)가 끝나기 한참 전에 스펙류 19건 전부 응답.
    #    구 전역 단일 버킷이면 31콜이 한 줄로 직렬화돼 스펙류 후미가 미리 받기와 함께 끝난다.
    assert total >= (_COLD_DAYS - 1) * 0.2  # 미리 받기가 실제로 오래 걸렸음(전제 확인)
    spec_last = max(spec_done) - t0
    assert spec_last < 2.0
    assert spec_last < total - 0.2  # 스펙류 완료 시점에 미리 받기는 아직 진행 중


async def test_twenty_people_open_their_items_without_a_call(server):
    """미리 받기는 한 명에 15번 그대로이고(길드가 저마다 다르다), 모두가 `아이템` 을 열어도 0번이다."""
    server.fill(20)
    await warm.run_warm_job(SimpleNamespace(guilds=[server.guild]), server.deps)
    assert server.nexon.total == 20 * 15
    people = await data.participants(server.deps, server.guild)
    loaded = await asyncio.gather(
        *(
            data.load(
                Context(server.deps, Click(server, uid), people, Realm.MAIN), "item", 10
            )
            for uid in range(1, 21)
        )
    )
    assert all(len(one.values) == 20 for one in loaded)
    assert server.nexon.total == 20 * 15
