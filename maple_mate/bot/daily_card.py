"""일일 소식 카드 PNG — 한 명은 뛰는 전신, 두세 명은 나란히, 네 명부터 얼굴 줄 (순수 렌더, #126).

한 사람은 한 자리에만 나온다. 두 명부터는 모두 축하할 사람이라 아무도 주황으로 칠하지 않는다.
강화 소식(#125)은 한 명 모양에 아이템과 캐릭터 이름을 더한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    BADGE_ROW,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    load_character,
)
from .tokens import PX, RGB

MAX_STARS = 10  # 넘친 사람은 부르는 쪽이 글로 적는다

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_GAP, _SPACE, _PAD = PX["space-2"], PX["space-3"], PX["space-4"]
_SOLO_HEIGHT, _SOLO_FLOOR, _SOLO_TEXT_X = 236, 216, 290
_SOLO_ROOM = WIDTH - _SOLO_TEXT_X - _PAD
_FLOOR = 254
_CENTERS = {2: (234, 546), 3: (138, 390, 642)}
_NAME_WIDTH = 236
_FEAT_ROW = 32
_ROW, _FACE = 72, 52
_FACE_PAD = (_ROW - _FACE) / 2
_ROW_NAME = 150  # 한 일이 길어도 이름에 남기는 폭. 이름이 짧으면 그만큼만


@dataclass(frozen=True)
class Star:
    """소식의 주인공 한 명."""

    name: str  # 서버 별명
    feats: Sequence[str]  # "Lv.288", "전투력 5억", "서준 님을 역전", "22성 성공"
    image: bytes | None  # 없거나 깨졌으면 실루엣
    alt_name: str = ""  # name 에 그릴 수 있는 글자가 없을 때
    rest: str = ""  # "외 1건". 얼굴 줄에서만 쓰고, 한 일이 길어도 남긴다


@dataclass(frozen=True)
class EnhanceStar:
    """강화 소식의 주인공."""

    name: str  # 서버 별명
    character: str  # 강화한 캐릭터
    first: str  # "★ 22성 성공!"
    color: RGB  # 첫 줄의 분야색
    item: str
    tail: str  # 레전드리의 잠재 종류. 아이템 이름이 길어도 남긴다
    image: bytes | None  # 없거나 깨졌으면 실루엣


def render_daily(
    stars: Sequence[Star], *, badge: str | None = None, rows: bool = False
) -> bytes:
    """stars 는 싣는 순서대로 1~10명. rows = 인원과 상관없이 얼굴 줄로."""
    kind = {1: _solo, 2: _together, 3: _together}.get(len(stars), _rows)
    if rows:
        kind = _rows
    canvas = kind(stars, BADGE_ROW if badge else 0)
    if badge:
        canvas.badge(badge)
    return canvas.png()


def _name(c: Canvas, star: Star, size: int, limit: int) -> str:
    return c.fit(c.printable(star.name) or star.alt_name, size, True, limit)


def _alone(image: bytes | None, extra: int) -> Canvas:
    c = Canvas(WIDTH, _SOLO_HEIGHT + extra)
    body = load_character(image)
    c.character(body, 150, _SOLO_FLOOR, zoom=2.5, half=44, height=78)
    return c


def _beside(c: Canvas, y: int, first: str, color: RGB, name: str) -> None:
    """전신 옆의 한 일과 이름."""
    c.text(_SOLO_TEXT_X, y, first, SIZE_TITLE, color, bold=True, anchor="la")
    name = c.fit(name, SIZE_HERO, True, _SOLO_ROOM)
    c.text(_SOLO_TEXT_X, y + 36, name, SIZE_HERO, NAME, bold=True, anchor="la")


def _solo(stars: Sequence[Star], extra: int) -> Canvas:
    [star] = stars
    c = _alone(star.image, extra)
    first = f"{' · '.join(star.feats)} 달성!"
    _beside(c, 80, first, ACCENT, c.printable(star.name) or star.alt_name)
    return c


def render_enhance(star: EnhanceStar, *, badge: str | None = None) -> bytes:
    """강화 소식 한 건."""
    c = _alone(star.image, BADGE_ROW if badge else 0)
    name = c.printable(star.name) or star.character
    note = star.character if star.character != name else ""  # 같은 이름은 한 번만
    y = 52 if note else 66  # 글 묶음이 카드 가운데에 온다
    _beside(c, y, star.first, star.color, name)
    room = _SOLO_ROOM - c.width(star.tail, SIZE_BODY, False)
    item = c.fit(star.item, SIZE_BODY, False, int(room)) + star.tail
    c.text(_SOLO_TEXT_X, y + 84, item, SIZE_BODY, TEXT, anchor="la")
    if note:
        note = c.fit(note, SIZE_NOTE, False, _SOLO_ROOM)
        c.text(_SOLO_TEXT_X, y + 114, note, SIZE_NOTE, MUTED, anchor="la")
    if badge:
        c.badge(badge)
    return c.png()


def _together(stars: Sequence[Star], extra: int) -> Canvas:
    lines = max(len(star.feats) for star in stars)
    c = Canvas(WIDTH, _FLOOR + 56 + lines * _FEAT_ROW + _SPACE + extra)
    c.box(40, _FLOOR - 1, WIDTH - 40, _FLOOR + 2, 1, LINE)
    for star, x in zip(stars, _CENTERS[len(stars)], strict=True):
        image = load_character(star.image)
        c.character(image, x, _FLOOR, zoom=3, half=42, height=78)
        name = _name(c, star, SIZE_NAME, _NAME_WIDTH)
        c.text(x, _FLOOR + 14, name, SIZE_NAME, NAME, bold=True)
        for i, feat in enumerate(star.feats):
            y = _FLOOR + 54 + i * _FEAT_ROW
            c.text(x, y, feat, SIZE_TITLE, TEXT, bold=True)
    return c


def _rows(stars: Sequence[Star], extra: int) -> Canvas:
    bottom = _PAD + len(stars) * (_ROW + _GAP) - _GAP
    c = Canvas(WIDTH, bottom + (_SPACE + extra if extra else _PAD))
    left, right = _PAD + _FACE_PAD + _FACE + _SPACE, WIDTH - _PAD - _SPACE
    for i, star in enumerate(stars):
        y = _PAD + i * (_ROW + _GAP)
        middle = y + _ROW / 2
        c.box(_PAD, y, WIDTH - _PAD, y + _ROW, PX["radius-md"], TILE)
        image = load_character(star.image)
        c.face(image, _PAD + _FACE_PAD, y + _FACE_PAD, _FACE)
        name = _name(c, star, SIZE_NAME, _ROW_NAME)
        rest = f" · {star.rest}" if star.rest else ""
        most = right - left - _SPACE - c.width(name, SIZE_NAME, True)
        most -= c.width(rest, SIZE_TITLE, True)
        feats = c.fit(" · ".join(star.feats), SIZE_TITLE, True, int(most)) + rest
        c.text(right, middle, feats, SIZE_TITLE, TEXT, bold=True, anchor="rm")
        room = right - c.width(feats, SIZE_TITLE, True) - _SPACE - left
        name = _name(c, star, SIZE_NAME, max(_ROW_NAME, int(room)))
        c.text(left, middle, name, SIZE_NAME, NAME, bold=True, anchor="lm")
    return c
