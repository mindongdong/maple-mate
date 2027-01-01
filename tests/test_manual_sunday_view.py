"""수동 썬데이 라우터 단위테스트 — _to_event 매핑·422(빈 title)·401(인증)·본문 상한 (핸드오프 #4·#6).

성공 경로(200)는 발송 오케스트레이션 쪽(test_manual_sunday_orchestration)에서 다룬다.
여기선 매퍼 순수성과 HTTP 검증/인증 경계만 본다(bot/deps mock, discord·DB 미접근).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from maple_mate.bot.names import safe_name
from maple_mate.notification import views
from maple_mate.notification.scheduler import build_event_embeds
from maple_mate.security import auth

TOKEN = "tok"


@pytest.fixture(autouse=True)
def _no_failures(monkeypatch):
    monkeypatch.setattr(auth, "_failures", {})


def _client() -> TestClient:
    """라우터만 단 최소 앱. 401/422 는 핸들러 본체에 도달하기 전 끊기므로 bot 은 더미."""
    app = FastAPI()
    app.state.deps = SimpleNamespace(config=SimpleNamespace(operator_token=TOKEN))
    app.state.bot = object()
    app.include_router(views.router)
    return TestClient(app)


# ── _to_event: 순수 매퍼 ──────────────────────────────────────────────────


def test_to_event_maps_all_fields():
    event = views._to_event(
        views.SundayBroadcastBody(
            title="썬데이",
            link="https://x",
            period="6/9 ~ 6/15",
            image="https://img/banner.jpg",
        )
    )
    assert event.title == "썬데이"
    assert event.url == "https://x"
    assert event.period_text == r"6\/9 \~ 6\/15"  # 화면에는 6/9 ~ 6/15
    assert event.detail_image_url == "https://img/banner.jpg"  # 본문 배너로 실림
    assert event.thumbnail_url is None  # 수동은 썸네일 미입력


def test_to_event_defaults_when_optional_none():
    event = views._to_event(views.SundayBroadcastBody(title="t"))
    assert event.url == ""  # link None → ""
    assert event.period_text == "기간 미정"  # period None → 폴백
    assert event.detail_image_url is None  # image None → 배너 생략


def test_ordinary_words_stay_as_they_are():
    title, period = "썬데이 메이플 (테스트) 30% 할인!", "1월 3일 하루"
    event = views._to_event(views.SundayBroadcastBody(title=title, period=period))
    assert (event.title, event.period_text) == (title, period)


@pytest.mark.parametrize(
    "text",
    ["[여기](https://evil.example)", "discord.gg/abc", "<@1> **굵게**", "# 제목"],
)
def test_words_never_become_links_or_markup(text):
    event = views._to_event(views.SundayBroadcastBody(title=text, period=text))
    assert event.title == event.period_text == safe_name(text) != text


@pytest.mark.parametrize("period", ["", " \n", "\u202e"])
def test_an_empty_period_is_undecided(period):
    event = views._to_event(views.SundayBroadcastBody(title="t", period=period))
    assert event.period_text == "기간 미정"


@pytest.mark.parametrize("field", ["title", "period"])
def test_words_have_a_length_limit(field):
    views.SundayBroadcastBody(**{"title": "t", field: "가" * 100})
    resp = _client().post(
        "/sunday/broadcast",
        json={"title": "t", field: "가" * 101},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert resp.status_code == 422


def test_the_longest_title_is_not_cut():
    event = views._to_event(views.SundayBroadcastBody(title="*" * 100))
    assert build_event_embeds([event])[0].title.endswith(r"\*" * 100)


# ── HTTP 경계: 422 / 401 ──────────────────────────────────────────────────


def test_empty_title_returns_422():
    resp = _client().post(
        "/sunday/broadcast",
        json={"title": ""},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert resp.status_code == 422


def test_bad_token_returns_401():
    resp = _client().post(
        "/sunday/broadcast",
        json={"title": "x"},
        headers={"Authorization": "Bearer nope"},
    )
    assert resp.status_code == 401


@pytest.mark.parametrize("content", [b"", b"{", b"\xff", b"[]", b"{}"])
def test_malformed_body_returns_422(content):
    resp = _client().post(
        "/sunday/broadcast",
        content=content,
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert resp.status_code == 422


def test_valid_body_is_broadcast(monkeypatch):
    seen = []

    async def fake_broadcast(bot, deps, event):
        seen.append(event)
        return 1, 2, 3

    monkeypatch.setattr(views, "manual_broadcast_sunday", fake_broadcast)
    resp = _client().post(
        "/sunday/broadcast",
        json={"title": "썬데이", "period": "6/9 ~ 6/15"},
        headers={"Authorization": f"Bearer {TOKEN}"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"sent": 1, "total": 2, "dm_sent": 3}
    assert (seen[0].title, seen[0].period_text) == ("썬데이", r"6\/9 \~ 6\/15")


# ── 본문 읽기: 인증 뒤에, 상한까지만 (#145) ───────────────────────────────


async def _post_stream(token: str, chunks: int) -> tuple[int, int]:
    """16KB 조각을 chunks 개 보내는 요청. (응답 코드, 앱이 읽은 조각 수)."""
    read = 0
    status = 0

    async def receive():
        nonlocal read
        read += 1
        return {
            "type": "http.request",
            "body": b" " * 16 * 1024,
            "more_body": read < chunks,
        }

    async def send(message):
        nonlocal status
        if message["type"] == "http.response.start":
            status = message["status"]

    scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/sunday/broadcast",
        "raw_path": b"/sunday/broadcast",
        "root_path": "",
        "query_string": b"",
        "headers": [
            (b"authorization", f"Bearer {token}".encode()),
            (b"content-type", b"application/json"),
        ],
        "client": ("10.0.0.1", 1234),
        "server": ("test", 80),
    }
    await _client().app(scope, receive, send)
    return status, read


async def test_body_not_read_without_valid_token():
    for _ in range(5):
        assert await _post_stream("nope", 100) == (401, 0)
    assert await _post_stream(TOKEN, 100) == (429, 0)


async def test_body_over_limit_returns_413():
    assert await _post_stream(TOKEN, 100) == (413, 5)  # 64KB 를 넘는 순간 멈춘다
    assert (await _post_stream(TOKEN, 4))[0] == 422  # 정확히 64KB 는 검증까지 간다
