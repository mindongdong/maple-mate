"""시상대 카드 GIF — 단상 위를 걷는 캐릭터와 그 아래 순위 얼굴 칸 (순수 렌더, ADR-0033, #296).

넘긴 순서대로 왼쪽부터 세운다. 순위와 주황, 차이를 적는 글은 부르는 쪽이 정하고, 단상 높이는
순위만 따른다.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from .canvas import (
    ACCENT,
    DARK,
    LINE,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    SIZE_VALUE,
    STAND,
    TEXT,
    WIDTH,
    Canvas,
    foot_y,
    load_character,
)
from .card_parts import name_tag, same_palette, same_size, title_row
from .rank_card import CELL_HEIGHT, RankCell, draw_rank_cells
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_PAD, _GAP = PX["space-4"], PX["space-2"]
_HEIGHTS = {1: 132, 2: 110, 3: 92, 4: 78, 5: 66}  # 순위 → 단상 높이
_PAIR_HEIGHTS = (92, 70)  # 두 명일 때 앞선 사람과 다른 사람
_NAMES = 88  # 바닥선에서 이름표와 그 아래 여백까지
_BETWEEN = 12  # 단상 사이
_PILL_ROOM = 166  # 두 명 사이의 차이 알약


@dataclass(frozen=True)
class Stand:
    """단상에 서는 한 사람. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    owner: str  # 서버 별명. 없으면 빈 문자열
    value: str
    rank: int
    tied: bool = False
    accent: bool = False  # 단상과 별명을 주황으로 (1위)
    mine: bool = False
    sub: str = ""  # 단상 안 값 아래의 한 줄. 예: `1위와 7160만 차`
    frames: Sequence[bytes] = ()


@dataclass(frozen=True)
class _Layout:
    floor: int  # 바닥선
    column: float  # 단상 폭
    centers: Sequence[float]
    room: int  # 이름표 폭
    heights: Sequence[int]
    zoom: float
    half: int  # 캐릭터를 남길 좌우 폭(원본 px)
    sizes: Sequence[int]  # 값의 글자 크기. 하나라도 넘치면 다음 크기로 모두 줄인다
    margin: int  # 단상 안에서 값 옆에 남길 폭


def _layout(stands: Sequence[Stand]) -> _Layout:
    """네다섯 명은 `내 캐릭터 전투력` 만 쓴다."""
    count = len(stands)
    if count <= 2:
        best = min(stand.rank for stand in stands)
        return _Layout(
            floor=412,
            column=250,
            centers=(170, 610) if count == 2 else (WIDTH / 2,),
            room=290,
            heights=[_PAIR_HEIGHTS[stand.rank != best] for stand in stands],
            zoom=3.5,
            half=48,
            sizes=(SIZE_VALUE, SIZE_NAME),
            margin=16,
        )
    three = count == 3
    column = 228 if three else (WIDTH - _PAD * 2 - _BETWEEN * (count - 1)) / count
    left = (WIDTH - count * column - (count - 1) * _BETWEEN) / 2
    return _Layout(
        floor=392,
        column=column,
        centers=[left + column / 2 + i * (column + _BETWEEN) for i in range(count)],
        room=int(column),
        heights=[_HEIGHTS[stand.rank] for stand in stands],
        zoom=3 if three else 2.5,
        half=44 if three else 48,
        sizes=(SIZE_VALUE, SIZE_NAME)
        if three
        else (SIZE_NAME, SIZE_TITLE, SIZE_BODY, SIZE_SMALL),
        margin=16 if three else 8,
    )


