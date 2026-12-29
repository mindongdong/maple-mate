"""HTTP 로 공개되는 경로 고정 (#145). 경로를 더하려면 이 목록도 함께 고친다."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from maple_mate.api.core import create_app

_DEPS = SimpleNamespace(
    nexon=SimpleNamespace(app_key_result=None),
    config=SimpleNamespace(admin_channel_id=1),
)


def test_public_routes_are_health_and_operator_only():
    app = create_app(_DEPS)
    routes = {(r.path, *sorted(getattr(r, "methods", None) or ())) for r in app.routes}
    assert routes == {
        ("/health", "GET"),
        ("/sunday/broadcast", "POST"),
        ("/usage", "GET"),
        ("/ops/switches", "GET"),
        ("/ops/switches", "POST"),
    }


def test_api_schema_is_not_served():
    app = create_app(_DEPS)
    app.state.bot = SimpleNamespace(discord_state=lambda: "starting", scheduler=None)
    client = TestClient(app)
    assert client.get("/health").status_code == 503  # 경로는 열려 있고 아직 준비 전
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404
