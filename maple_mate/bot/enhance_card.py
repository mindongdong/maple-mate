"""강화 소식 카드 — 별이 붙는 순간, 등급이 오르는 순간, 꺼진 별 (순수 렌더, #300).

성공과 레전드리는 한 번 움직이고 멈추고, 파괴는 움직이지 않는다. 배치는 `card_parts` 의 한 사람의 순간이다.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import texts
from .canvas import (
    DESTROY,
    GOLD,
    LEGEND,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_MOMENT,
    SIZE_TITLE,
    TEXT,
    Canvas,
    Tint,
    load_character,
    mix,
)
from .card_parts import (
    MOMENT_END,
    MOMENT_ROOM,
    MOMENT_X,
    grade,
    hop_once,
    moment_body,
    moment_light,
    moment_name,
    moment_stage,
)

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_NAME_Y, _BIG_Y = 92, 176  # 별명과 큰 글의 밑선
_STARS_Y = 212  # 별의 가운데
_LINE_Y, _ITEM_Y = 240, 274
_STAR, _STEP, _GROUP = 6.6, 16.5, 7  # 별의 반지름, 간격, 다섯 개마다 더 벌리는 폭

# 장마다 마지막 별의 크기와 캐릭터 뒤의 빛
_LAST_STAR = (0, 0, 0.6, 1.6, 2, 1.5, 1.15, 1, 1, 1)
_LIT = (0.2, 0.2, 0.4, 0.8, 1.3, 1.2, 1.1, 1, 1, 1)


@dataclass(frozen=True)
class EnhanceStar:
    """강화 소식의 주인공."""

    name: str  # 서버 별명
    character: str  # 강화한 캐릭터
    item: str
    image: bytes | None  # 서 있는 그림
    jump: bytes | None = None  # 뛰는 그림. 파괴에는 쓰지 않는다


def _item(c: Canvas, item: str, y: float, tail: str = "") -> None:
    """아이템 이름. 길면 이름만 줄이고 tail 은 남긴다."""
    room = MOMENT_ROOM - c.width(tail, SIZE_TITLE, False)
    item = c.fit(item, SIZE_TITLE, False, room) + tail
    c.text(MOMENT_X, y, item, SIZE_TITLE, TEXT)


def _starred(
    star: EnhanceStar, big: str, metal: Tint, badge: str | None, power: float = 0
) -> Canvas:
    """별을 세는 카드의 별명, 큰 글, 아이템."""
    c = moment_stage(metal[1], power)
    moment_name(c, star.name, star.character, _NAME_Y, badge)
    c.number(MOMENT_X - 2, _BIG_Y, big, SIZE_HERO, metal, unit=NAME)
    c.hair(MOMENT_X, MOMENT_END, _LINE_Y, 0.7)
    _item(c, star.item, _ITEM_Y)
    return c


def _star_at(i: int, count: int) -> tuple[float, float, float]:
    """i 번째 별의 (x, y, 반지름). 게임처럼 다섯 개씩 묶고, 많으면 모두 조금 줄여 한 줄에 놓는다."""
    groups = (count - 1) // 5 * _GROUP
    step = min(_STEP, (MOMENT_ROOM - groups) / count)
    x = MOMENT_X + step / 2 - 1 + i * step + i // 5 * _GROUP
    return x, _STARS_Y, _STAR * step / _STEP


def render_success(
    star: EnhanceStar, count: int, *, badge: str | None = None, motion: bool
) -> bytes:
    """count = 성공한 뒤의 별 수. 마지막 별이 커졌다 제 크기로 붙으며 빛이 켜진다."""
    light, _, dark = GOLD
    c = _starred(star, texts.NEWS_STAR_CARD.format(star=count), GOLD, badge)
    for i in range(count - 1):
        c.star(*_star_at(i, count), mix(dark, light, i / max(count - 1, 1)))

    def last_star(c: Canvas, step: int) -> None:
        moment_light(c, GOLD[1], 0.14 * _LIT[step])
        x, y, r = _star_at(count - 1, count)
        if size := _LAST_STAR[step]:
            c.glow(x, y, r * size * 2.4, GOLD[1], 0.5)
            c.star(x, y, r * size, light)
        else:
            c.star(x, y, r, LINE)

    return hop_once(c, star.image, star.jump, last_star, motion=motion)


def render_legend(
    star: EnhanceStar,
    tail: str,
    *,
    tries: str = "",
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """tail = 잠재 종류(` · 잠재`), tries = `14번 만에`(#306). 캐릭터 뒤로 초록빛이 차오른다."""
    c = moment_stage()
    moment_name(c, star.name, star.character, 86, badge)
    big = texts.NEWS_LEGEND_CARD
    c.text(MOMENT_X - 2, 156, big, SIZE_MOMENT, LEGEND[:2], bold=True)
    x = grade(c, MOMENT_X, 198, "유니크", size=SIZE_BODY)
    c.text(x + 12, 198, "→", SIZE_BODY, MUTED)
    grade(c, x + 46, 198, "레전드리", size=SIZE_BODY)
    c.text(MOMENT_END, 198, tries, SIZE_BODY, NAME, bold=True, anchor="rs")
    c.hair(MOMENT_X, MOMENT_END, 226, 0.7)
    _item(c, star.item, 262, tail)

    def light_up(c: Canvas, step: int) -> None:
        moment_light(c, LEGEND[1], 0.2 * _LIT[step])

    return hop_once(c, star.image, star.jump, light_up, motion=motion)


def render_destroy(star: EnhanceStar, count: int, *, badge: str | None = None) -> bytes:
    """count = 파괴되기 전의 별 수. 별이 모두 꺼져 있고 움직이지 않는다."""
    big = texts.NEWS_DESTROY_CARD.format(star=count)
    c = _starred(star, big, DESTROY, badge, 0.1)
    for i in range(count):
        c.star(*_star_at(i, count), LINE)
    moment_body(c, load_character(star.image), shadow=False)
    return c.still()
