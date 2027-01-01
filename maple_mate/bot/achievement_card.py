"""메이플 업적 소식 카드 — 혼자 이룬 순간, 같은 업적을 이룬 친구들, 일일 소식의 한 사람 (순수 렌더, #310).

업적은 계정에 붙어 어느 캐릭터가 이뤘는지 알 수 없다. 그래서 캐릭터 이름은 별명을 그릴 수 없을 때만 적는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import texts
from .canvas import (
    ACCENT,
    GOLD,
    MUTED,
    NAME,
    PAD,
    SIZE_BIG,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
)
from .card_parts import (
    MOMENT_END,
    MOMENT_HEIGHT,
    MOMENT_ROOM,
    MOMENT_X,
    corner_badge,
    hop_in_turn,
    hop_once,
    moment_name,
    moment_stage,
    same_size,
)

MAX_TOGETHER = 3  # 넘친 사람은 부르는 쪽이 글로 적는다

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_SIZES = (SIZE_BIG, SIZE_VALUE, SIZE_NAME)
_FLOOR, _TOGETHER_HEIGHT = 340, 406
_CENTERS = {2: (260, 520), 3: (150, 390, 630)}
_NAME_ROOM = {2: 250, 3: 220}


@dataclass(frozen=True)
class Winner:
    """업적을 이룬 한 사람. 그림이 없거나 깨졌으면 실루엣이다."""

    name: str  # 서버 별명
    character: str  # 별명을 그릴 수 없을 때 대신 쓴다
    image: bytes | None  # 서 있는 그림
    jump: bytes | None  # 뛰는 그림


def _shown(winner: Winner) -> str:
    return Canvas(1, 1).printable(winner.name) or winner.character


def _game_name(
    c: Canvas, x: float, y: float, name: str, room: float, anchor: str = "ls"
) -> None:
    """`업적 ‘대적자! 대적자! 대적자!’`. 길면 이름만 줄이고 닫는 따옴표는 남긴다."""
    left = room - c.width(texts.NEWS_GAME_NAME.format(name=""), SIZE_NOTE, False)
    name = c.fit(name, SIZE_NOTE, False, left)
    line = texts.NEWS_GAME_NAME.format(name=name)
    c.text(x, y, line, SIZE_NOTE, MUTED, anchor=anchor)


def render_achievement(
    winner: Winner,
    what: str,
    how: str,
    game_name: str,
    *,
    place: str = "",
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """what = `하드 세렌`, how = `1인 격파`, place = `이 서버에서 첫 번째`. 한 번 폴짝 뛰고 멈춘다."""
    down = 0 if place else 14
    name = _shown(winner)
    c = moment_stage(GOLD[1], 0.14)
    moment_name(c, name, name, 84 + down, badge)
    size = same_size(c, [what], MOMENT_ROOM, _SIZES)
    c.text(MOMENT_X - 1, 134 + down, what, size, NAME, bold=True)
    c.text(MOMENT_X, 180 + down, how, SIZE_VALUE, GOLD[:2], bold=True)
    c.hair(MOMENT_X, MOMENT_END, 212 + down, 0.7)
    _game_name(c, MOMENT_X, 248 + down, game_name, MOMENT_ROOM)
    c.text(MOMENT_X, 280, place, SIZE_BODY, GOLD[1])
    return hop_once(c, winner.image, winner.jump, motion=motion)


def render_achievement_together(
    winners: Sequence[Winner],
    what: str,
    how: str,
    game_name: str,
    *,
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """같은 확인에서 같은 업적을 이룬 두세 명. 왼쪽부터 한 번씩 폴짝 뛴다."""
    c = Canvas(WIDTH, _TOGETHER_HEIGHT, ((WIDTH / 2, 200, 380, 0.2),))
    c.glow(WIDTH / 2, 240, 260, GOLD[1], 0.1)
    down = 34 if badge else 0
    if badge:
        corner_badge(c, badge)
    size = same_size(c, [f"{what} {how}"], WIDTH - PAD * 2, _SIZES)
    x = (WIDTH - c.width(f"{what} {how}", size, True)) / 2
    c.text(x, 66 + down, what, size, NAME, bold=True)
    x += c.width(f"{what} ", size, True)
    c.text(x, 66 + down, how, size, GOLD[:2], bold=True)
    at = WIDTH / 2, 98 + down
    _game_name(c, *at, game_name, WIDTH - PAD * 2, "ms")
    c.hair(PAD, WIDTH - PAD, _FLOOR, 1)
    count = len(winners)
    for x, winner in zip(_CENTERS[count], winners, strict=True):
        name = c.fit(_shown(winner), SIZE_NAME, True, _NAME_ROOM[count])
        c.text(x, _FLOOR + 42, name, SIZE_NAME, NAME, bold=True, anchor="ms")
    people = [
        (x, winner.image, winner.jump)
        for x, winner in zip(_CENTERS[count], winners, strict=True)
    ]
    room = _FLOOR - 116 - down
    return hop_in_turn(c, people, _FLOOR + 1, zoom=2.7, room=room, motion=motion)


def render_achievement_day(
    winner: Winner,
    feats: Sequence[tuple[str, str]],
    *,
    rest: str = "",
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """일일 소식에 한 사람뿐이고 업적이 있을 때. feats = (`하드 스우 1인 격파`, 게임 안의 이름)으로 1~3건.

    업적이 아닌 일은 게임 안의 이름이 비어 있다. 세 건이면 자리가 없어 이름을 빼고, rest(`외 1건`)를 붙인다.
    """
    if len(feats) > 2:
        feats = [(label, "") for label, _ in feats]
    steps = [80 if game_name else 48 for _, game_name in feats]
    tall = 44 + sum(steps) + (24 if rest else 0)
    y = (MOMENT_HEIGHT - tall) / 2 + 22
    name = _shown(winner)
    c = moment_stage(GOLD[1], 0.14)
    moment_name(c, name, name, y, badge)
    y += 48
    for i, ((label, game_name), step) in enumerate(zip(feats, steps, strict=True)):
        size = same_size(c, [label], MOMENT_ROOM, (SIZE_VALUE, SIZE_NAME))
        label = c.fit(label, size, True, MOMENT_ROOM)
        c.text(MOMENT_X, y, label, size, NAME if i else ACCENT[:2], bold=True)
        if game_name:
            _game_name(c, MOMENT_X, y + 32, game_name, MOMENT_ROOM)
        y += step
    c.text(MOMENT_X, y - 8, rest, SIZE_BODY, TEXT)
    return hop_once(c, winner.image, winner.jump, motion=motion)
