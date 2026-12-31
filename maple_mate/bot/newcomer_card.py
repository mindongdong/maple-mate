"""새 친구 카드 — 처음 참여한 사람의 캐릭터가 걸어 들어와 한 번 폴짝 뛰고 멈춘다 (순수 렌더, #301)."""

from __future__ import annotations

from collections.abc import Sequence

from . import texts
from .canvas import (
    ACCENT,
    NAME,
    SIZE_BIG,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    Canvas,
    load_character,
    span,
)
from .card_parts import (
    MOMENT_CX,
    MOMENT_ROOM,
    MOMENT_X,
    both_names,
    corner_badge,
    moment_body,
    moment_stage,
    moment_zoom,
    play_once,
    same_size,
)

_START, _STEPS = 40, 8  # 걷기 시작하는 x, 걷는 장 수
_HOP = 22
_HOPS = (0, _HOP - 8, _HOP, _HOP - 8)
_MS = (200, *[120] * 7, 160, 80, 90, 80, 80)


def render_newcomer(
    name: str,
    character: str,
    level: int,
    *,
    image: bytes,
    walk: Sequence[bytes] = (),
    jump: bytes | None = None,
    badge: str | None = None,
    motion: bool,
) -> bytes:
    """name = 서버 별명, image = 멈춘 뒤의 그림. 약 1.5초이고, 걷거나 뛰는 그림이 없으면 마지막 장만 보낸다."""
    base = moment_stage(ACCENT[1], 0.08)
    if badge:
        corner_badge(base, badge)
    name, character = both_names(base, name, character)
    word = texts.NEWCOMER_CARD
    base.text(MOMENT_X, 108, word, SIZE_TITLE, ACCENT[1], bold=True)
    sizes = (SIZE_MOMENT, SIZE_BIG, SIZE_VALUE, SIZE_NAME)
    size = same_size(base, [name], MOMENT_ROOM, sizes)
    shown = base.fit(name, size, True, MOMENT_ROOM)
    base.text(MOMENT_X - 2, 178, shown, size, NAME, bold=True)
    detail = f"Lv.{level}"
    if character:
        detail = f" · {detail}"
        room = MOMENT_ROOM - base.width(detail, SIZE_TITLE, False)
        detail = base.fit(character, SIZE_TITLE, False, room) + detail
    base.text(MOMENT_X, 220, detail, SIZE_TITLE, TEXT)

    standing, jumping = load_character(image), load_character(jump)
    walking = [load_character(step) for step in walk]
    motion = motion and bool(walking) and None not in (standing, jumping, *walking)
    zoom = (
        moment_zoom((standing, jumping), walking) if motion else moment_zoom([standing])
    )

    def frame(body, up: int = 0, **place) -> Canvas:
        c = base.copy()
        moment_body(c, body, up, zoom=zoom, **place)
        return c

    frames = []
    if motion:
        reach = span(walking, 44)
        for i in range(_STEPS):
            x = _START + (MOMENT_CX - _START) * i / _STEPS
            frames.append(frame(walking[i % len(walking)], x=x, reach=reach))
        frames += [frame(jumping if up else standing, up) for up in _HOPS]
    frames.append(frame(standing))
    return play_once(frames, _MS[-len(frames) :], motion=motion)
