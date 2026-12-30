"""자랑 카드 PNG (순수 렌더, `asyncio.to_thread` 호출 전제). 한 사람의 장비 하나를 크게 보여 준다 (#293).

칭찬도 평가도 적지 않는다. 채널에 공개로 올라가므로 ` (나)` 도 없다.
"""

from __future__ import annotations

from .canvas import IMG_BG, SIZE_TITLE, TEXT, WIDTH, Canvas, fade_sides, load_character
from .card_parts import corner_badge
from .item_compare_card import Wearer, draw_icon, draw_lines, draw_owner, summary_of
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_S2, _S3, _S4 = PX["space-2"], PX["space-3"], PX["space-4"]
_HEIGHT = 276
_BODY_X, _BODY_ZOOM = 150, 3  # 몸 중심, 배율
_BODY_HALF = 44  # 남길 좌우(원본 px)
_X = 290  # 오른쪽 글과 칸의 왼쪽 끝
_OWNER_Y, _ITEM_Y = 42, 84  # 글자 가운데
_TILE, _ICON, _SIDE, _TEXT_X = 144, 104, 12, 424  # 칸의 높이, 그림, 그림 옆 여백


def render_brag(person: Wearer, *, challengers: bool = False) -> bytes:
    """왼쪽에 전신, 오른쪽에 별명과 아이템의 전체 이름, 그 아래 칸에 장비 그림과 줄 화면의 글(`summary_of`)."""
    gear = person.gear
    c = Canvas(WIDTH, _HEIGHT)
    body = load_character(person.image)
    if body is not None:
        body = fade_sides(body, _BODY_HALF)
    floor = _HEIGHT - _S4
    c.character(body, _BODY_X, floor, zoom=_BODY_ZOOM, half=_BODY_HALF, height=78)
    right = WIDTH - _S4
    end = corner_badge(c, "챌린저스") - _S2 if challengers else right
    draw_owner(c, person, _X, _OWNER_Y, end - _X)
    name = c.fit(gear.name, SIZE_TITLE, False, right - _X)
    c.text(_X, _ITEM_Y, name, SIZE_TITLE, TEXT, anchor="lm")
    y = floor - _TILE
    lines = summary_of(c, gear, _TEXT_X, WIDTH - _S3 - _S2 - _TEXT_X)
    end = (
        WIDTH - _S3 if lines else _X + _ICON + _SIDE * 2
    )  # 적을 것이 없으면 그림만 담는다
    c.box(_X, y, end, y + _TILE, PX["radius-md"], IMG_BG)
    draw_icon(c, gear, _X + _SIDE, y + (_TILE - _ICON) / 2, _ICON)
    draw_lines(c, lines, y, _TILE)
    return c.png()
