"""`GET /usage` (#133) — 운영자만, 정해진 기간만. 읽는 SQL 은 `tests/db/test_metrics.py` 가 본다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from maple_mate.api.core import create_app
from maple_mate.metrics import service
from maple_mate.security import auth

TOKEN = "tok"


@pytest.fixture
def usage(monkeypatch):
    """usage(토큰, 쿼리) 의 응답. asked = 읽은 기간."""
    monkeypatch.setattr(auth, "_failures", {})

    async def report(session_factory, days):
        assert session_factory == "DB"
        get.asked.append(days)
        return {"follow_ratio": 0.5}

    monkeypatch.setattr(service, "report", report)
    config = SimpleNamespace(operator_token=TOKEN, admin_channel_id=1)
    app = create_app(SimpleNamespace(config=config, session_factory="DB"))
    client = TestClient(app)

    def get(token=TOKEN, query=""):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return client.get(f"/usage{query}", headers=headers)

    get.asked = []
    return get


def test_the_operator_reads_the_last_thirty_days(usage):
    response = usage()
    assert (response.status_code, response.json()) == (200, {"follow_ratio": 0.5})
    assert usage(query="?days=365").status_code == 200
    assert usage.asked == [30, 365]


@pytest.mark.parametrize("token", [None, "nope"])
@pytest.mark.parametrize("query", ["", "?days=0"])
def test_nobody_else_reads_anything(usage, token, query):
    assert usage(token, query).status_code == 401
    assert usage.asked == []


def test_guessing_is_limited(usage):
    """수동 썬데이와 같은 실패 제한을 쓴다."""
    for _ in range(5):
        assert usage("nope").status_code == 401
    assert usage().status_code == 429 and usage.asked == []


@pytest.mark.parametrize("days", ["0", "-1", "366", "x", "1.5", ""])
def test_a_wrong_period_is_refused(usage, days):
    assert usage(query=f"?days={days}").status_code == 422
    assert usage.asked == []
