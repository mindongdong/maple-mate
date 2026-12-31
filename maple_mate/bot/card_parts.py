"""카드가 함께 쓰는 부품 — 이름표, 제목 줄, 경험치 막대, 한 번 움직이고 멈추는 그림 (#295), 한 사람의 순간 (#300).

순수 렌더라 `asyncio.to_thread` 로 부른다. 모양의 기준은 DESIGN.md 의 카드 부품이다.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence

from PIL import Image

from .canvas import (
    ACCENT,
    BADGE_BG,
    CHALLENGERS,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    TEXT,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .texts import CARD_STALE
from .tokens import COLOR, PX, RGB

_PAD = PX["space-4"]
_TITLE_Y = 32  # 제목 줄의 글자 가운데
_TITLE_GAP = 10
_BAR = 10  # 경험치 막대의 높이

# ── 글 ──────────────────────────────────────────────────────────────────────


def one_line(c: Canvas, cx: float, base_y: float, parts: Sequence[tuple]) -> None:
    """크기와 색이 다른 글을 한 줄로 가운데 맞춘다. parts = (글, 크기, 색, 굵게), base_y = 밑선."""
    x = cx - sum(c.width(text, size, bold) for text, size, _, bold in parts) / 2
    for text, size, fill, bold in parts:
        c.text(x, base_y, text, size, fill, bold=bold, anchor="ls")
        x += c.width(text, size, bold)


def same_size(
    c: Canvas,
    values: Sequence[str],
    room: float,
    sizes: Sequence[int],
    *,
    bold: bool = True,
) -> int:
    """이 글들이 모두 room 안에 드는 가장 큰 크기. sizes 는 큰 것부터고, 다 넘치면 마지막 것."""
    for size in sizes:
        if all(c.width(value, size, bold) <= room for value in values):
            return size
    return sizes[-1]


def name_tag(
    c: Canvas,
    cx: float,
    y: float,
    room: int,
    *,
    owner: str,
    name: str,
    rank: str = "",
    accent: bool = False,
    mine: bool = False,
    size: int = SIZE_NAME,
) -> None:
    """이름표 — 서버 별명 크게, 그 아래 `1위 · 캐릭터 이름`. y 부터 58 안에 그린다.

    rank 는 `공동 1위` 처럼 다 쓴 글, accent 는 1위, size 는 별명의 크기다. 두 이름이 같으면 한 번만 쓰고,
    그릴 수 있는 별명이 없으면 캐릭터 이름을 크게 쓴다.
    """
    name = c.printable(name)
    owner = c.printable(owner) or name
    me = [(" (나)", SIZE_BODY, MUTED, False)] if mine else []
    left = int(room - sum(c.width(text, size, bold) for text, size, _, bold in me))
    shown = c.fit(owner, size, True, left)
    color = ACCENT if accent else NAME
    one_line(c, cx, y + size - 4, [(shown, size, color, True), *me])

    below = [(rank, SIZE_SMALL, ACCENT if accent else TEXT, True)] if rank else []
    if name and name != owner:
        dot = " · " if rank else ""
        used = c.width(rank, SIZE_SMALL, True) + c.width(dot, SIZE_SMALL, False)
        shown = dot + c.fit(name, SIZE_SMALL, False, int(room - used))
        below.append((shown, SIZE_SMALL, MUTED, False))
    one_line(c, cx, y + size + 22, below)


# ── 제목 줄 ─────────────────────────────────────────────────────────────────


def corner_badge(c: Canvas, text: str) -> float:
    """오른쪽 위 끝의 표시 알약. 왼쪽 끝의 x 를 돌려준다.

    제목 줄이 없는 카드(한 사람의 소식)의 `챌린저스` 자리다.
    """
    left = WIDTH - _PAD - c.pill_width(text, SIZE_BODY)
    _badge(c, left, text)
    return left


def title_row(
    c: Canvas,
    title: str,
    *,
    challengers: bool = False,
    note: str = "",
    count: int = 0,
    stale: bool = False,
) -> None:
    """카드 맨 위의 제목 줄 — 화면 이름, `챌린저스`, 덧붙이는 말, 인원수, 오른쪽 끝에 마지막 값 표시.

    y 60 까지 비워 둔다. 자리가 모자라면 덧붙이는 말을 줄이고, 한 글자도 못 쓰면 뺀다.
    """
    end = corner_badge(c, CARD_STALE) - _TITLE_GAP if stale else WIDTH - _PAD
    c.text(_PAD, _TITLE_Y, title, SIZE_TITLE, NAME, bold=True, anchor="lm")
    x = _PAD + c.width(title, SIZE_TITLE, True) + _TITLE_GAP
    if challengers:
        x = _badge(c, x, "챌린저스") + _TITLE_GAP
    people = f"{count}명" if count else ""
    room = end - x
    if people:
        room -= _TITLE_GAP + c.width(people, SIZE_BODY, False)
    note = c.fit(note, SIZE_BODY, False, int(room))
    for text in (note if note != "…" else "", people):
        if text:
            c.text(x, _TITLE_Y, text, SIZE_BODY, MUTED, anchor="lm")
            x += c.width(text, SIZE_BODY, False) + _TITLE_GAP


def _badge(c: Canvas, x: float, text: str) -> float:
    """제목 줄 높이의 표시 알약. 오른쪽 끝의 x 를 돌려준다."""
    width = c.pill_width(text, SIZE_BODY)
    y = _TITLE_Y - SIZE_BODY / 2 - PX["space-2"]
    c.pill(x + width / 2, y, text, SIZE_BODY, CHALLENGERS, BADGE_BG)
    return x + width


# ── 경험치 막대 ─────────────────────────────────────────────────────────────


def exp_bar(
    c: Canvas,
    x1: float,
    x2: float,
    y: float,
    ratio: float,
    fill: RGB = TEXT,
    *,
    height: int = _BAR,
) -> None:
    """경험치 막대 — 왼쪽 끝이 0%, 오른쪽 끝이 100%. y 는 막대의 위, ratio 는 0~1 로 자른다."""
    c.box(x1, y, x2, y + height, height / 2, LINE)
    if ratio > 0:
        end = x1 + max(height, (x2 - x1) * min(ratio, 1))
        c.box(x1, y, end, y + height, height / 2, fill)


def exp_text(ratio: float, digits: int = 0) -> str:
    """막대 옆에 적는 %. 버림이라 다음 레벨이 되기 전에는 `100%` 가 나오지 않는다."""
    unit = 10**digits
    value = min(int(ratio * 100 * unit + 1e-6), 100 * unit - 1)
    return f"{value / unit:.{digits}f}%"


# ── 한 번 움직이고 멈추는 그림 ──────────────────────────────────────────────

_HOLD_MS = (
    655_350  # GIF 가 적을 수 있는 가장 긴 시간. 반복하는 앱에서도 10분 넘게 멈춰 있다
)
_NEAR = 8  # 토큰과 이만큼 가까운 색은 토큰으로 본다


def same_palette(frames: Sequence[Image.Image]) -> list[Image.Image]:
    """RGB 장들 → 팔레트 하나를 함께 쓰는 장들. 토큰 색은 값 그대로 남는다."""
    tokens = list(dict.fromkeys(COLOR.values()))
    width, height = (v // 3 for v in frames[0].size)
    strip = Image.new("RGB", (width, height * len(frames)))
    for i, frame in enumerate(frames):
        small = frame.resize((width, height), Image.Resampling.NEAREST)
        strip.paste(small, (0, i * height))
    picked = strip.quantize(256 - len(tokens), dither=Image.Dither.NONE).getpalette()
    # Pillow 는 가까운 색을 어림해서 고른다. 토큰 옆의 색을 빼 두면 토큰을 고른다.
    others = (tuple(picked[i : i + 3]) for i in range(0, len(picked), 3))
    colors = tokens + [
        color
        for color in dict.fromkeys(others)
        if all(
            max(abs(a - b) for a, b in zip(color, t, strict=True)) > _NEAR
            for t in tokens
        )
    ]
    palette = Image.new("P", (1, 1))
    palette.putpalette([value for color in colors for value in color])
    return [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]


def play_once(
    frames: Sequence[Image.Image], ms: Sequence[int], *, motion: bool
) -> bytes:
    """한 번 움직이고 마지막 장에서 멈추는 GIF. ms 는 장마다의 시간이고 마지막 것은 쓰지 않는다.

    첫 장부터 모든 글이 있어야 한다. motion 은 `Config.card_motion` 이고, 끄면 마지막 장의 PNG 다.
    """
    if not motion:
        out = io.BytesIO()
        same_palette(frames[-1:])[0].save(out, "PNG", optimize=True)
        return out.getvalue()
    return save_once(same_palette(frames), ms)


def save_once(frames: Sequence[Image.Image], ms: Sequence[int]) -> bytes:
    """`same_palette` 를 거친 장들 → 한 번 움직이고 멈추는 GIF. ms 는 `play_once` 와 같다."""
    # 이어진 같은 장을 Pillow 에 맡기면 마지막 장의 시간에 더하다 한도를 넘어 오류가 난다.
    kept: list[Image.Image] = []
    times: list[int] = []
    for frame, time in zip(frames, ms, strict=True):
        if kept and frame.tobytes() == kept[-1].tobytes():
            times[-1] += time
        else:
            kept.append(frame)
            times.append(time)
    times[-1] = _HOLD_MS
    out = io.BytesIO()
    # loop 를 넘기지 않아야 반복 정보가 들어가지 않는다.
    kept[0].save(out, "GIF", save_all=True, append_images=kept[1:], duration=times)
    return out.getvalue()


# ── 한 사람의 순간 ──────────────────────────────────────────────────────────
# 한 사람의 소식이 함께 쓰는 배치. 왼쪽에 캐릭터, 오른쪽에 별명과 큰 글이 온다.

MOMENT_X = 300  # 오른쪽 글의 왼쪽 끝
MOMENT_ROOM = WIDTH - MOMENT_X - _PAD
MOMENT_HEIGHT, MOMENT_CX = 316, 150  # 카드 높이, 전신의 가운데 x
_MOMENT_FLOOR = 296
_MOMENT_NAME = 68  # 별명의 밑선
_HALF = 42  # 그림이 글까지 오지 않는 폭(원본 px)
_HOPS = (0, 0, 0, 0, 10, 17, 20, 17, 10, 0)  # 장마다 캐릭터가 뜬 높이
_HOP_MS = (300, 110, 70, 70, 80, 80, 90, 80, 80, 80)


def moment_card(
    owner: str, name: str, badge: str | None = None, *, y: float = _MOMENT_NAME
) -> Canvas:
    """별명과 같은 줄의 캐릭터 이름까지 그린 도화지. badge 는 오른쪽 위의 표시, y 는 별명의 밑선.

    두 이름이 같으면 한 번만 쓴다. 별명이 길어 캐릭터 이름이 들어갈 자리가 없으면 별명만 쓴다.
    """
    c = Canvas(WIDTH, MOMENT_HEIGHT)
    room = MOMENT_ROOM
    if badge:
        room = corner_badge(c, badge) - _TITLE_GAP - MOMENT_X
    name = c.printable(name)
    owner = c.printable(owner) or name
    shown = c.fit(owner, SIZE_NAME, True, int(room))
    at = (MOMENT_X, y)
    c.text(*at, shown, SIZE_NAME, NAME, bold=True, anchor="ls")
    used = c.width(shown, SIZE_NAME, True) + _TITLE_GAP
    if name != owner and room - used >= min(100, c.width(name, SIZE_BODY, False)):
        name = c.fit(name, SIZE_BODY, False, int(room - used))
        at = (MOMENT_X + used, y)
        c.text(*at, name, SIZE_BODY, MUTED, anchor="ls")
    return c


def moment_body(
    c: Canvas,
    image: Image.Image | None,
    up: int = 0,
    *,
    x: float = MOMENT_CX,
    foot: int | None = None,
    among: Sequence[Image.Image | None] = (),
) -> None:
    """왼쪽의 전신. up 만큼 바닥에서 뜬다. 걸어 들어올 때는 장마다의 x 와 발의 자리(원본 y)를 넘긴다.

    움직이는 카드는 among 에 그 사람의 모든 장을 넘긴다(`Canvas.character`).
    """
    if image is not None:
        image = fade_sides(image, _HALF)
    floor = _MOMENT_FLOOR - up
    place = {"zoom": 3.5, "half": _HALF, "height": 78, "bottom": foot}
    c.character(image, x, floor, **place, among=among)


def hop_once(
    base: Canvas,
    still: bytes | None,
    jump: bytes | None,
    paint: Callable[[Canvas, int], None] | None = None,
    *,
    motion: bool,
) -> bytes:
    """base 위에서 캐릭터가 한 번 폴짝 뛰고 멈춘다. paint(도화지, 장)는 0~9장에서 함께 변하는 것을 그린다.

    서 있는 그림과 뛰는 그림이 다 있어야 움직인다. 하나라도 없으면 마지막 장의 PNG 다.
    """
    standing, jumping = load_character(still), load_character(jump)
    motion = motion and standing is not None and jumping is not None
    standing = standing or jumping
    frames = []
    for i in range(len(_HOPS)) if motion else [len(_HOPS) - 1]:
        c = Canvas(WIDTH, MOMENT_HEIGHT)
        c.image.paste(base.image)
        body = jumping if _HOPS[i] else standing
        moment_body(c, body, _HOPS[i], among=(standing, jumping))
        if paint:
            paint(c, i)
        frames.append(c.image)
    return play_once(frames, _HOP_MS[-len(frames) :], motion=motion)
