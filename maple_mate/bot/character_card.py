"""캐릭터 목록 그림 — 바닥선 위에 나란히 선 캐릭터 (순수 렌더, ADR-0033)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .canvas import (
    ACCENT,
    GRADE_COLORS,
    IMG_BG,
    MUTED,
    NAME,
    PAD,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import one_line, title_row

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_TOP = 66
_PER_ROW = 5


@dataclass(frozen=True)
class CharacterTile:
    name: str
    level: int | None
    challengers: bool = False
    representative: bool = False
    image: bytes | None = None  # 캐릭터 PNG(300×300)


def _level(level: int | None) -> str:
    return str(level) if level is not None else "—"


def render_character_list(tiles: Sequence[CharacterTile], limit: int) -> bytes:
    """등록 캐릭터. 한 줄에 5명, 3명 이하면 크게. limit 을 넘으면(자동 저장, 옛 등록) 개수만 적는다."""
    large = len(tiles) <= 3
    tall, zoom = (214, 2.7) if large else (150, 2)  # 캐릭터가 서는 높이, 배율
    below = 104 if any(tile.challengers for tile in tiles) else 80
    lines = [tiles[i : i + _PER_ROW] for i in range(0, len(tiles), _PER_ROW)]
    height = _TOP + len(lines) * (tall + below) + 6
    c = Canvas(WIDTH, height, ((300, 130, 380, 0.14),))
    count = f"{len(tiles)} / {limit}" if len(tiles) <= limit else f"{len(tiles)}개"
    title_row(c, "내 캐릭터", note=count)
    slot = (WIDTH - PAD * 2) / (max(map(len, lines)))
    for i, line in enumerate(lines):
        floor = _TOP + i * (tall + below) + tall
        c.hair(PAD, WIDTH - PAD, floor, 1)
        for j, tile in enumerate(line):
            x = PAD + slot * (j + 0.5)
            if tile.representative:
                _spotlight(c, x, floor)
            half = min(44, int(slot / 2 / zoom) - 2)  # 옆 사람에게 넘치지 않게
            body = load_character(tile.image)
            c.character(body, x, floor + 1, zoom=zoom, room=tall - 6, half=half)
            _label(c, tile, x, floor, slot)
    return c.still()


def _spotlight(c: Canvas, x: float, floor: float) -> None:
    """대표의 발밑에 들어오는 빛."""
    c.glow(x, floor - 60, 100, ACCENT[1], 0.26)
    colors = (IMG_BG, ACCENT[1], IMG_BG)
    c.box(x - 60, floor - 1.5, x + 60, floor + 1.5, 1.5, colors, angle=0)


def _label(c: Canvas, tile: CharacterTile, x: float, floor: float, slot: float) -> None:
    """이름, 레벨과 `대표`, `챌린저스`."""
    name = c.fit(tile.name, SIZE_TITLE, True, slot - 10)
    c.text(x, floor + 36, name, SIZE_TITLE, NAME, bold=True, anchor="ms")
    parts = [
        ("Lv.", SIZE_NOTE, MUTED, False),
        (_level(tile.level), SIZE_NOTE, TEXT, True),
    ]
    if tile.representative:
        parts.append(("  대표", SIZE_NOTE, ACCENT[1], True))
    one_line(c, x, floor + 62, parts)
    if tile.challengers:
        color = GRADE_COLORS["유니크"]
        c.text(x, floor + 86, "챌린저스", SIZE_NOTE, color, anchor="ms")
