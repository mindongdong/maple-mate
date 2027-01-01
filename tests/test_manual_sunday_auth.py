"""verify_operator_token 단위테스트 — Bearer 검증 정상/누락/접두오류/불일치·실패 제한 (핸드오프 #5, #145).

상수시간 비교 자체(secrets.compare_digest)는 표준 라이브러리 신뢰. 여기선 분기만 검증한다.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from maple_mate.security import auth
from maple_mate.security.auth import verify_operator_token

TOKEN = "s3cret-operator-token"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """실패 기록을 비우고 시계를 손으로 돌린다."""
    now = SimpleNamespace(value=1000.0)
    monkeypatch.setattr(auth, "_failures", {})
    monkeypatch.setattr(auth, "time", SimpleNamespace(monotonic=lambda: now.value))
    return now


def _request(authorization: str | None, *, real_ip: str | None = None, peer="10.0.0.1"):
    """fake Request: 헤더, 접속 주소, app.state.deps.config.operator_token 만 흉내낸다."""
    headers = {"Authorization": authorization} if authorization is not None else {}
    if real_ip is not None:
        headers["X-Real-IP"] = real_ip
    config = SimpleNamespace(operator_token=TOKEN)
    app = SimpleNamespace(state=SimpleNamespace(deps=SimpleNamespace(config=config)))
    return SimpleNamespace(headers=headers, app=app, client=SimpleNamespace(host=peer))


async def _status(authorization: str | None, **kwargs) -> int:
    try:
        await verify_operator_token(_request(authorization, **kwargs))
    except HTTPException as exc:
        return exc.status_code
    return 200


async def test_valid_token_passes():
    await verify_operator_token(_request(f"Bearer {TOKEN}"))  # 예외 없이 통과


async def test_missing_header_401():
    with pytest.raises(HTTPException) as exc:
        await verify_operator_token(_request(None))
    assert exc.value.status_code == 401


async def test_no_bearer_prefix_401():
    with pytest.raises(HTTPException) as exc:
        await verify_operator_token(_request(TOKEN))  # "Bearer " 접두 없음
    assert exc.value.status_code == 401


async def test_wrong_token_401():
    with pytest.raises(HTTPException) as exc:
        await verify_operator_token(_request("Bearer wrong-token"))
    assert exc.value.status_code == 401


async def test_any_character_in_token_401():
    assert await _status("Bearer í\x86\xa0") == 401


# ── 실패 제한 (#145) ──────────────────────────────────────────────────────

GOOD = f"Bearer {TOKEN}"
BAD = "Bearer wrong-token"


async def _lock(**kwargs) -> None:
    for _ in range(5):
        assert await _status(BAD, **kwargs) == 401


async def test_fifth_failure_locks_even_valid_token(clock):
    for _ in range(4):
        assert await _status(BAD) == 401
    assert await _status(GOOD) == 200  # 4번까지는 잠기지 않는다
    assert await _status(BAD) == 401

    clock.value += 100
    with pytest.raises(HTTPException) as exc:
        await verify_operator_token(_request(GOOD))
    assert exc.value.status_code == 429
    assert exc.value.headers == {"Retry-After": "500"}


async def test_lock_is_per_address():
    await _lock(real_ip="203.0.113.1")
    assert await _status(GOOD, real_ip="203.0.113.1") == 429
    assert await _status(GOOD, real_ip="203.0.113.2") == 200
    assert await _status(GOOD) == 200  # 접속 주소(프록시)는 잠기지 않는다


async def test_peer_address_used_without_real_ip():
    await _lock(peer="10.0.0.1")
    assert await _status(GOOD, peer="10.0.0.1") == 429
    assert await _status(GOOD, peer="10.0.0.2") == 200


async def test_lock_expires_and_count_restarts(clock):
    await _lock()
    clock.value += 599
    assert await _status(BAD) == 429  # 잠긴 동안의 요청은 시간을 늘리지 않는다
    clock.value += 1
    assert await _status(GOOD) == 200
    await _lock()
    assert await _status(GOOD) == 429


@pytest.mark.parametrize(
    "value", ["", "someone", "203.0.113.1, 10.0.0.9", "1" * 5000, "fe80::1%eth0"]
)
async def test_real_ip_that_is_not_an_address_is_ignored(value):
    await _lock(real_ip=value)
    assert set(auth._failures) == {"10.0.0.1"}  # 접속 주소로 센다


async def test_same_ipv6_address_is_counted_once():
    for value in ("2001:db8::1", "2001:DB8:0:0::1"):
        await _status(BAD, real_ip=value)
    assert auth._failures == {"2001:db8::1": (1000.0, 2)}


async def test_records_have_a_limit(clock, monkeypatch):
    monkeypatch.setattr(auth, "MAX_RECORDS", 3)
    for last in range(1, 6):
        await _status(BAD, real_ip=f"203.0.113.{last}")
        clock.value += 1
    # 오래된 것부터 버린다
    assert set(auth._failures) == {f"203.0.113.{last}" for last in (3, 4, 5)}
    await _status(BAD, real_ip="203.0.113.3")  # 이미 있는 주소는 아무도 밀어내지 않는다
    assert len(auth._failures) == 3


async def test_expired_records_removed_on_next_failure(clock):
    await _status(BAD, real_ip="203.0.113.1")
    clock.value += 300
    await _status(BAD, real_ip="203.0.113.2")
    clock.value += 300
    await _status(BAD, real_ip="203.0.113.3")
    assert set(auth._failures) == {"203.0.113.2", "203.0.113.3"}


async def test_logs_failures_and_lock_only_without_token(caplog):
    await _lock()
    logged = len(caplog.records)
    assert logged == 6  # 실패 5번 + 잠김 1번
    await _status(BAD)
    assert len(caplog.records) == logged  # 잠긴 뒤에는 로그가 쌓이지 않는다
    assert "wrong-token" not in caplog.text
    assert TOKEN not in caplog.text
