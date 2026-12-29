"""테스트마다 새 DB. `TEST_DATABASE_URL`은 DB를 만들 수 있는 Postgres 주소이고, 그 DB에는 쓰지 않는다."""

from __future__ import annotations

import os
import uuid

import pytest
import sqlalchemy as sa

from scripts.account_merge_dry_run import LEGACY_REVISION

from .helpers import alembic, on_db


def _admin(url: str, sql: str) -> None:
    on_db(url, lambda conn: conn.execute(sa.text(sql)), isolation_level="AUTOCOMMIT")


def _create(server: str, name: str, template: str = "template1") -> str:
    _admin(server, f"CREATE DATABASE {name} TEMPLATE {template}")
    return sa.make_url(server).set(database=name).render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def server_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.fail("TEST_DATABASE_URL이 없다. db 테스트는 건너뛰지 않는다")
    return url


@pytest.fixture(scope="session")
def legacy_template(server_url):
    """이관 직전 리비전까지 올린 빈 DB의 이름. 한 번 만들어 테스트마다 복사한다."""
    name = f"maple_mate_test_{uuid.uuid4().hex}"
    url = _create(server_url, name)
    try:
        run = alembic(url, "upgrade", LEGACY_REVISION)
        assert run.returncode == 0, run.stderr
        yield name
    finally:
        _admin(server_url, f"DROP DATABASE {name} WITH (FORCE)")


@pytest.fixture
def legacy_db(server_url, legacy_template):
    """이관 직전 스키마의 새 DB 주소. 테스트가 끝나면 지운다."""
    name = f"maple_mate_test_{uuid.uuid4().hex}"
    url = _create(server_url, name, legacy_template)
    try:
        yield url
    finally:
        _admin(server_url, f"DROP DATABASE {name} WITH (FORCE)")
