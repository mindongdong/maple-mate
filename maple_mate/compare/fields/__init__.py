"""분야 표. 버튼은 이 순서로 놓이고 `READY` 인 분야만 나온다.

분야 모듈에 있는 것: `KEY`(custom_id 의 값), `LABEL`(버튼 이름), `READY`, `WORLDS`(월드를 나누는지),
`build(ctx) -> Screen`.
"""

from __future__ import annotations

from . import level, luck, power

FIELDS = {field.KEY: field for field in (power, level, luck)}
