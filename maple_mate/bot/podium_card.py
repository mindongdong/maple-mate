"""시상대 카드 GIF — 단상 위를 걷는 캐릭터와 그 아래 순위 얼굴 칸 (순수 렌더, ADR-0033).

넘긴 순서대로 왼쪽부터 세운다. 순위, 단상 높이, 주황은 부르는 쪽이 정한다.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from .canvas import (
    ACCENT,
    BADGE_ROW,
    DARK,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    WIDTH,
    Canvas,
    foot_y,
    load_character,
)
from .rank_card import CELL_HEIGHT, RankCell, draw_rank_cell
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_FLOOR_FROM_BOTTOM = 100  # 바닥선 아래 이름 자리
_BASE_HEIGHT = 46  # 숫자가 들어가는 단상 기본 높이
_RATIO_HEIGHT = 74  # ratio 만큼 더하는 높이
_PAD, _GAP = PX["space-4"], PX["space-2"]


@dataclass(frozen=True)
class Stand:
    """단상에 서는 한 사람. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    owner: str  # 이름 아래 작은 글씨(디스코드 별명). 없으면 빈 문자열
    value: str
    ratio: float  # 단상 높이 0~1
    rank: int
    tied: bool = False
    accent: bool = False  # 단상과 순위를 주황으로 (1위)
    mine: bool = False
    frames: Sequence[bytes] = ()


def _layout(count: int) -> tuple[int, int, int, float, int]:
    """(시상대 높이, 단상 폭, 간격, 확대, 좌우 폭). 네다섯 명은 `내 캐릭터 전투력` 만 쓴다."""
    if count >= 4:
        return 420, 138, 6, 2.5, 48
    return 450, 190 if count < 3 else 170, 44, 3, 40


def render_podium(
    stands: Sequence[Stand],
    *,
    cells: Sequence[RankCell] = (),
    badge: str | None = None,
    frame_ms: int,
) -> bytes:
    """1~3명과 얼굴 칸들 → GIF 바이트. 그림이 하나도 없으면 실루엣만 있는 한 장짜리."""
    bottom, *_, half = _layout(len(stands))
    figures = []  # 사람마다 (프레임들, 발 위치)
    for stand in stands:
        images = [load_character(f) for f in stand.frames]
        if not images or any(image is None for image in images):
            figures.append(([], 0))
            continue
        figures.append((images, max(foot_y(image, half) for image in images)))

    count = max((len(images) for images, _ in figures), default=0) or 1
    below = _draw_below(cells, badge, bottom)
    frames = [_draw(stands, figures, i, below) for i in range(count)]
    # 프레임마다 팔레트가 다르면 배경이 깜빡인다 — 전 프레임을 이어 붙여 한 팔레트를 뽑는다.
    # 시상대 밑은 프레임마다 같으므로 첫 프레임 것만 넣는다.
    width, height = below.size
    podium = bottom * SCALE
    strip = Image.new("RGB", (width, height + podium * (count - 1)))
    strip.paste(frames[0])
    for i, frame in enumerate(frames[1:]):
        strip.paste(frame.crop((0, 0, width, podium)), (0, height + i * podium))
    palette = strip.quantize(255, dither=Image.Dither.NONE)
    first, *rest = (
        f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames
    )
    out = io.BytesIO()
    first.save(out, "GIF", save_all=True, append_images=rest, duration=frame_ms, loop=0)
    return out.getvalue()


def _draw_below(
    cells: Sequence[RankCell], badge: str | None, bottom: int
) -> Image.Image:
    """시상대 자리를 비워 둔 카드. 얼굴 칸은 한 줄에 셋, 모자란 줄은 가운데로 모은다."""
    rows = [cells[i : i + 3] for i in range(0, len(cells), 3)]
    height = bottom + (len(rows) * (CELL_HEIGHT + _GAP) - _GAP + _PAD if rows else 0)
    c = Canvas(WIDTH, height + (BADGE_ROW - _GAP if badge else 0))
    width = (WIDTH - _PAD * 2 - _GAP * 2) / 3
    for i, row in enumerate(rows):
        x = (WIDTH - len(row) * width - (len(row) - 1) * _GAP) / 2
        y = bottom + i * (CELL_HEIGHT + _GAP)
        for j, cell in enumerate(row):
            draw_rank_cell(c, cell, x + j * (width + _GAP), y, width)
    if badge:
        c.badge(badge)
    return c.image


def _draw(
    stands: Sequence[Stand],
    figures: list,
    frame: int,
    below: Image.Image,
) -> Image.Image:
    count = len(stands)
    bottom, column, gap, zoom, half = _layout(count)
    floor = bottom - _FLOOR_FROM_BOTTOM
    left = (WIDTH - count * column - (count - 1) * gap) / 2

    c = Canvas(WIDTH, below.height // SCALE)
    c.image.paste(below)
    # 낮은 단상부터 그린다 — 날개·망토가 옆의 높은 단상의 숫자를 가리지 않게.
    for i in sorted(range(count), key=lambda i: (stands[i].ratio, -i)):
        stand, (images, foot) = stands[i], figures[i]
        x = left + i * (column + gap)
        top = floor - round(_BASE_HEIGHT + _RATIO_HEIGHT * stand.ratio)
        c.character(
            images[frame] if images else None,
            x + column / 2,
            top + 3,
            zoom=zoom,
            half=half,
            height=int((top - 5) / zoom),  # 높은 장식은 카드 안에서 자른다
            bottom=foot,
        )
        c.box(
            x,
            top,
            x + column,
            floor,
            PX["radius-sm"],
            ACCENT if stand.accent else LINE,
            corners=(True, True, False, False),
        )
        center = x + column / 2
        color = DARK if stand.accent else NAME
        c.text(center, top + 12, stand.value, SIZE_SMALL, color, bold=True)
        rank = f"{'공동 ' if stand.tied else ''}{stand.rank}위"
        rank_color = ACCENT if stand.accent else MUTED
        c.text(center, floor + 13, rank, SIZE_NOTE, rank_color, bold=True)
        room = column + gap - 4
        name = c.fit(stand.name, SIZE_BODY, True, room)
        c.text(center, floor + 35, name, SIZE_BODY, NAME, bold=True)
        me = " (나)" if stand.mine else ""
        room -= int(c.width(me, SIZE_NOTE, False))
        owner = c.fit(stand.owner, SIZE_NOTE, False, room)
        c.text(center, floor + 62, (owner + me).strip(), SIZE_NOTE, MUTED)
    c.box(34, floor, WIDTH - 34, floor + 3, 1, LINE)
    return c.image
