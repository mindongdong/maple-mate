"""강화 소식 카드 — 별이 붙는 순간, 등급이 오르는 순간, 꺼진 별 (순수 렌더, #300).

성공과 레전드리는 한 번 움직이고 멈추는 GIF, 파괴는 움직이지 않는 PNG 다. 배치는 `card_parts.moment_card`.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import texts
from .canvas import (
    DARK,
    GRADE_COLORS,
    LINE,
    MUTED,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_TITLE,
    STAND,
    TEXT,
    Canvas,
    load_character,
)
from .card_parts import MOMENT_ROOM, MOMENT_X, hop_once, moment_body, moment_card
from .tokens import COLOR, PX, RGB

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_BIG_Y, _ITEM_Y = 82, 244
_STARS_Y, _STAR, _STEP, _GROUP_GAP, _STAR_ROW = 176, 12, 26, 14, 32
_IN_ROW, _IN_GROUP = 15, 5
_GRADE_Y, _GRADE_H = 170, 38
_BEFORE_W, _AFTER_X, _AFTER_W, _TRIES_X = 92, 427, 116, 560

# 장마다 마지막 별의 크기와 레전드리 칸이 찬 정도
_LAST_STAR = (0, 0, 0.6, 1.35, 1.55, 1.3, 1.1, 1, 1, 1)
_FILLED = (0, 0.15, 0.4, 0.7, 1, 1, 1, 1, 1, 1)


@dataclass(frozen=True)
class EnhanceStar:
    """강화 소식의 주인공."""

    name: str  # 서버 별명
    character: str  # 강화한 캐릭터
    item: str
    image: bytes | None  # 서 있는 그림
    jump: bytes | None = None  # 뛰는 그림. 파괴에는 쓰지 않는다


def _base(star: EnhanceStar, big: str, color: RGB, badge: str | None) -> Canvas:
    c = moment_card(star.name, star.character, badge)
    c.text(MOMENT_X - 2, _BIG_Y, big, SIZE_MOMENT, color, bold=True, anchor="la")
    return c


def _item(c: Canvas, item: str, tail: str = "") -> None:
    """아이템 이름. 길면 이름만 줄이고 tail 은 남긴다."""
    room = MOMENT_ROOM - c.width(tail, SIZE_TITLE, True)
    item = c.fit(item, SIZE_TITLE, True, int(room)) + tail
    c.text(MOMENT_X, _ITEM_Y, item, SIZE_TITLE, TEXT, bold=True, anchor="la")


def _star_at(i: int) -> tuple[float, float]:
    """i 번째 별의 가운데. 게임처럼 다섯 개씩 묶어 한 줄에 열다섯."""
    row, k = divmod(i, _IN_ROW)
    x = MOMENT_X + _STAR + k * _STEP + k // _IN_GROUP * _GROUP_GAP
    return x, _STARS_Y + row * _STAR_ROW


def render_success(
    star: EnhanceStar, count: int, *, badge: str | None = None, motion: bool
) -> bytes:
    """count = 성공한 뒤의 별 수. 마지막 별이 커졌다 제 크기로 붙는다."""
    gold = COLOR["starforce"]
    c = _base(star, texts.NEWS_STAR_CARD.format(star=count), gold, badge)
    for i in range(count):
        c.star(*_star_at(i), _STAR, gold if i < count - 1 else LINE)
    _item(c, star.item)

    def last_star(c: Canvas, step: int) -> None:
        if size := _LAST_STAR[step]:
            c.star(*_star_at(count - 1), _STAR * size, gold)

    return hop_once(c, star.image, star.jump, last_star, motion=motion)


def render_legend(
    star: EnhanceStar,
    tail: str,
    *,
    tries: str = "",
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """tail = 잠재 종류(` · 잠재`), tries = `14번 만에`(#306). 레전드리 칸이 왼쪽부터 차오른다."""
    c = _base(star, texts.NEWS_LEGEND_CARD, COLOR["potential"], badge)
    before, after = GRADE_COLORS["유니크"], GRADE_COLORS["레전드리"]
    _grade(c, MOMENT_X, _BEFORE_W, "유니크", DARK, before)
    middle = _GRADE_Y + _GRADE_H / 2
    arrow_x = (MOMENT_X + _BEFORE_W + _AFTER_X) / 2
    c.text(arrow_x, middle, "▶", SIZE_BODY, MUTED, anchor="mm")
    if tries:
        c.text(_TRIES_X, middle, tries, SIZE_TITLE, TEXT, bold=True, anchor="lm")
    _item(c, star.item, tail)
    _grade(c, _AFTER_X, _AFTER_W, "레전드리", after, PANEL, after)
    full = Canvas(_AFTER_W, _GRADE_H)
    _grade(full, 0, _AFTER_W, "레전드리", DARK, after, y=0)

    def fill(c: Canvas, step: int) -> None:
        width = round(_AFTER_W * SCALE * _FILLED[step])
        part = full.image.crop((0, 0, width, _GRADE_H * SCALE))
        c.image.paste(part, (_AFTER_X * SCALE, _GRADE_Y * SCALE))

    return hop_once(c, star.image, star.jump, fill, motion=motion)


def _grade(
    c: Canvas, x, width, name: str, color: RGB, fill: RGB, line=None, *, y=_GRADE_Y
) -> None:
    c.box(x, y, x + width, y + _GRADE_H, PX["radius-sm"], fill, outline=line)
    at = (x + width / 2, y + _GRADE_H / 2)
    c.text(*at, name, SIZE_BODY, color, bold=True, anchor="mm")


def render_destroy(star: EnhanceStar, count: int, *, badge: str | None = None) -> bytes:
    """count = 파괴되기 전의 별 수. 별이 모두 꺼져 있고 움직이지 않는다."""
    big = texts.NEWS_DESTROY_CARD.format(star=count)
    c = _base(star, big, COLOR["destroy"], badge)
    for i in range(count):
        c.star(*_star_at(i), _STAR, STAND)
    _item(c, star.item)
    moment_body(c, load_character(star.image))
    return c.png()
