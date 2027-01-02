"""분야 표. 버튼은 이 순서로 놓이고 `READY` 인 분야만 나온다.

분야 모듈에 있는 것: `KEY`(custom_id 의 값), `LABEL`(버튼 이름), `READY`, `WORLDS`(월드를 나누는지),
`build(ctx) -> Screen`, 값을 적는 `label(값)`, 1위와의 차이를 적는 `behind(1위 값, 값)`, 두 사람의 차이를 적는
`lead(앞선 사람, 다른 사람)`.
강화 운에만 성공 횟수를 적는 `sub(값)`(단상의 값 아래), `listed(값)`(전체 순위 목록), `cell(값)`(시상대 밑의 칸)이 더 있다.
"""

from __future__ import annotations

from dataclasses import replace

from ..context import Context
from . import level, luck, power

FIELDS = {field.KEY: field for field in (power, level, luck)}


def enter(ctx: Context, key: str) -> Context:
    """이 분야를 보는 ctx."""
    ctx = replace(ctx, field=key)
    return luck.merge_worlds(ctx) if key == luck.KEY else ctx
