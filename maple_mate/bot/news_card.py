"""순위 소식 카드 — 앞지르는 장면이 보이는 역전, 전과 지금의 차이를 적는 추격과 벌리기 (순수 렌더, ADR-0031).

뒤처진 사람이 왼쪽, 앞선 사람이 오른쪽이다. 바닥선 아래의 사람마다의 배치는 `/비교` 의 레벨 카드와 같다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from PIL import Image

from . import texts
from .canvas import (
    ACCENT,
    LINE,
    MUTED,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    fade_sides,
    foot_y,
    load_character,
)
from .card_parts import play_once, title_row
from .level_card import Racer, draw_racer, percents
from .tokens import PX

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_HEIGHT, _FLOOR = 446, 284
_BEHIND, _AHEAD, _CENTER = 170, 610, WIDTH / 2
_NAMES, _ROOM, _BAR = 14, 300, 240  # 바닥선에서 이름표까지, 이름표와 막대의 폭
_ZOOM = 3
_HALF, _TALL = 60, 78  # 캐릭터의 남길 좌우 폭과 키(원본 px)
_FEET = 44  # 발의 자리를 재는 좌우 폭(원본 px). 날개와 펫을 발로 보지 않는다

# 앞선 사람은 왼쪽 끝에서 점점 느리게 걸어와(장마다의 x) 한 번 폴짝 뛴다(가장 높을 때)
_STEPS = tuple(_AHEAD * (1.55 * t - 0.55 * t * t) for t in (i / 8 for i in range(8)))
_HOP = 26
_MS = (260, *[95] * 7, *[80] * 4)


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
    """앞선 사람이 왼쪽 끝에서 걸어와 상대를 지나 제자리에서 멈춘다. 약 1.2초의 GIF 다.

    두 사람의 image 는 멈춘 뒤의 자세, note 는 `67일 만에`, marks 는 `title_row` 에 넘기는 표시다.
    passing 이 없거나 motion 이 꺼졌으면 마지막 장의 PNG 다.
    """
    base = _base(behind, ahead, "레벨", **marks)
    lost, stand = _load(behind.image), _load(ahead.image)

    # 앞선 사람과 뒤처진 사람의 모든 장. 움직이지 않으면 멈춘 뒤의 그림뿐이다
    winner, loser = [stand], [lost]

    def frame(rival, image, x: float, *, up: int = 0, foot: int | None = None):
        c = Canvas(WIDTH, _HEIGHT)
        c.image.paste(base.image)
        _body(c, rival, _BEHIND, among=loser)
        _body(c, image, x, up=up, foot=foot, among=winner)
        if again:
            c.outlined(_CENTER, 80, texts.NEWS_CARD_AGAIN, SIZE_NAME, ACCENT)
        c.outlined(_CENTER, 118, texts.NEWS_CARD_OVERTAKE, SIZE_MOMENT, ACCENT)
        c.outlined(_CENTER, 192, note, SIZE_TITLE, TEXT)
        return c.image

    frames = []
    if motion and passing:
        before, jump = _load(passing.before), _load(passing.jump)
        walk = [_load(image) for image in passing.walk]
        if walk and None not in (lost, stand, before, jump, *walk):
            winner += [jump, *walk]
            loser += [before]
            foot = max(foot_y(image, _FEET) for image in walk)
            for i, x in enumerate(_STEPS):
                rival = before if x < _BEHIND else lost
                frames.append(frame(rival, walk[i % len(walk)], x, foot=foot))
            for up in (_HOP - 10, _HOP, _HOP - 10):
                frames.append(frame(lost, jump, _AHEAD, up=up))
    moves = bool(frames)
    frames.append(frame(lost, stand, _AHEAD))
    return play_once(frames, _MS[-len(frames) :], motion=moves)


def render_gap(
    behind: Racer, ahead: Racer, title: str, before: str, now: str, **marks
) -> bytes:
    """before 와 now 는 `0.8레벨 차` 나 `거의 동률`. 움직이지 않는 PNG 다."""
    c = _base(behind, ahead, title, **marks)
    _body(c, _load(behind.image), _BEHIND)
    _body(c, _load(ahead.image), _AHEAD)
    c.outlined(_CENTER, 82, before, SIZE_TITLE, MUTED)
    c.arrow_down(_CENTER, 120, MUTED)
    number, unit, rest = now.partition("레벨")
    if unit:
        c.outlined(_CENTER, 142, number, SIZE_MOMENT, ACCENT)
        c.outlined(_CENTER, 206, unit + rest, SIZE_TITLE, TEXT)
    else:
        c.outlined(_CENTER, 150, now, SIZE_VALUE, ACCENT)
    return c.png()


def _base(behind: Racer, ahead: Racer, title: str, **marks) -> Canvas:
    """캐릭터와 가운데 글을 뺀 나머지."""
    c = Canvas(WIDTH, _HEIGHT)
    pad = PX["space-4"]
    c.box(pad, _FLOOR - 1, WIDTH - pad, _FLOOR + 2, 1, LINE)
    people = (behind, ahead)
    percent = percents([(racer.level, racer.ratio) for racer in people])
    for racer, cx, text in zip(people, (_BEHIND, _AHEAD), percent, strict=True):
        draw_racer(c, racer, text, cx, _FLOOR + _NAMES, room=_ROOM, bar=_BAR)
    title_row(c, title, **marks)
    return c


def _load(png: bytes | None) -> Image.Image | None:
    image = load_character(png)
    return image and fade_sides(image, _HALF)


def _body(
    c: Canvas,
    image: Image.Image | None,
    x: float,
    *,
    up: int = 0,
    foot: int | None = None,
    among: Sequence[Image.Image | None] = (),
) -> None:
    """바닥에서 up 만큼 뜬 전신. foot 은 걷는 장마다 흔들리지 않게 고정한 발의 자리(원본 y)."""
    if image is not None and foot is None:
        foot = foot_y(image, _FEET) or None
    place = {"zoom": _ZOOM, "half": _HALF, "height": _TALL, "bottom": foot}
    c.character(image, x, _FLOOR - up, **place, among=among)
