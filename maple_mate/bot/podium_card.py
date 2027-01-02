"""시상대 카드 — 금속 단상 위를 걷는 캐릭터와 그 아래 순위 얼굴 칸 (순수 렌더, ADR-0033, #296).

넘긴 순서대로 왼쪽부터 세운다. 단상의 높이와 금속은 순위만 따른다. 둘이면 앞선 사람이 크고 주황이며,
차이가 가운데에 가장 크게 선다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    METAL,
    MUTED,
    NAME,
    NEUTRAL,
    PAD,
    SIZE_BIG,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    Tint,
    load_character,
    span,
)
from .card_parts import both_names, moving, name_row, name_tag, same_size, title_row
from .rank_card import RankCell, cell_row, draw_rank_cells

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_FLOOR = 462  # 세 명부터의 바닥선
_TOPS = {1: 254, 2: 298, 3: 322, 4: 334, 5: 344}  # 순위 → 단상의 위. 그 뒤는 4위와 같다
_DIGITS = {1: SIZE_HERO, 2: SIZE_MOMENT, 3: SIZE_MOMENT}  # 그 밖은 SIZE_BIG
_SHINE = {1: 0.62, 2: 0.42, 3: 0.55}  # 금속빛의 세기. 그 밖은 0.2
_PLAIN = (NAME, *NEUTRAL[1:])  # 4위부터의 숫자
_GAP = 14  # 단상 사이
_HEAD = 56  # 캐릭터가 넘지 않는 높이. 제목 줄 바로 아래
_HALF = 46  # 캐릭터를 남길 좌우 폭(원본 px)
# 두 명
_PAIR_FLOOR, _PAIR_HEIGHT = 412, 508
_PAIR_X, _PAIR_WIDTH = (168, 612), 252
_CLOSE_X = (252, 528)  # 가운데를 비우지 않을 때
_AHEAD, _BEHIND, _EVEN = (262, 3.1), (340, 2.3), (300, 2.7)  # (단상의 위, 배율)
_CENTER_ROOM = 240  # 가운데 차이의 폭
_PAIR_ROOM = 272  # 이름의 폭


@dataclass(frozen=True)
class Stand:
    """단상에 서는 한 사람. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    owner: str  # 서버 별명. 없으면 빈 문자열
    value: str
    rank: int
    sub: str = ""  # 단상 안 값 아래의 한 줄. 예: `-1.1억`, `12번 중 5번 성공`
    place: str = ""  # 둘이 설 때 이름 밑에 적는 순위. 예: `서버 2위`
    frames: Sequence[bytes] = ()


@dataclass(frozen=True)
class _Spot:
    """한 사람이 서는 자리."""

    x: float
    top: float
    zoom: float


def render_podium(
    stands: Sequence[Stand],
    *,
    title: str,
    cells: Sequence[RankCell] = (),
    gap: str = "",
    gap_note: tuple[str, str] = ("", ""),
    close: bool = False,
    frame_ms: int,
    motion: bool = True,
    png: bool = False,
    **marks,
) -> bytes:
    """1~5명과 얼굴 칸들 → 계속 걷는 그림. 그림이 하나도 없으면 실루엣만 있는 멈춘 그림이다.

    motion 은 `Config.card_motion` 이고, 끄면 걷기의 둘째 장(`A02.1`)만 보낸다. png 는 그 한 장을 PNG 로 준다.
    gap 은 두 명일 때 가운데에 놓는 차이, gap_note 는 그 밑의 (앞선 사람, 이어 적을 말)이다. close 는 차이가
    없는 두 사람을 붙여 세운다(공유 링크). marks 는 `title_row` 에 넘기는 표시다.
    """
    if len(stands) == 2:
        base, spots = _pair(stands, gap, gap_note, _CLOSE_X if close else _PAIR_X)
    else:
        base, spots = _podium(stands, cells)
    walks = []  # 사람마다 (걷는 장들, 머리 끝과 발)
    for stand in stands:
        images = [load_character(frame) for frame in stand.frames]
        if not images or any(image is None for image in images):
            images = []
        walks.append((images, span(images, _HALF) if images else None))

    frames = []
    steps = range(max(len(images) for images, _ in walks) or 1) if motion else (1,)
    for i in steps:
        c = base.copy()
        # 낮은 단상부터 그려 날개와 망토가 옆 단상의 값을 가리지 않게 한다.
        for k in sorted(range(len(stands)), key=lambda k: -spots[k].top):
            (images, reach), spot = walks[k], spots[k]
            c.character(
                images[i % len(images)] if images else None,
                spot.x,
                spot.top + 3,
                zoom=spot.zoom,
                room=spot.top - _HEAD,
                half=_HALF,
                reach=reach,
            )
        title_row(c, title, **marks)  # 높은 장식이 글을 가리지 않게 맨 나중에
        frames.append(c)
    if len(frames) == 1:
        return frames[0].still(png=png)
    return moving([frame.image for frame in frames], [frame_ms] * len(frames))


