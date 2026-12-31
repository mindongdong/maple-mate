"""메이플 업적 소식 카드 — 혼자 이룬 순간, 같은 업적을 이룬 친구들, 일일 소식의 한 사람 (순수 렌더, #310).

업적은 계정에 붙어 어느 캐릭터가 이뤘는지 알 수 없다. 그래서 캐릭터 이름은 별명을 그릴 수 없을 때만 적는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import texts
from .canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .card_parts import (
    MOMENT_ROOM,
    MOMENT_X,
    corner_badge,
    hop_once,
    moment_card,
    play_once,
    same_size,
)
from .tokens import PX, RGB

MAX_TOGETHER = 3  # 넘친 사람은 부르는 쪽이 글로 적는다

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_PAD = PX["space-4"]
_BIG_SIZES = (SIZE_MOMENT, SIZE_VALUE)
# 별명의 밑선에서 큰 글, 한 일, 게임 안의 이름까지
_NAME_Y, _BIG = 52, 14
_HOW, _GAME = 84, 134
_LOWER = 36  # 몇 번째인지의 칸이 없으면 글을 이만큼 내린다
_TILE_Y = 222
_TILE_W, _TILE_H = 206, 70

_FLOOR, _TOGETHER_HEIGHT = 322, 386
_CENTERS = {2: (230, 550), 3: (150, 390, 630)}
_NAME_ROOM = {2: 300, 3: 220}
_ZOOM, _HALF, _TALL = 2.5, 44, 78
_HOP = 18
_HOPS = (
    _HOP // 2,
    _HOP,
    _HOP // 2,
)  # 한 사람이 뛰는 세 장. 한 장 쉬고 다음 사람이 뛴다


@dataclass(frozen=True)
class Winner:
    """업적을 이룬 한 사람. 그림이 없거나 깨졌으면 실루엣이다."""

    name: str  # 서버 별명
    character: str  # 별명을 그릴 수 없을 때 대신 쓴다
    image: bytes | None  # 서 있는 그림
    jump: bytes | None  # 뛰는 그림


def _shown(winner: Winner) -> str:
    return Canvas(1, 1).printable(winner.name) or winner.character


def _game_name(c: Canvas, x: float, y: float, name: str, room: float) -> None:
    """`업적 ‘대적자! 대적자! 대적자!’`. 길면 이름만 줄이고 닫는 따옴표는 남긴다."""
    label, quoted = texts.NEWS_GAME_NAME.split("‘", 1)
    left = room - c.width(label + quoted.format(name="‘"), SIZE_BODY, False)
    name = "‘" + quoted.format(name=c.fit(name, SIZE_BODY, False, int(left)))
    c.text(x, y, label, SIZE_BODY, MUTED, anchor="la")
    x += c.width(label, SIZE_BODY, False)
    c.text(x, y, name, SIZE_BODY, TEXT, anchor="la")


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
    """what = `하드 세렌`, how = `1인 격파`, place = `가장 먼저`. 한 번 폴짝 뛰고 멈춘다."""
    base = _NAME_Y + (0 if place else _LOWER)
    name = _shown(winner)
    c = moment_card(name, name, badge, y=base)
    size = same_size(c, [what], MOMENT_ROOM, _BIG_SIZES)
    y = base + _BIG + (SIZE_MOMENT - size) * 0.6
    c.text(MOMENT_X - 2, y, what, size, NAME, bold=True, anchor="la")
    how = f"{how}!"
    c.text(MOMENT_X, base + _HOW, how, SIZE_VALUE, ACCENT, bold=True, anchor="la")
    _game_name(c, MOMENT_X, base + _GAME, game_name, MOMENT_ROOM)
    if place:
        right, bottom = MOMENT_X + _TILE_W, _TILE_Y + _TILE_H
        c.box(MOMENT_X, _TILE_Y, right, bottom, PX["radius-md"], TILE)
        label, x = texts.NEWS_GAME_AMONG, MOMENT_X + PX["space-3"]
        c.text(x, _TILE_Y + 11, label, SIZE_SMALL, MUTED, anchor="la")
        c.text(x, _TILE_Y + 35, place, SIZE_TITLE, NAME, bold=True, anchor="la")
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
    base = Canvas(WIDTH, _TOGETHER_HEIGHT)
    room = (corner_badge(base, badge) if badge else WIDTH - _PAD) - _PAD
    size = same_size(base, [f"{what} {how}!"], room, _BIG_SIZES)
    base.text(_PAD, 16, what, size, NAME, bold=True, anchor="la")
    x = _PAD + base.width(f"{what} ", size, True)
    base.text(x, 16, f"{how}!", size, ACCENT, bold=True, anchor="la")
    _game_name(base, _PAD, 28 + size, game_name, WIDTH - _PAD * 2)
    base.box(_PAD, _FLOOR - 1, WIDTH - _PAD, _FLOOR + 2, 1, LINE)

    people = []
    for x, winner in zip(_CENTERS[len(winners)], winners, strict=True):
        name = base.fit(_shown(winner), SIZE_NAME, True, _NAME_ROOM[len(winners)])
        base.text(x, _FLOOR + 14, name, SIZE_NAME, NAME, bold=True)
        images = [load_character(image) for image in (winner.image, winner.jump)]
        still, jump = (image and fade_sides(image, _HALF) for image in images)
        people.append((x, still or jump, jump or still))

    def frame(step: int):
        c = Canvas(WIDTH, base.image.height // SCALE)
        c.image.paste(base.image)
        for i, (x, still, jump) in enumerate(people):
            turn = step - 1 - i * (len(_HOPS) + 1)
            up = _HOPS[turn] if still and 0 <= turn < len(_HOPS) else 0
            image = jump if up else still
            place = {"zoom": _ZOOM, "half": _HALF, "height": _TALL}
            c.character(image, x, _FLOOR - up, **place, among=(still, jump))
        return c.image

    if not motion or not any(still for _, still, _ in people):
        return play_once([frame(0)], [0], motion=False)
    count = len(people) * (len(_HOPS) + 1) + 1
    ms = [200, *[70] * (count - 1)]
    return play_once([frame(i) for i in range(count)], ms, motion=True)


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
    steps = [82 if game_name else 52 for _, game_name in feats]
    tall = SIZE_NAME + 20 + sum(steps) + (SIZE_BODY if rest else 0)
    top = (316 - tall) / 2
    name = _shown(winner)
    c = moment_card(name, name, badge, y=top + SIZE_NAME - 4)
    y = top + SIZE_NAME + 20
    colors: list[RGB] = [ACCENT, *[NAME] * len(feats)]
    for (label, game_name), step, color in zip(feats, steps, colors, strict=False):
        size = same_size(c, [label], MOMENT_ROOM, (SIZE_VALUE, SIZE_NAME))
        label = c.fit(label, size, True, MOMENT_ROOM)
        c.text(MOMENT_X, y, label, size, color, bold=True, anchor="la")
        if game_name:
            _game_name(c, MOMENT_X, y + 46, game_name, MOMENT_ROOM)
        y += step
    if rest:
        c.text(MOMENT_X, y, rest, SIZE_BODY, TEXT, anchor="la")
    return hop_once(c, winner.image, winner.jump, motion=motion)
