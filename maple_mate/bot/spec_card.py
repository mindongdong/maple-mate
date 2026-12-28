"""`/스펙` 비교 카드 GIF — 전투력 순위대로 단상 위를 걷는 캐릭터 (순수 렌더, ADR-0033).

왼쪽부터 1위. 단상 높이는 1위 대비 전투력 비율이고, 1위 단상만 주황색이다.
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
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_NOTE,
    SIZE_SMALL,
    WIDTH,
    Canvas,
    foot_y,
    load_character,
)
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_W = WIDTH
_FLOOR_FROM_BOTTOM = 100  # 바닥선 아래 이름 자리
_BASE_HEIGHT = 46  # 전투력 글씨가 들어가는 단상 기본 높이
_RATIO_HEIGHT = 74  # 1위 대비 비율만큼 더하는 높이


@dataclass(frozen=True)
class Climber:
    """단상에 서는 캐릭터 1명. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    owner: str  # 이름 아래 작은 글씨(디스코드 별명). 없으면 빈 문자열
    power: int | None  # 단상 높이 기준
    power_text: str
    frames: Sequence[bytes] = ()


def _layout(count: int) -> tuple[int, int, int, float, int]:
    """(카드 높이, 단상 폭, 간격, 확대, 좌우 폭) — 인원이 적으면 크게."""
    if count >= 4:
        return 420, 138, 6, 2.5, 48
    return 450, 190 if count < 3 else 170, 44, 3, 40


def render_spec_card(climbers: Sequence[Climber], *, frame_ms: int) -> bytes:
    """순위순 1~5명 → GIF 바이트. 그림이 하나도 없으면 실루엣만 있는 한 장짜리 GIF."""
    half = _layout(len(climbers))[-1]
    figures = []  # 사람마다 (프레임들, 발 위치)
    for climber in climbers:
        images = [load_character(f) for f in climber.frames]
        if not images or any(image is None for image in images):
            figures.append(([], 0))
            continue
        figures.append((images, max(foot_y(image, half) for image in images)))

    count = max((len(images) for images, _ in figures), default=0) or 1
    frames = [_draw(climbers, figures, i) for i in range(count)]
    # 프레임마다 팔레트가 다르면 배경이 깜빡인다 — 전 프레임을 이어 붙여 한 팔레트를 뽑는다.
    width, height = frames[0].size
    strip = Image.new("RGB", (width, height * count))
    for i, frame in enumerate(frames):
        strip.paste(frame, (0, i * height))
    palette = strip.quantize(255, dither=Image.Dither.NONE)
    first, *rest = (
        f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames
    )
    out = io.BytesIO()
    first.save(out, "GIF", save_all=True, append_images=rest, duration=frame_ms, loop=0)
    return out.getvalue()


def _draw(climbers: Sequence[Climber], figures: list, frame: int) -> Image.Image:
    count = len(climbers)
    height, column, gap, zoom, half = _layout(count)
    floor = height - _FLOOR_FROM_BOTTOM
    left = (_W - count * column - (count - 1) * gap) / 2
    top_power = max((c.power or 0 for c in climbers), default=0)

    c = Canvas(_W, height)
    # 뒤 순위부터 그린다 — 낮은 단상의 날개·망토가 앞 순위의 숫자를 가리지 않게.
    for i in reversed(range(count)):
        climber, (images, foot) = climbers[i], figures[i]
        x = left + i * (column + gap)
        ratio = (climber.power or 0) / top_power if top_power else 0
        top = floor - round(_BASE_HEIGHT + _RATIO_HEIGHT * ratio)
        c.character(
            images[frame] if images else None,
            x + column / 2,
            top + 3,
            zoom=zoom,
            half=half,
            height=int((top - 5) / zoom),  # 높은 장식은 카드 안에서 자른다
            bottom=foot,
        )
        first = i == 0
        c.box(
            x,
            top,
            x + column,
            floor,
            PX["radius-sm"],
            ACCENT if first else LINE,
            corners=(True, True, False, False),
        )
        center = x + column / 2
        color = DARK if first else NAME
        c.text(center, top + 12, climber.power_text, SIZE_SMALL, color, bold=True)
        rank_color = ACCENT if first else MUTED
        c.text(center, floor + 13, f"{i + 1}위", SIZE_NOTE, rank_color, bold=True)
        name = c.fit(climber.name, SIZE_BODY, True, column + gap - 4)
        c.text(center, floor + 35, name, SIZE_BODY, NAME, bold=True)
        owner = c.fit(c.printable(climber.owner), SIZE_NOTE, False, column + gap - 4)
        c.text(center, floor + 62, owner, SIZE_NOTE, MUTED)
    c.box(34, floor, _W - 34, floor + 3, 1, LINE)
    return c.image
