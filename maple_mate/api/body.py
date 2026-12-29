"""운영자 경로의 본문 읽기."""

from __future__ import annotations

from fastapi import HTTPException, Request
from pydantic import BaseModel, ValidationError


async def read_body[T: BaseModel](request: Request, model: type[T], limit: int) -> T:
    """본문을 limit 바이트까지만 읽어 검증한다. 넘으면 413, 형식이 틀리면 422.

    인증을 통과한 요청만 읽도록 핸들러 인자가 아니라 여기서 직접 읽는다(#145).
    """
    raw = bytearray()
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > limit:
            raise HTTPException(status_code=413, detail="body too large")
    try:
        return model.model_validate_json(raw)
    except ValidationError as exc:
        detail = exc.errors(include_url=False, include_input=False)
        raise HTTPException(status_code=422, detail=detail) from None