def render_podium(
    stands: Sequence[Stand],
    *,
    title: str,
    cells: Sequence[RankCell] = (),
    gap: str = "",
    frame_ms: int,
    **marks,
) -> bytes:
    """1~5명과 얼굴 칸들 → GIF 바이트. 그림이 하나도 없으면 실루엣만 있는 한 장짜리.

    gap 은 두 명일 때 사이에 놓는 차이, marks 는 `title_row` 에 넘기는 표시다.
    """
    layout = _layout(stands)
    figures = []  # 사람마다 (프레임들, 발 위치)
    for stand in stands:
        images = [load_character(f) for f in stand.frames]
        if not images or any(image is None for image in images):
            figures.append(([], None))
            continue
        figures.append((images, max(foot_y(image, layout.half) for image in images)))

    still = _draw_still(stands, layout, cells)
    count = max((len(images) for images, _ in figures), default=0) or 1
    frames = []
    for i in range(count):
        c = Canvas(WIDTH, still.height // SCALE)
        c.image.paste(still)
        _draw_moving(c, stands, layout, figures, i)
        if gap:
            _draw_gap(c, gap, layout.floor)
        title_row(c, title, **marks)  # 높은 장식이 글을 가리지 않게 맨 나중에
        frames.append(c.image)
    first, *rest = same_palette(frames)
    out = io.BytesIO()
    first.save(out, "GIF", save_all=True, append_images=rest, duration=frame_ms, loop=0)
    return out.getvalue()


def _draw_still(
    stands: Sequence[Stand], layout: _Layout, cells: Sequence[RankCell]
) -> Image.Image:
    """장마다 같은 것 — 바닥선, 이름표, 얼굴 칸. 칸은 한 줄에 셋, 모자란 줄은 가운데로 모은다."""
    rows = [cells[i : i + 3] for i in range(0, len(cells), 3)]
    bottom = layout.floor + _NAMES
    height = bottom + (
        len(rows) * (CELL_HEIGHT + _GAP) - _GAP + _PAD - 4 if rows else 0
    )
    c = Canvas(WIDTH, height)
    c.box(_PAD, layout.floor, WIDTH - _PAD, layout.floor + 3, 1, LINE)
    for stand, cx in zip(stands, layout.centers, strict=True):
        name_tag(
            c,
            cx,
            layout.floor + 14,
            layout.room,
            owner=stand.owner,
            name=stand.name,
            rank=f"{'공동 ' if stand.tied else ''}{stand.rank}위",
            accent=stand.accent,
            mine=stand.mine,
            size=min(SIZE_NAME, _value_size(c, stands, layout)),
        )
    width = (WIDTH - _PAD * 2 - _GAP * 2) / 3
    spots = []
    for i, row in enumerate(rows):
        x = (WIDTH - len(row) * width - (len(row) - 1) * _GAP) / 2
        y = bottom - 4 + i * (CELL_HEIGHT + _GAP)
        spots += [(x + j * (width + _GAP), y) for j in range(len(row))]
    draw_rank_cells(c, cells, spots, width)
    return c.image


def _value_size(c: Canvas, stands: Sequence[Stand], layout: _Layout) -> int:
    room = layout.column - layout.margin
    return same_size(c, [stand.value for stand in stands], room, layout.sizes)


def _draw_moving(
    c: Canvas,
    stands: Sequence[Stand],
    layout: _Layout,
    figures: Sequence[tuple],
    frame: int,
) -> None:
    """캐릭터와 단상. 낮은 단상부터 그려 날개와 망토가 옆 단상의 값을 가리지 않게 한다."""
    size = _value_size(c, stands, layout)
    subs = [stand.sub for stand in stands]
    sub_size = same_size(
        c, subs, layout.column - 12, (SIZE_BODY, SIZE_SMALL), bold=False
    )
    for i in sorted(range(len(stands)), key=lambda i: (layout.heights[i], -i)):
        stand, (images, foot), cx = stands[i], figures[i], layout.centers[i]
        top = layout.floor - layout.heights[i]
        c.character(
            images[frame] if images else None,
            cx,
            top + 3,
            zoom=layout.zoom,
            half=layout.half,
            height=int((top - 6) / layout.zoom),  # 높은 장식도 카드 안에 있다
            bottom=foot,
            among=images,
        )
        c.box(
            cx - layout.column / 2,
            top,
            cx + layout.column / 2,
            layout.floor,
            PX["radius-sm"],
            ACCENT if stand.accent else STAND,
            corners=(True, True, False, False),
        )
        middle = (top + layout.floor) / 2 + 1
        y = middle - 14 if stand.sub else middle
        color = DARK if stand.accent else NAME
        c.text(cx, y, stand.value, size, color, bold=True, anchor="mm")
        if stand.sub:
            color = DARK if stand.accent else TEXT
            c.text(cx, middle + 20, stand.sub, sub_size, color, anchor="mm")


def _draw_gap(c: Canvas, gap: str, floor: int) -> None:
    """두 단상 사이의 바닥에 놓는 차이."""
    for size in (SIZE_TITLE, SIZE_BODY, SIZE_SMALL):
        if c.pill_width(gap, size) <= _PILL_ROOM:
            break
    middle = floor - 36
    c.pill(WIDTH / 2, middle - size / 2 - PX["space-2"], gap, size, DARK, ACCENT)
