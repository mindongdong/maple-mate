"""순위 소식 카드 — 앞지르는 장면이 보이는 역전, 전과 지금의 차이를 적는 추격과 벌리기 (순수 렌더, ADR-0031).

뒤처진 사람이 왼쪽, 앞선 사람이 오른쪽이다. 바닥선 아래의 배치는 `/비교` 의 두 사람 레벨 카드와 같다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from . import texts
from .canvas import (
    ACCENT,
    IMG_BG,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
    span,
)
from .card_parts import play_once, steady_zoom, title_row
from .level_card import PAIR_FLOOR, PAIR_X, Racer, pair_gap, pair_stage

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
(_BEHIND, _AHEAD), _CENTER = PAIR_X, WIDTH / 2
_ZOOM, _TALL = 3, PAIR_FLOOR - 60
_HALF = 60  # 캐릭터의 남길 좌우 폭(원본 px)

# 앞선 사람은 왼쪽 끝에서 점점 느리게 걸어와(장마다의 x) 한 번 폴짝 뛴다(가장 높을 때)
_STEPS = tuple(_AHEAD * (1.55 * t - 0.55 * t * t) for t in (i / 8 for i in range(8)))
_HOP = 24
_MS = (260, *[95] * 7, *[80] * 3, 80)


@dataclass(frozen=True)
class Passing:
    """앞지르는 동안에만 쓰는 그림. 하나라도 없으면 움직이지 않는다."""

    before: bytes | None  # 아직 앞서 있던 때의 뒤처진 사람
    walk: Sequence[bytes]
    jump: bytes | None


def render_overtake(
    behind: Racer,
    ahead: Racer,
    passing: Passing | None,
    *,
    again: bool = False,
    note: str = "",
    motion: bool,
    **marks,
) -> bytes:
    """앞선 사람이 왼쪽 끝에서 걸어와 상대를 지나 제자리에서 멈춘다. 약 1.2초다.

    두 사람의 image 는 멈춘 뒤의 자세, note 는 `67일 만에`, marks 는 `title_row` 에 넘기는 표시다.
    passing 이 없거나 motion 이 꺼졌으면 마지막 장만 보낸다.
    """
    base = pair_stage((behind, ahead))
    title_row(base, "레벨", **marks)
    lost, stand = load_character(behind.image), load_character(ahead.image)
    sizes = _ZOOM, _ZOOM  # 뒤처진 사람과 앞선 사람의 배율

    def frame(rival, image, x: float, *, up: int = 0, reach=None) -> Canvas:
        c = base.copy()
        _body(c, rival, _BEHIND, zoom=sizes[0])
        _body(c, image, x, up=up, zoom=sizes[1], reach=reach)
        # 뒤로 지나가는 캐릭터에 글이 묻히지 않게 어둠을 한 겹 깐다
        c.glow(_CENTER, 160, 130, IMG_BG, 0.75, 84)
        if again:
            word = texts.NEWS_CARD_AGAIN
            c.text(_CENTER, 112, word, SIZE_NAME, ACCENT[1], bold=True, anchor="ms")
        word = texts.NEWS_CARD_OVERTAKE
        c.text(_CENTER, 176, word, SIZE_MOMENT, ACCENT[:2], bold=True, anchor="ms")
        c.text(_CENTER, 212, note, SIZE_BODY, TEXT, anchor="ms")
        return c

    frames = []
    if motion and passing:
        before, jump = load_character(passing.before), load_character(passing.jump)
        walk = [load_character(image) for image in passing.walk]
        if walk and None not in (lost, stand, before, jump, *walk):
            reach = span(walk, _HALF)
            sizes = (
                steady_zoom((lost, before), _HALF, _ZOOM, _TALL),
                steady_zoom((stand, jump), _HALF, _ZOOM, _TALL, walk),
            )
            for i, x in enumerate(_STEPS):
                rival = before if x < _BEHIND else lost
                frames.append(frame(rival, walk[i % len(walk)], x, reach=reach))
            for up in (_HOP - 10, _HOP, _HOP - 10):
                frames.append(frame(lost, jump, _AHEAD, up=up))
    moves = bool(frames)
    frames.append(frame(lost, stand, _AHEAD))
    return play_once(frames, _MS[-len(frames) :], motion=moves)


def render_gap(
    behind: Racer, ahead: Racer, title: str, before: str, now: str, **marks
) -> bytes:
    """before 와 now 는 `0.8레벨` 이나 `거의 동률`. 움직이지 않는다. title 은 `추격`."""
    c = pair_stage((behind, ahead))
    _body(c, load_character(behind.image), _BEHIND)
    _body(c, load_character(ahead.image), _AHEAD)
    pair_gap(c, now, before)
    title_row(c, "레벨", note=title, **marks)
    return c.still()


def _body(
    c: Canvas,
    image: Image.Image | None,
    x: float,
    *,
    up: int = 0,
    zoom: float = _ZOOM,
    reach=None,
) -> None:
    c.character(
        image,
        x,
        PAIR_FLOOR + 1,
        zoom=zoom,
        room=_TALL,
        half=_HALF,
        reach=reach,
        up=up,
    )
