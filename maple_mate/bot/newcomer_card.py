"""새 친구 카드 — 처음 참여한 사람의 캐릭터가 걸어 들어와 한 번 폴짝 뛰고 멈춘다 (순수 렌더, #301)."""

from __future__ import annotations

from collections.abc import Sequence

from . import texts
from .canvas import (
    ACCENT,
    NAME,
    SIZE_MOMENT,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    foot_y,
    load_character,
)
from .card_parts import (
    MOMENT_CX,
    MOMENT_HEIGHT,
    MOMENT_ROOM,
    MOMENT_X,
    corner_badge,
    moment_body,
    play_once,
    same_size,
)

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_NAME_Y = 146  # 별명의 가운데
_LABEL_Y, _DETAIL_Y = _NAME_Y - 52, _NAME_Y + 58  # 그 위와 아래 글의 가운데
_FEET = 44  # 발의 자리를 재는 좌우 폭(원본 px)

_START, _STEPS = 30, 8  # 걷기 시작하는 x, 걷는 장 수
_HOP = 24
_HOPS = (0, _HOP - 8, _HOP, _HOP - 8)
_MS = (200, *[120] * 7, 160, 80, 90, 80, 0)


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
    """name = 서버 별명, image = 멈춘 뒤의 그림. 약 1.5초의 GIF 이고, 걷거나 뛰는 그림이 없으면 마지막 장의 PNG 다."""
    base = Canvas(WIDTH, MOMENT_HEIGHT)
    if badge:
        corner_badge(base, badge)
    character = base.printable(character)
    name = base.printable(name) or character
    base.text(
        MOMENT_X,
        _LABEL_Y,
        texts.NEWCOMER_CARD,
        SIZE_TITLE,
        ACCENT,
        bold=True,
        anchor="lm",
    )
    size = same_size(base, [name], MOMENT_ROOM, (SIZE_MOMENT, SIZE_VALUE))
    shown = base.fit(name, size, True, MOMENT_ROOM)
    base.text(MOMENT_X - 2, _NAME_Y, shown, size, NAME, bold=True, anchor="lm")
    detail = f"Lv.{level}"
    if character != name:
        detail = f" · {detail}"
        room = MOMENT_ROOM - base.width(detail, SIZE_TITLE, False)
        detail = base.fit(character, SIZE_TITLE, False, int(room)) + detail
    base.text(MOMENT_X, _DETAIL_Y, detail, SIZE_TITLE, TEXT, anchor="lm")

    def frame(body, up: int = 0, **place):
        c = Canvas(WIDTH, MOMENT_HEIGHT)
        c.image.paste(base.image)
        moment_body(c, body, up, **place, among=(standing, jumping, *walking))
        return c.image

    standing, jumping = load_character(image), load_character(jump)
    walking = [load_character(step) for step in walk]
    motion = motion and bool(walking) and None not in (standing, jumping, *walking)
    frames = []
    if motion:
        foot = max(foot_y(step, _FEET) for step in walking)
        for i in range(_STEPS):
            x = _START + (MOMENT_CX - _START) * i / _STEPS
            frames.append(frame(walking[i % len(walking)], x=x, foot=foot))
        frames += [frame(jumping if up else standing, up) for up in _HOPS]
    frames.append(frame(standing))
    return play_once(frames, _MS[-len(frames) :], motion=motion)
