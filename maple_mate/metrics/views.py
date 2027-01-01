"""사용 지표 보기 `GET /usage` (#133). 운영자 토큰이 있어야 하고 읽기만 한다."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from ..security.auth import verify_operator_token
from . import service

router = APIRouter()


@router.get("/usage", dependencies=[Depends(verify_operator_token)])
async def usage(
    request: Request, days: Annotated[int, Query(ge=1, le=365)] = 30
) -> dict:
    return await service.report(request.app.state.deps.session_factory, days)