def _podium(
    stands: Sequence[Stand], cells: Sequence[RankCell]
) -> tuple[Canvas, list[_Spot]]:
    """한 명이나 세 명부터. 네 명부터는 `내 캐릭터 전투력` 과 공유 링크만 쓴다."""
    many = max(3, len(stands))
    column = (WIDTH - PAD * 2 - _GAP * (many - 1)) / many
    middle = (len(stands) - 1) / 2
    spots = [
        _Spot(
            WIDTH / 2 + (i - middle) * (column + _GAP),
            _TOPS.get(stand.rank, _TOPS[4]),
            2.75 if many == 3 else 2.3,
        )
        for i, stand in enumerate(stands)
    ]
    bottom = _FLOOR + 56 + name_row(Canvas(1, 1), stands)
    rows, high = -(-len(cells) // 3), cell_row(cells)
    lights = ((WIDTH / 2, 130, 330, 0.2), (WIDTH / 2, 20, 520, 0.08))
    c = Canvas(WIDTH, bottom + (rows * high + 10 if rows else 0), lights)
    for stand, spot in zip(stands, spots, strict=True):
        metal, shine = METAL.get(stand.rank, NEUTRAL), _SHINE.get(stand.rank, 0.2)
        c.stage(spot.x, column, spot.top, _FLOOR, metal, shine)
    c.hair(PAD, WIDTH - PAD, _FLOOR, 0.9)

    values = [stand.value for stand in stands]
    sizes = (SIZE_VALUE, SIZE_NAME, SIZE_BODY, SIZE_NOTE)
    size = same_size(c, values, column - 16, sizes, number=True)
    for stand, spot in zip(stands, spots, strict=True):
        digit = _DIGITS.get(stand.rank, SIZE_BIG)
        shine = (NAME, *METAL[stand.rank][:2]) if stand.rank in METAL else _PLAIN
        at = spot.x, spot.top + 20 + digit * 0.73
        if not stand.value:  # 숫자만 있으면 단상의 가운데
            at = spot.x, (spot.top + _FLOOR) / 2 + digit * 0.36
        c.text(*at, str(stand.rank), digit, shine, bold=True, anchor="ms")
        y = _FLOOR - (40 if stand.sub else 34)
        c.number(spot.x, y, stand.value, size, NAME, unit=TEXT, anchor="ms")
        if stand.sub:
            sub = c.fit(stand.sub, SIZE_NOTE, False, column - 12)
            c.text(spot.x, _FLOOR - 14, sub, SIZE_NOTE, TEXT, anchor="ms")
        name_tag(c, spot.x, _FLOOR + 36, column, owner=stand.owner, name=stand.name)

    width = (WIDTH - PAD * 2) / 3
    places = []
    for i in range(rows):
        row = cells[i * 3 : i * 3 + 3]  # 모자란 줄은 가운데로 모은다
        x = (WIDTH - len(row) * width) / 2
        y = bottom + i * high + high / 2
        places += [(x + j * width, y) for j in range(len(row))]
    draw_rank_cells(c, cells, places, width)
    return c, spots


def _pair(
    stands: Sequence[Stand], gap: str, note: tuple[str, str], xs: tuple[float, float]
) -> tuple[Canvas, list[_Spot]]:
    """둘. 앞선 사람만 높고 크고 주황이다. 공동 순위면 둘이 같다."""
    best = min(stand.rank for stand in stands)
    even = all(stand.rank == best for stand in stands)
    ahead = [not even and stand.rank == best for stand in stands]
    spots = [
        _Spot(x, *(_EVEN if even else _AHEAD if first else _BEHIND))
        for x, first in zip(xs, ahead, strict=True)
    ]
    light = xs[ahead.index(True)] if any(ahead) else WIDTH / 2
    c = Canvas(WIDTH, _PAIR_HEIGHT, ((light, 120, 300, 0.24),))
    if any(ahead):
        c.glow(light, 200, 260, ACCENT[1], 0.1)
    for spot, first in zip(spots, ahead, strict=True):
        metal: Tint = ACCENT if first else NEUTRAL
        shine = 0.34 if first else 0.16
        c.stage(spot.x, _PAIR_WIDTH, spot.top, _PAIR_FLOOR, metal, shine)
    c.hair(PAD, WIDTH - PAD, _PAIR_FLOOR, 0.9)

    room = _PAIR_WIDTH - 24
    for stand, spot, first in zip(stands, spots, ahead, strict=True):
        sizes = (SIZE_BIG, SIZE_VALUE, SIZE_NAME) if first else (SIZE_VALUE, SIZE_NAME)
        size = same_size(c, [stand.value], room, sizes, number=True)
        middle = (spot.top + _PAIR_FLOOR) / 2 + (0 if stand.sub else 12)
        color = NAME if first or even else TEXT
        c.number(spot.x, middle, stand.value, size, color, unit=TEXT, anchor="ms")
        if stand.sub:
            sub = c.fit(stand.sub, SIZE_NOTE, False, room)
            c.text(spot.x, middle + 25, sub, SIZE_NOTE, TEXT, anchor="ms")
        _pair_name(c, stand, spot.x)
    if gap:
        size = same_size(c, [gap], _CENTER_ROOM, (SIZE_MOMENT, SIZE_BIG), number=True)
        color = ACCENT[:2] if any(ahead) else NAME
        at = WIDTH / 2, 176
        c.number(*at, gap, size, color, unit=ACCENT[1], anchor="ms")
    owner, more = note
    if more:  # 넘치면 별명만 줄인다
        owner = c.fit(owner, SIZE_BODY, False, 250 - c.width(more, SIZE_BODY, False))
        c.text(WIDTH / 2, 214, owner + more, SIZE_BODY, TEXT, anchor="ms")
    return c, spots


def _pair_name(c: Canvas, stand: Stand, x: float) -> None:
    """별명, 그 아래에 메달과 `서버 2위 · 핑크빈`."""
    owner, name = both_names(c, stand.owner, stand.name)
    owner = c.fit(owner, SIZE_NAME, True, _PAIR_ROOM)
    c.text(x, _PAIR_FLOOR + 38, owner, SIZE_NAME, NAME, bold=True, anchor="ms")
    mark = 30 if stand.rank in METAL else 0
    rank = f"{stand.place} · " if name else stand.place
    room = _PAIR_ROOM - mark - c.width(rank, SIZE_NOTE, False)
    line = rank + (c.fit(name, SIZE_NOTE, False, room) if name else "")
    left = x - (mark + c.width(line, SIZE_NOTE, False)) / 2
    y = _PAIR_FLOOR + 70
    if mark:
        c.medal(left + 11, y - 6, 11, stand.rank)
    c.text(left + mark, y, line, SIZE_NOTE, MUTED)
