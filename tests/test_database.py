"""normalize_db_url 순수함수 단위테스트 (배포 1-3: Render DSN → asyncpg 정규화)."""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import asyncpg
import pytest

from maple_mate.database import wait
from maple_mate.database.core import make_engine, normalize_db_url


def test_postgresql_scheme_gets_asyncpg():
    # Render 내부 connectionString 기본형(postgresql://) → asyncpg 명시.
    assert (
        normalize_db_url("postgresql://u:p@host:5432/db")
        == "postgresql+asyncpg://u:p@host:5432/db"
    )


def test_postgres_scheme_gets_asyncpg():
    # 일부 제공자(Heroku 계열)의 postgres:// 표기도 처리.
    assert (
        normalize_db_url("postgres://u:p@host/db") == "postgresql+asyncpg://u:p@host/db"
    )


def test_already_asyncpg_unchanged():
    url = "postgresql+asyncpg://u:p@host/db"
    assert normalize_db_url(url) == url


def test_other_driver_unchanged():
    # 드라이버가 명시된 경우는 존중(임의로 asyncpg 로 바꾸지 않음).
    url = "postgresql+psycopg://u:p@host/db"
    assert normalize_db_url(url) == url


def test_sql_errors_hide_parameters():
    # SQL 오류 문구에는 기본으로 저장하려던 값이 붙는다.
    engine = make_engine("postgresql://u:p@host/db")
    assert engine.sync_engine.hide_parameters is True


def test_migration_error_does_not_print_the_database_url():
    # 마이그레이션은 컨테이너가 뜰 때 돈다. 인코딩한 비밀번호(%)도 읽고, 실패해도 로그에 남기지 않는다.
    run = subprocess.run(
        [sys.executable, "-m", "alembic", "current"],
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "DATABASE_URL": "postgresql://u:fake%2Fpw@127.0.0.1:1/db"},
        capture_output=True,
        text=True,
    )
    assert "fake%2Fpw" not in run.stdout + run.stderr
    assert "ConnectionRefusedError" in run.stderr  # 주소를 읽고 연결까지 갔다


# ── DB 를 기다리는 시작 (#266) ──────────────────────────────────────


class _Db:
    """붙으려 할 때마다 errors 를 하나씩 내고, 다 내면 붙는다."""

    def __init__(self, *errors: Exception) -> None:
        self.errors = list(errors)

    @asynccontextmanager
    async def connect(self):
        if self.errors:
            raise self.errors.pop(0)
        yield

    async def dispose(self) -> None:
        pass


@pytest.fixture
def slept(monkeypatch):
    """실제로 기다리지 않는다. 기다린 초를 모으고 시계를 그만큼 옮긴다."""
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(wait, "sleep", sleep)
    monkeypatch.setattr(wait, "monotonic", lambda: sum(waits))
    return waits


def test_start_gives_up_after_five_minutes(slept, capsys):
    with pytest.raises(SystemExit) as stopped:
        asyncio.run(wait.wait_for_db("postgresql://u:fake-pw@127.0.0.1:1/db"))
    assert stopped.value.code == 1  # Railway 는 실패로 끝난 컨테이너만 다시 켠다
    assert slept[:7] == [1, 2, 4, 8, 16, 30, 30]
    assert sum(slept) == 300
    said = capsys.readouterr().err
    assert len(said.splitlines()) == len(slept) + 1
    for private in ("fake-pw", "127.0.0.1", "u:"):
        assert private not in said


@pytest.mark.parametrize(
    "error",
    [
        ConnectionRefusedError("10.0.0.1"),
        socket.gaierror("db.internal"),
        TimeoutError(),
        asyncpg.CannotConnectNowError("the database system is starting up"),
        asyncpg.AdminShutdownError("terminating connection"),
        asyncpg.ConnectionDoesNotExistError("closed in the middle"),
        asyncpg.TooManyConnectionsError("too many clients"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_start_waits_while_the_db_is_away(slept, capsys, monkeypatch, error):
    db = _Db(error, error)
    monkeypatch.setattr(wait, "make_engine", lambda url: db)
    asyncio.run(wait.wait_for_db("url"))
    assert slept == [1, 2]
    assert capsys.readouterr().err.count(type(error).__name__) == 2


@pytest.mark.parametrize(
    "url", ["not-a-url-fake-pw", "postgresql://u:fake-pw@127.0.0.1:fake-port/db"]
)
def test_start_does_not_wait_for_a_wrong_address(slept, capsys, url):
    with pytest.raises(SystemExit) as stopped:
        asyncio.run(wait.wait_for_db(url))
    assert (stopped.value.code, slept) == (1, [])
    assert "fake" not in capsys.readouterr().err
