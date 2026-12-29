"""실제 Postgres 테스트의 도구. 모두 동기 함수다 — `alembic/env.py`가 `asyncio.run`을 쓴다."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from maple_mate.database.core import make_engine, make_session_factory

ROOT = Path(__file__).resolve().parents[2]


def on_db[T](url: str, work: Callable[[sa.Connection], T], **options: Any) -> T:
    """새 연결의 트랜잭션 하나에서 `work(conn)`을 실행하고 그 결과를 돌려준다."""

    async def go() -> T:
        engine = make_engine(url)
        try:
            async with engine.connect() as conn:
                await conn.execution_options(**options)
                result = await conn.run_sync(work)
                await conn.commit()
                return result
        finally:
            await engine.dispose()

    return asyncio.run(go())


def bot[T](
    url: str, work: Callable[[async_sessionmaker[AsyncSession]], Awaitable[T]]
) -> T:
    """봇의 비동기 함수를 봇과 같은 세션 공장으로 실행한다."""

    async def go() -> T:
        engine = make_engine(url)
        try:
            return await work(make_session_factory(engine))
        finally:
            await engine.dispose()

    return asyncio.run(go())


def insert(url: str, table: str, rows: list[dict[str, Any]]) -> None:
    """ORM 모델 없이 넣는다. 기존 모델이 지워져도 이관 테스트는 남는다."""
    target = sa.table(table, *map(sa.column, rows[0]))
    on_db(url, lambda conn: conn.execute(target.insert(), rows))


def fetch(url: str, sql: str) -> list[tuple]:
    return on_db(url, lambda conn: [tuple(r) for r in conn.execute(sa.text(sql))])


def run_module(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    """레포 루트에서 `python -m …`. 비밀과 DB 주소는 `env`로 준 것만 보인다."""
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
    return subprocess.run(
        [sys.executable, "-m", *args],
        cwd=ROOT,
        env=keep | env,
        capture_output=True,
        text=True,
    )


def alembic(url: str, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return run_module("alembic", *args, DATABASE_URL=url, **env)
