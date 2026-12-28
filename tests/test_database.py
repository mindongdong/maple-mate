"""normalize_db_url 순수함수 단위테스트 (배포 1-3: Render DSN → asyncpg 정규화)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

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
