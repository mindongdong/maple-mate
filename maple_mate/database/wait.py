"""봇이 뜰 때 DB 에 붙을 때까지 기다린다 (#266): `python -m maple_mate.database.wait`.

기다리지 않으면 DB 가 꺼진 동안 다시 뜬 봇이 바로 끝나, Railway 의 재시작 10번을 몇 초 만에 다 쓴다.
틀린 비밀번호처럼 기다려도 낫지 않는 것은 바로 실패한다. 오류 원문에는 DB 의 주소가 있어 이름만 남긴다.
"""

from __future__ import annotations

import asyncio
import os
import sys
from asyncio import sleep
from time import monotonic

import asyncpg
from dotenv import load_dotenv

from .core import make_engine

LIMIT = 300.0
FIRST, LONGEST = 1.0, 30.0
# DB 가 꺼졌거나, 켜지고 꺼지는 중이거나, 자리가 없다. 거절, 이름 찾기 실패, 시간 초과는 OSError 다
AWAY = (
    OSError,
    asyncpg.PostgresConnectionError,
    asyncpg.CannotConnectNowError,
    asyncpg.AdminShutdownError,
    asyncpg.CrashShutdownError,
    asyncpg.TooManyConnectionsError,
)


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


async def _connect(url: str) -> None:
    engine = make_engine(url)
    try:
        async with engine.connect():
            pass
    finally:
        await engine.dispose()


async def wait_for_db(url: str) -> None:
    """붙으면 돌아온다. LIMIT 초가 지나도 붙지 못하거나 다른 오류면 코드 1로 끝낸다."""
    end, pause = monotonic() + LIMIT, FIRST
    while True:
        try:
            return await _connect(url)
        except AWAY as exc:
            name, left = type(exc).__name__, end - monotonic()
        except Exception as exc:
            _say(f"DB에 붙을 수 없어 끝냄({type(exc).__name__})")
            sys.exit(1)
        if left <= 0:
            _say(f"{LIMIT:.0f}초 동안 DB에 붙지 못해 끝냄({name})")
            sys.exit(1)
        pause = min(pause, left)
        _say(f"DB에 붙지 못함({name}). {pause:.0f}초 뒤 다시 해 본다")
        await sleep(pause)
        pause = min(pause * 2, LONGEST)


if __name__ == "__main__":
    load_dotenv()
    asyncio.run(wait_for_db(os.environ["DATABASE_URL"]))
