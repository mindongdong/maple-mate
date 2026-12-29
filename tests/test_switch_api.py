"""`/ops/switches` (#156) — 운영자 토큰이 있어야 보고 바꾼다. DB 까지 이은 것은 `tests/db/test_switches.py`."""

from __future__ import annotations

import secrets
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from maple_mate import switches
from maple_mate.api.core import create_app
from maple_mate.nexon.client import KST
from maple_mate.security import auth

TOKEN = "operator-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
PATH = "/ops/switches"


@pytest.fixture
def changes(monkeypatch):
    """`switches.change` 를 부른 인자."""
    monkeypatch.setattr(auth, "_failures", {})
    seen: list[tuple] = []

    async def change(session_factory, name, *, on, note=""):
        seen.append((name, on, note))
        off = switches.Off(datetime(2026, 12, 29, 21, tzinfo=KST), note)
        monkeypatch.setattr(switches, "_off", {} if on else {name: off})

    monkeypatch.setattr(switches, "change", change)
    return seen


@pytest.fixture
def client():
    config = SimpleNamespace(operator_token=TOKEN, admin_channel_id=1)
    return TestClient(
        create_app(SimpleNamespace(config=config, session_factory=None, nexon=None))
    )


def test_operator_turns_a_feature_off_and_on(client, changes):
    body = {"feature": "news", "on": False, "note": "넥슨 업데이트 대응"}
    got = client.post(PATH, json=body, headers=AUTH)
    assert (
        got.status_code == 200 and got.json() == client.get(PATH, headers=AUTH).json()
    )
    assert list(got.json()) == list(switches.NAMES)
    assert got.json()["news"] == {
        "on": False,
        "since": "2026-12-29T21:00:00+09:00",
        "note": "넥슨 업데이트 대응",
    }
    assert got.json()["compare"] == {"on": True}

    got = client.post(PATH, json={"feature": "news", "on": True}, headers=AUTH)
    assert got.json()["news"] == {"on": True}
    assert changes == [("news", False, "넥슨 업데이트 대응"), ("news", True, "")]


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Bearer nope"}, {"Authorization": TOKEN}],
    ids=["없음", "틀림", "형식"],
)
def test_nobody_else_sees_or_changes_switches(client, changes, headers):
    body = {"feature": "news", "on": False}
    for got in (
        client.get(PATH, headers=headers),
        client.post(PATH, json=body, headers=headers),
    ):
        assert (got.status_code, got.json()) == (401, {"detail": "unauthorized"})
    assert changes == []


def test_wrong_tokens_are_compared_in_constant_time_and_locked(
    client, changes, monkeypatch
):
    compared = []

    def spy(a, b):
        compared.append((a, b))
        return False

    monkeypatch.setattr(
        auth, "secrets", SimpleNamespace(compare_digest=spy), raising=True
    )
    for _ in range(auth.MAX_FAILURES):
        assert (
            client.get(PATH, headers={"Authorization": "Bearer x"}).status_code == 401
        )
    assert compared == [(b"x", TOKEN.encode())] * auth.MAX_FAILURES
    monkeypatch.setattr(auth, "secrets", secrets)
    body = {"feature": "news", "on": False}
    assert client.post(PATH, json=body, headers=AUTH).status_code == 429
    assert changes == []


@pytest.mark.parametrize(
    "body",
    [
        {"feature": "settings", "on": False},
        {"feature": "news"},
        {"feature": "news", "on": "잠깐"},
        {"feature": "news", "on": False, "note": "가" * 101},
        {"feature": "news", "on": False, "memo": "x"},
        [],
    ],
    ids=["모르는 이름", "on 없음", "on 형식", "긴 메모", "모르는 항목", "목록"],
)
def test_wrong_body_changes_nothing(client, changes, body):
    assert client.post(PATH, json=body, headers=AUTH).status_code == 422
    assert changes == []


def test_long_body_is_not_read(client, changes):
    got = client.post(PATH, content=b" " * 1025, headers=AUTH)
    assert got.status_code == 413 and changes == []
