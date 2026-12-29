"""FastAPI 앱 조립 (dispatch 의 main/api 격).

`api_router` 는 도메인별 `views.py` 의 라우터를 모으는 단일 지점이다. Phase 1 엔 도메인
HTTP 엔드포인트가 없어 비어 있고, 헬스체크(`health.py`)만 노출한다.
Phase 4 추가 예: `from ..notification.views import router as sunday_router; api_router.include_router(sunday_router)`.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import JSONResponse

from ..dependencies import Deps
from ..metrics.views import router as usage_router
from ..notification.views import router as sunday_router
from .health import Health
from .switches import router as switches_router

# 도메인 라우터 집합점. 도메인이 HTTP 를 노출하면 여기에 include_router 로 등록.
api_router = APIRouter()
api_router.include_router(sunday_router)  # 수동 썬데이 발송 POST /sunday/broadcast
api_router.include_router(usage_router)  # 사용 지표 GET /usage
api_router.include_router(switches_router)  # 기능 스위치 /ops/switches


def create_app(deps: Deps) -> FastAPI:
    app = FastAPI(title="maple-mate", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.deps = deps  # 도메인 views 에서 request.app.state.deps 로 접근

    app.state.health = checker = Health(deps)

    @app.get("/health")
    async def health(request: Request) -> JSONResponse:
        code, body = await checker.check(request.app.state.bot)
        return JSONResponse(body, status_code=code)

    app.include_router(api_router)
    return app
