"""운영자 Bearer 토큰 검증 — 상수시간 비교와 실패 제한 (수동 썬데이, 사용 지표, 기능 스위치 HTTP, 핸드오프 #5, #145).

security/__init__.py 가 예고한 "OPERATOR_TOKEN 상수시간 비교" 자리. FastAPI 의존성으로
수동 발송 라우트에 부착한다.
"""

from __future__ import annotations

import logging
import math
import secrets
import time

from fastapi import HTTPException, Request

log = logging.getLogger(__name__)


# 같은 주소에서 10분에 5번 틀리면 남은 시간 동안 잠근다.
MAX_FAILURES = 5
WINDOW_S = 600

# 주소 → (첫 실패 시각, 실패 횟수). 인스턴스가 1개라 메모리에 둔다.
_failures: dict[str, tuple[float, int]] = {}


async def verify_operator_token(request: Request) -> None:
    """Authorization: Bearer <token> 를 operator_token 과 상수시간 비교. 실패 시 401.

    FastAPI 의존성(Depends)으로 라우트에 부착. 누락·형식오류·불일치 모두 동일 401
    (유효 토큰 존재 노출 차단, #5). expected 는 config fail-fast 로 항상 비어있지 않다.
    실패가 쌓여 잠긴 주소는 토큰이 맞아도 429. 기록을 이벤트 루프에서만 고치도록 async 다.
    """
    now = time.monotonic()
    # X-Real-IP 는 Railway 입구가 덮어쓴다. 없으면(로컬) 접속 주소.
    peer = request.client.host if request.client else ""
    address = request.headers.get("X-Real-IP") or peer
    started, count = _failures.get(address, (now, 0))
    remaining = started + WINDOW_S - now
    if count >= MAX_FAILURES and remaining > 0:
        raise HTTPException(
            status_code=429,
            detail="too many failures",
            headers={"Retry-After": str(math.ceil(remaining))},
        )

    header = request.headers.get("Authorization", "")
    expected = request.app.state.deps.config.operator_token
    token = header[7:] if header.startswith("Bearer ") else ""
    # Starlette 는 헤더를 latin-1 로 푼다. 받은 바이트로 되돌려 비교한다.
    if token and secrets.compare_digest(token.encode("latin-1"), expected.encode()):
        return

    for old in [a for a, (t, _) in _failures.items() if now - t >= WINDOW_S]:
        del _failures[old]
    started, count = _failures.get(address, (now, 0))
    _failures[address] = (started, count + 1)
    log.warning("운영자 경로: 인증 실패")  # 앱로그만, error_log 미적재(#5)
    if count + 1 == MAX_FAILURES:
        log.warning("운영자 경로: 인증 실패 %d번, 주소 잠금", MAX_FAILURES)
    raise HTTPException(status_code=401, detail="unauthorized")
