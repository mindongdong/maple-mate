"""HTTP 로 공개되는 경로 고정 (#145). 경로를 더하려면 이 목록도 함께 고친다."""

from __future__ import annotations

from types import SimpleNamespace

from fastapi.testclient import TestClient

from maple_mate.api.core import create_app


def test_public_routes_are_health_and_operator_only():
    app = create_app(SimpleNamespace())
    routes = {(r.path, *sorted(getattr(r, "methods", None) or ())) for r in app.routes}
    assert routes == {("/health", "GET"), ("/sunday/broadcast", "POST")}


def test_api_schema_is_not_served():
    client = TestClient(create_app(SimpleNamespace()))
    assert client.get("/health").status_code == 200
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404
