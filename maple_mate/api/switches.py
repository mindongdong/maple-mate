"""기능 스위치를 보고 바꾸는 경로 `/ops/switches` (#156). 운영자 토큰이나 스위치 토큰(#158)이 있어야 한다."""

from __future__ import annotations

import logging
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from .. import switches
from ..security.auth import verify_switch_token
from .body import read_body

log = logging.getLogger(__name__)

router = APIRouter(prefix="/ops/switches", dependencies=[Depends(verify_switch_token)])

_MAX_BODY_BYTES = 1024


class SwitchBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    feature: Literal[switches.NAMES]
    on: bool
    note: str = Field(default="", max_length=100)


@router.get("")
async def show() -> dict[str, dict]:
    off = switches.state()
    return {
        name: {
            "on": False,
            "since": off[name].since.isoformat(timespec="seconds"),
            "note": off[name].note,
        }
        if name in off
        else {"on": True}
        for name in switches.NAMES
    }


@router.post("")
async def turn(request: Request) -> dict[str, dict]:
    body = await read_body(request, SwitchBody, _MAX_BODY_BYTES)
    try:
        await switches.change(
            request.app.state.deps.session_factory,
            body.feature,
            on=body.on,
            note=body.note,
        )
    except Exception as exc:  # 오류의 원문에는 DB 의 주소가 있어 이름만 남긴다
        log.warning("기능 스위치를 바꾸지 못함: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="db unavailable") from None
    return await show()
