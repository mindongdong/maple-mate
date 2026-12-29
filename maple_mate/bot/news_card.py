"""서버 소식 카드 PNG 렌더 (전달-무관 순수 렌더, `asyncio.to_thread` 호출 전제, ADR-0031).

캐릭터들이 바닥선 위에 나란히 서고, 아래 막대에 실제 값의 위치를 찍는다. 앞선 사람이 항상
오른쪽이다. 두 명(추격·역전·벌리기)과 세 명(내 위치), `/비교` 의 레벨 카드가 같은 함수를 쓴다.
이름, 막대 점, 격차의 주황은 부르는 쪽이 따로 정한다.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    BADGE_BG,
    BADGE_ROW,
    CHALLENGERS,
    DARK,
    LINE,
    MUTED,
    NAME,
    NEUTRAL,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_SMALL,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import PX

# ── 치수(논리 픽셀) ────────────────────────────────
_W, _H = WIDTH, 420
_BASE_Y = 254  # 바닥선
_BAR_Y = 364
_BAR_X1, _BAR_X2 = 60, 720
_ZOOM = 3  # 도트 그림 확대(정수배·최근접)
_CENTERS = {2: (180, 600), 3: (138, 390, 642)}
_HALF = {2: 60, 3: 42}  # 몸 중심에서 좌우로 남길 폭(원본 px) — 이웃·글자와 겹치지 않게
_HEIGHT = 78  # 높은 장식은 카드 위로 넘치지 않게 자른다(원본 px)
_NAME_WIDTH = {2: 300, 3: 236}
_BETWEEN = 120  # 두 명 사이에서 캐릭터를 가리지 않는 알약 폭


@dataclass(frozen=True)
class Runner:
    """카드에 서는 캐릭터 1명. image = 자세 이미지 PNG(300×300)."""

    name: str
    detail: str  # "Lv.288 (34%) · 1위"
    value: float  # 막대 위 위치
    image: bytes | None  # 없거나 깨졌으면 실루엣
    alt_name: str = ""  # name 에 그릴 수 있는 글자가 없을 때
    accent_name: bool = False
    accent_dot: bool = False


@dataclass(frozen=True)
class Gap:
    """이웃한 두 사람 사이의 알약."""

    text: str
    accent: bool = False


@dataclass(frozen=True)
class RaceCard:
    runners: Sequence[Runner]  # 뒤 → 앞(왼쪽 → 오른쪽), 2명 또는 3명
    gaps: Sequence[Gap]  # 이웃 사이 — runners 보다 1개 적다
    caption: str = ""  # 막대 아래 한 줄
    badge: str | None = None  # "챌린저스", "… 지금 값이 아니에요"


def render_race_card(card: RaceCard) -> bytes:
    """카드 → PNG 바이트."""
    count = len(card.runners)
    centers = _CENTERS[count]
    # 표시 자리: 두 명 사이, 좁으면 막대 아래 설명 자리, 설명도 있으면 그 밑에 한 줄을 더한다.
    badge_width = Canvas(1, 1).pill_width(card.badge or "", SIZE_NOTE)
    between = count == 2 and badge_width <= _BETWEEN
    own_row = bool(card.badge and card.caption and not between)
    c = Canvas(_W, _H + (BADGE_ROW - PX["space-2"] if own_row else 0))
    c.box(40, _BASE_Y - 1, 740, _BASE_Y + 2, 1, LINE)

    for runner, x in zip(card.runners, centers, strict=True):
        image = load_character(runner.image)
        c.character(image, x, _BASE_Y, zoom=_ZOOM, half=_HALF[count], height=_HEIGHT)
    for i, runner in enumerate(card.runners):
        limit = _NAME_WIDTH[count]
        name = c.printable(runner.name) or runner.alt_name
        name = c.fit(name, SIZE_NAME, True, limit)
        color = ACCENT if runner.accent_name else NAME
        c.text(centers[i], _BASE_Y + 14, name, SIZE_NAME, color, bold=True)
        c.text(centers[i], _BASE_Y + 50, runner.detail, SIZE_BODY, TEXT)

    size = SIZE_NAME if count == 2 else SIZE_BODY
    for i, gap in enumerate(card.gaps):
        color = ACCENT if gap.accent else NEUTRAL
        c.pill((centers[i] + centers[i + 1]) / 2, 30, gap.text, size, DARK, color)
    if own_row:
        c.badge(card.badge)
    elif card.badge:
        y = 84 if between else _BAR_Y + 12
        c.pill(_W / 2, y, card.badge, SIZE_NOTE, CHALLENGERS, BADGE_BG)

    values = [r.value for r in card.runners]
    low, high = math.floor(min(values)), math.floor(max(values)) + 1

    def bar_x(value: float) -> float:
        return _BAR_X1 + (value - low) / (high - low) * (_BAR_X2 - _BAR_X1)

    c.box(_BAR_X1, _BAR_Y - 5, _BAR_X2, _BAR_Y + 5, 5, LINE)
    if count == 2:
        c.box(bar_x(values[0]), _BAR_Y - 5, bar_x(values[1]), _BAR_Y + 5, 0, ACCENT)
    for runner in sorted(card.runners, key=lambda r: r.accent_dot):  # 강조할 점을 위에
        color = ACCENT if runner.accent_dot else NEUTRAL
        c.dot(bar_x(runner.value), _BAR_Y, 10, color)
    c.text(_BAR_X1, _BAR_Y + 16, f"Lv.{low}", SIZE_SMALL, MUTED, anchor="la")
    c.text(_BAR_X2, _BAR_Y + 16, f"Lv.{high}", SIZE_SMALL, MUTED, anchor="ra")
    c.text(_W / 2, _BAR_Y + 16, card.caption, SIZE_SMALL, TEXT)

    return c.png()
