"""강화 운을 처음 받는 동안의 그림 — 내 캐릭터가 불 꺼진 시상대 쪽으로 걷는다 (순수 렌더, #416)."""

from __future__ import annotations

from collections.abc import Sequence

from .canvas import (
    LINE,
    PAD,
    SIZE_NAME,
    TILE,
    TRACK,
    WIDTH,
    Canvas,
    load_character,
    span,
)
from .card_parts import moving, name_tag, title_row

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_HEIGHT, _FLOOR = 338, 262
_X = 250  # 캐릭터의 가운데
_HALF, _ZOOM = 46, 2.6  # 캐릭터를 남길 좌우 폭(원본 px)과 배율
_STANDS = ((508, 206, 2), (704, 222, 3), (606, 176, 1))  # (가운데 x, 단상의 위, 순위)


def render_waiting(
    name: str,
    owner: str,
    frames: Sequence[bytes],
    *,
    title: str,
    note: str,
    frame_ms: int,
    motion: bool = True,
) -> bytes:
    """frames = 걷는 장들이나 서 있는 한 장. 비었으면 실루엣이다. motion 을 끄면 걷기의 둘째 장만 보낸다."""
    if not motion:
        frames = frames[1:2] or frames
    images = [load_character(frame) for frame in frames]
    if not images or None in images:
        images = [None]
    reach = span(images, _HALF) if images[0] else None
    base = Canvas(WIDTH, _HEIGHT, ((_X, 150, 300, 0.26),))
    for x, top, rank in _STANDS:
        base.stage(x, 92, top, _FLOOR, (LINE, TILE, TRACK), 0.5)
        base.text(x, top + 34, str(rank), SIZE_NAME, LINE, bold=True, anchor="ms")
    base.hair(PAD, WIDTH - PAD, _FLOOR, 0.9)
    name_tag(base, _X, _FLOOR + 36, 260, owner=owner, name=name)
    drawn = []
    for image in images:
        c = base.copy()
        c.character(
            image, _X, _FLOOR + 1, zoom=_ZOOM, room=196, half=_HALF, reach=reach
        )
        title_row(c, title, note=note)  # 높은 장식이 글을 가리지 않게 맨 나중에
        drawn.append(c)
    if len(drawn) == 1:
        return drawn[0].still()
    return moving([c.image for c in drawn], [frame_ms] * len(drawn))
