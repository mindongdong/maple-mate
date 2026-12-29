"""감시와 알림 (#155) — 고장이 새로 나거나 나았을 때만 운영 서버의 장애 채널에 올린다.

봇은 `run` 이 1분마다 자기 상태를 보고 직접 올린다. 봇이 답하지 못할 때는 밖에서 `ops/watch.py` 가
같은 판정(`readings`, `step`)으로 올린다. 그쪽은 패키지 없이 돌아 이 파일은 표준 라이브러리만 쓴다.

채널에는 정해 둔 말, 잡 이름, 로거 이름과 건수만 나간다. 로그 원문에는 닉네임과 디스코드 ID 가 있다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter, deque
from collections.abc import Mapping

log = logging.getLogger(__name__)

EVERY = 60.0
SEND_TIMEOUT = 30.0
# 잠깐의 흔들림을 거른다. 이만큼 이어져야 고장이나 복구로 본다.
IN_A_ROW = 2

ERROR_WINDOW = 600.0
ERROR_SPIKE = 5

NAMES = {
    "response": "봇",
    "db": "DB",
    "discord": "디스코드",
    "nexon": "넥슨",
    "errors": "오류",
    "ops_channel": "장애 채널",
}
_PROBLEMS = {
    "db": {"timeout": "답이 늦음", "error": "조회 실패"},
    "discord": {"starting": "연결 전", "disconnected": "연결 끊김"},
    "nexon": {
        "rejected": "앱 키 거절",
        "limited": "호출 한도 초과",
        "unavailable": "답 없음",
    },
    "errors": {"spike": "급증"},
    "ops_channel": {
        "missing": "`ADMIN_CHANNEL_ID`의 채널을 찾지 못함",
        "forbidden": "봇의 채널 권한 부족",
    },
}
# 고장도 정상도 아닌 값. 넥슨 점검은 매주 있어 알리지 않는다.
_UNSURE = (None, "unknown", "maintenance")


class ErrorCounter(logging.Handler):
    """최근 10분의 ERROR 로그를 로거 이름별로 센다. 내용은 남기지 않는다."""

    def __init__(self) -> None:
        super().__init__(logging.ERROR)
        self._seen: deque[tuple[float, str]] = deque(maxlen=1000)

    def emit(self, record: logging.LogRecord) -> None:
        self._seen.append((time.monotonic(), record.name))

    def _recent(self) -> Counter[str]:
        since = time.monotonic() - ERROR_WINDOW
        return Counter(name for at, name in list(self._seen) if at > since)

    def state(self) -> str:
        return "spike" if self._recent().total() >= ERROR_SPIKE else "ok"

    def summary(self) -> str:
        found = self._recent()
        top = ", ".join(f"`{name}` {count}건" for name, count in found.most_common(5))
        return f"10분에 {found.total()}건 ({top})"


def readings(body: Mapping) -> dict[str, str | None]:
    """`/health` 본문 → 항목별 고장. 빈 글은 정상, None 은 알 수 없음."""

    def read(item: str, value: object) -> str | None:
        if value in _UNSURE:
            return None
        return "" if value == "ok" else _PROBLEMS[item].get(value, "모르는 값")

    nexon = body.get("nexon") or {}
    found = {item: read(item, body.get(item)) for item in ("db", "discord")}
    found["nexon"] = read("nexon", nexon.get("state"))
    found |= {item: read(item, body.get(item)) for item in ("errors", "ops_channel")}
    for job_id, job in (body.get("jobs") or {}).items():
        state = job["state"]
        late = "예정보다 1시간 넘게 늦음" if state == "late" else ""
        found[f"job:{job_id}"] = None if state == "unknown" else late
    return found


def step(
    state: Mapping,
    found: Mapping[str, str | None],
    *,
    bad: int = IN_A_ROW,
    good: int = IN_A_ROW,
) -> tuple[dict, str]:
    """앞 상태와 이번 확인 → 다음 상태와 올릴 글(없으면 빈 글).

    `told`는 고장이라고 알린 항목, `turning`은 알린 것과 다른 결과가 이어진 횟수다. 글을 올리지 못했으면
    앞 상태를 그대로 쓴다. 그러면 다음 확인에서 다시 올린다.
    """
    told = set(state.get("told", ()))
    turning = dict(state.get("turning", {}))
    broke, back = [], []
    for item, problem in found.items():
        if problem is None:
            continue
        seen = turning.pop(item, 0) + 1
        if bool(problem) == (item in told):
            continue
        if seen < (bad if problem else good):
            turning[item] = seen
        elif problem:
            told.add(item)
            broke.append(f"- {_name(item)}: {problem}")
        else:
            told.remove(item)
            back.append(f"- {_name(item)}")
    lines = ["**문제 발생**", *broke] if broke else []
    lines += ["**복구됨**", *back] if back else []
    return {"told": sorted(told), "turning": turning}, "\n".join(lines)


def _name(item: str) -> str:
    return NAMES.get(item) or f"잡 `{item.removeprefix('job:')}`"


async def look(bot, health, state: Mapping) -> Mapping:
    """한 번 확인하고 바뀐 것이 있으면 올린다. 다음 상태를 돌려준다."""
    _, body = await health.check(bot)
    found = readings(body)
    if found["errors"]:
        found["errors"] = health.errors.summary()
    after, text = step(state, found)
    if text:
        channel = bot.get_channel(health.ops_channel_id)
        if channel is None:
            return state
        await asyncio.wait_for(channel.send(text), SEND_TIMEOUT)
    return after


async def run(bot, health) -> None:
    """봇이 떠 있는 동안 돈다. 스케줄러 잡이 아닌 것은 잡이 DB 잠금을 잡아야 돌기 때문이다."""
    state: Mapping = {}
    while True:
        await asyncio.sleep(EVERY)
        try:
            state = await look(bot, health, state)
        except Exception as exc:
            # ERROR 로 남기면 알림 실패가 오류 급증이 된다
            log.warning("감시: 알리지 못함: %s", type(exc).__name__)
