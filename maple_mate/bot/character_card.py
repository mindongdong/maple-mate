"""`/캐릭터목록`·등록 완료 그림 — 나란히 선 캐릭터 (순수 렌더, ADR-0033)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    CHALLENGERS,
    DARK,
    MUTED,
    NAME,
    TILE,
    Canvas,
    load_character,
)

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_W = 780
_PAD, _GAP = 26, 10
_HEADER = 62
_PER_ROW = 5


@dataclass(frozen=True)
class CharacterTile:
    name: str
    level: int | None
    challengers: bool = False
    representative: bool = False
    image: bytes | None = None  # 캐릭터 PNG(300×300)


def _level(level: int | None) -> str:
    return f"Lv.{level}" if level is not None else "Lv.—"


def render_character_list(tiles: Sequence[CharacterTile], limit: int) -> bytes:
    """등록 캐릭터 1~10명 → PNG. 한 줄에 5명, 3명 이하면 크게."""
    large = len(tiles) <= 3
    columns = 3 if large else _PER_ROW
    zoom = 3 if large else 2
    body_h = 258 if large else 172  # 캐릭터가 서는 자리
    tile_h = body_h + 72
    tile_w = (_W - _PAD * 2 - _GAP * (columns - 1)) / columns
    rows = -(-len(tiles) // columns)
    c = Canvas(_W, _HEADER + rows * (tile_h + _GAP) - _GAP + _PAD)

    c.text(_PAD, 22, "내 캐릭터", 24, NAME, bold=True, anchor="la")
    x = _PAD + c.width("내 캐릭터", 24, True) + 10
    c.text(x, 28, f"{len(tiles)} / {limit}", 18, MUTED, anchor="la")

    for i, tile in enumerate(tiles):
        x = _PAD + (i % columns) * (tile_w + _GAP)
        y = _HEADER + (i // columns) * (tile_h + _GAP)
        center = x + tile_w / 2
        outline = ACCENT if tile.representative else None
        c.box(x, y, x + tile_w, y + tile_h, 12, TILE, outline=outline)
        c.character(
            load_character(tile.image),
            center,
            y + body_h,
            zoom=zoom,
            half=int(tile_w / 2 / zoom) - 2,  # 옆 칸으로 넘치지 않게
            height=int((body_h - 6) / zoom),
        )
        if tile.representative:
            c.box(x + 8, y + 8, x + 52, y + 31, 11, ACCENT)
            c.text(x + 30, y + 19.5, "대표", 14, DARK, bold=True, anchor="mm")
        name = c.fit(tile.name, 18, True, int(tile_w) - 8)
        c.text(center, y + body_h + 12, name, 18, NAME, bold=True)
        level = _level(tile.level)
        if tile.challengers:
            left = center - c.width(f"{level} 챌린저스", 16, False) / 2
            c.text(left, y + body_h + 38, level, 16, MUTED, anchor="la")
            left += c.width(f"{level} ", 16, False)
            c.text(left, y + body_h + 38, "챌린저스", 16, CHALLENGERS, anchor="la")
        else:
            c.text(center, y + body_h + 38, level, 16, MUTED)
    return c.png()


def render_registered(
    name: str, level: int | None, world: str | None, image: bytes | None
) -> bytes:
    """방금 등록한 캐릭터 한 명 → PNG."""
    c = Canvas(_W, 320)
    c.character(load_character(image), 150, 290, zoom=3.5, half=36, height=78)
    c.text(290, 104, "등록 완료!", 20, ACCENT, bold=True, anchor="la")
    c.text(290, 134, name, 32, NAME, bold=True, anchor="la")
    detail = " · ".join(filter(None, [_level(level), world]))
    c.text(290, 182, detail, 20, MUTED, anchor="la")
    return c.png()
