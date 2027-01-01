"""카드가 함께 쓰는 부품 — 이름표, 제목 줄, 경험치 막대, 움직이는 그림 (#295), 한 사람의 순간 (#300).

순수 렌더라 `asyncio.to_thread` 로 부른다. 모양의 기준은 DESIGN.md 의 카드 부품이다.
"""

from __future__ import annotations

import io
from collections.abc import Callable, Sequence

from PIL import Image

from .canvas import (
    GOLD,
    GRADE_COLORS,
    METAL,
    MUTED,
    NAME,
    NEUTRAL,
    PAD,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    TEXT,
    TILE,
    TRACK,
    WIDTH,
    Canvas,
    Tint,
    load_character,
    span,
)
from .texts import CARD_STALE
from .tokens import RGB

TITLE_Y = 46  # 제목 줄의 밑선
_TITLE_GAP = 10
_CHALLENGERS = "챌린저스"

# ── 글 ──────────────────────────────────────────────────────────────────────


def one_line(
    c: Canvas, x: float, base_y: float, parts: Sequence[tuple], anchor: str = "m"
) -> float:
    """크기와 색이 다른 글을 한 줄로. parts = (글, 크기, 색, 굵게), base_y = 밑선. 폭을 돌려준다."""
    wide = sum(c.width(text, size, bold) for text, size, _, bold in parts)
    x -= {"l": 0, "m": wide / 2, "r": wide}[anchor]
    for text, size, fill, bold in parts:
        c.text(x, base_y, text, size, fill, bold=bold)
        x += c.width(text, size, bold)
    return wide


def same_size(
    c: Canvas,
    values: Sequence[str],
    room: float,
    sizes: Sequence[int],
    *,
    number: bool = False,
) -> int:
    """이 글들이 모두 room 안에 드는 가장 큰 크기. sizes 는 큰 것부터고, 다 넘치면 마지막 것.

    number = `Canvas.number` 로 그릴 글.
    """
    for size in sizes:
        wide = (
            c.number_width(value, size) if number else c.width(value, size, True)
            for value in values
        )
        if all(width <= room for width in wide):
            return size
    return sizes[-1]


def both_names(c: Canvas, owner: str, name: str) -> tuple[str, str]:
    """(크게 쓸 서버 별명, 작게 쓸 캐릭터 이름). 두 이름이 같으면 뒤는 비어 있고, 그릴 수 있는 별명이 없으면
    캐릭터 이름을 크게 쓴다."""
    name = c.printable(name)
    owner = c.printable(owner) or name
    return owner, name if name != owner else ""


NAME_ROW = 24  # 캐릭터 이름 한 줄이 더 차지하는 높이


def name_row(c: Canvas, people: Sequence) -> int:
    """캐릭터 이름을 적을 사람이 있으면 그 줄의 높이, 없으면 0. people 은 owner 와 name 을 가진 것."""
    named = (both_names(c, person.owner, person.name)[1] for person in people)
    return NAME_ROW if any(named) else 0


def name_tag(
    c: Canvas,
    cx: float,
    y: float,
    room: float,
    *,
    owner: str,
    name: str,
    rank: int = 0,
    size: int = SIZE_NAME,
) -> None:
    """이름표 — 서버 별명 크게, 그 아래 캐릭터 이름. y 는 별명의 밑선.

    rank 를 주면 별명 앞에 순위를 놓는다. 1·2·3위는 메달, 그 뒤는 숫자다.
    """
    owner, name = both_names(c, owner, name)
    mark = 34 if rank in METAL else c.width(str(rank), SIZE_TITLE, True) + 10
    mark = mark if rank else 0
    shown = c.fit(owner, size, True, room - mark)
    left = cx - (c.width(shown, size, True) + mark) / 2
    if rank:
        rank_mark(c, left + (13 if rank in METAL else (mark - 10) / 2), y - 9, 13, rank)
    c.text(left + mark, y, shown, size, NAME, bold=True)
    if name:
        shown = c.fit(name, SIZE_NOTE, False, room)
        c.text(cx, y + NAME_ROW + 2, shown, SIZE_NOTE, MUTED, anchor="ms")


def rank_mark(
    c: Canvas, x: float, y: float, radius: float, rank: int, size: int = SIZE_TITLE
) -> None:
    """순위 — 1·2·3위는 메달, 그 뒤는 숫자. (x, y) 는 가운데."""
    if rank in METAL:
        c.medal(x, y, radius, rank)
        return
    size = size if rank < 100 else SIZE_NOTE
    c.text(x, y + size * 0.36, str(rank), size, MUTED, bold=True, anchor="ms")


# ── 제목 줄 ─────────────────────────────────────────────────────────────────


def tag(c: Canvas, x: float, text: str, color: RGB, *, right: bool = False) -> float:
    """제목 줄 높이의 표시 알약. right 면 x 가 오른쪽 끝이다. 반대쪽 끝의 x 를 돌려준다."""
    wide = c.width(text, SIZE_NOTE, False) + 38
    left, middle = x - wide if right else x, TITLE_Y - 7
    c.box(left, middle - 15, left + wide, middle + 15, 15, (TILE, TRACK))
    c.dot(left + 16.5, middle, 3.5, color)
    c.text(left + 27, middle + 6.5, text, SIZE_NOTE, TEXT)
    return left if right else left + wide


def corner_badge(c: Canvas, text: str) -> float:
    """오른쪽 위 끝의 표시 알약. 왼쪽 끝의 x 를 돌려준다.

    제목 줄이 없는 카드(한 사람의 소식)의 `챌린저스` 자리다.
    """
    color = GRADE_COLORS["유니크"] if text == _CHALLENGERS else NEUTRAL[1]
    return tag(c, WIDTH - PAD, text, color, right=True)


def title_row(
    c: Canvas,
    title: str,
    *,
    challengers: bool = False,
    note: str = "",
    count: int = 0,
    stale: bool = False,
    badge: str | None = None,
) -> None:
    """카드 맨 위의 제목 줄 — 화면 이름, `챌린저스`, 덧붙이는 말, 인원수, 오른쪽 끝에 badge.

    stale 은 마지막 값이라는 표시를 badge 자리에 놓는다.
    y 62 까지 비워 둔다. 자리가 모자라면 덧붙이는 말을 줄이고, 한 글자도 못 쓰면 뺀다.
    """
    badge = CARD_STALE if stale else badge
    end = corner_badge(c, badge) - _TITLE_GAP if badge else WIDTH - PAD
    c.text(PAD, TITLE_Y, title, SIZE_TITLE, NAME, bold=True)
    x = PAD + c.width(title, SIZE_TITLE, True) + _TITLE_GAP
    if challengers:
        x = tag(c, x, _CHALLENGERS, GRADE_COLORS["유니크"]) + _TITLE_GAP
    people = f"{count}명" if count else ""
    room = end - x
    if people:
        room -= _TITLE_GAP + c.width(people, SIZE_NOTE, False)
    note = c.fit(note, SIZE_NOTE, False, int(room))
    for text in (note if note != "…" else "", people):
        if text:
            c.text(x, TITLE_Y, text, SIZE_NOTE, MUTED)
            x += c.width(text, SIZE_NOTE, False) + _TITLE_GAP


# ── 경험치 막대 ─────────────────────────────────────────────────────────────


def exp_bar(
    c: Canvas,
    x1: float,
    x2: float,
    y: float,
    ratio: float,
    fill: Tint = NEUTRAL,
    *,
    height: int = 5,
) -> None:
    """가는 막대 — 왼쪽 끝이 0%, 오른쪽 끝이 100%. y 는 막대의 위, ratio 는 0~1 로 자른다. 끝이 빛난다."""
    c.box(x1, y, x2, y + height, height / 2, TRACK)
    if ratio > 0:
        end = x1 + max(height, (x2 - x1) * min(ratio, 1))
        light, middle, dark = fill
        c.box(x1, y, end, y + height, height / 2, (dark, middle, light), angle=0)
        c.glow(end - 2, y + height / 2, height * 2, middle, 0.5)


def exp_text(ratio: float, digits: int = 0) -> str:
    """막대 옆에 적는 %. 버림이라 다음 레벨이 되기 전에는 `100%` 가 나오지 않는다."""
    unit = 10**digits
    value = min(int(ratio * 100 * unit + 1e-6), 100 * unit - 1)
    return f"{value / unit:.{digits}f}%"


def grade(c: Canvas, x: float, y: float, name: str, *, size: int = SIZE_NOTE) -> float:
    """잠재 등급 — 색 점과 이름. y 는 밑선. 오른쪽 끝의 x 를 돌려준다."""
    color = GRADE_COLORS.get(name, MUTED)
    c.dot(x + 3.5, y - size * 0.36, 3.5, color)
    c.text(x + 12, y, name, size, color)
    return x + 12 + c.width(name, size, False)


# ── 움직이는 그림 ───────────────────────────────────────────────────────────


def moving(frames: Sequence[Image.Image], ms: Sequence[int], *, loop: int = 0) -> bytes:
    """장들 → 움직이는 WebP. loop 0 은 계속 되풀이, 1 은 한 번만.

    온전한 장(kmin, kmax)이 드물면 캐릭터 둘레의 빛이 얼룩진다.
    """
    first, *rest = frames
    out = io.BytesIO()
    first.save(
        out,
        "WEBP",
        save_all=True,
        append_images=rest,
        duration=list(ms),
        loop=loop,
        quality=88,
        method=1,
        kmin=3,
        kmax=5,
    )
    return out.getvalue()


def play_once(frames: Sequence[Canvas], ms: Sequence[int], *, motion: bool) -> bytes:
    """한 번 움직이고 마지막 장에서 멈추는 그림. ms 는 장마다의 시간이다.

    첫 장부터 모든 글이 있어야 한다. motion 은 `Config.card_motion` 이고, 끄면 마지막 장만 보낸다.
    """
    if not motion or len(frames) == 1:
        return frames[-1].still()
    return moving([frame.image for frame in frames], ms, loop=1)


def steady_zoom(
    poses: Sequence[Image.Image | None],
    half: int,
    zoom: float,
    room: float,
    walk: Sequence[Image.Image] = (),
) -> float:
    """이 자세들이 모두 room 높이에 드는 배율. 장마다 따로 줄이면 움직이는 동안 몸의 크기가 달라진다.

    walk = 걷는 장들. 함께 잰 `span` 으로 그리므로 여기서도 함께 잰다.
    """
    reaches = [span([image], half) for image in poses if image is not None]
    reaches.append(span(walk, half))
    return min([zoom, *(room / (foot - top) for top, foot in filter(None, reaches))])


# ── 한 사람의 순간 ──────────────────────────────────────────────────────────
# 한 사람의 소식이 함께 쓰는 배치. 왼쪽에 캐릭터, 오른쪽에 별명과 큰 글이 온다.

MOMENT_X = 352  # 오른쪽 글의 왼쪽 끝
MOMENT_END = WIDTH - 40
MOMENT_ROOM = MOMENT_END - MOMENT_X
MOMENT_HEIGHT, MOMENT_CX = 320, 184  # 카드 높이, 전신의 가운데 x
MOMENT_FLOOR = 286
_MOMENT_TALL = 238  # 캐릭터의 키가 넘지 않는 높이
_HALF = 44  # 그림이 글까지 오지 않는 폭(원본 px)
_MOMENT_ZOOM = 3.4
_HOPS = (0, 0, 0, 0, 10, 17, 20, 17, 10, 0)  # 장마다 캐릭터가 뜬 높이
_HOP_MS = (300, 110, 70, 70, 80, 80, 90, 80, 80, 80)


def moment_stage(color: RGB = GOLD[1], power: float = 0) -> Canvas:
    """글이 없는 도화지. 캐릭터 뒤로 color 의 빛이 번진다."""
    lights = ((MOMENT_CX, 130, 260, 0.26), (560, 60, 380, 0.06))
    c = Canvas(WIDTH, MOMENT_HEIGHT, lights)
    if power:
        moment_light(c, color, power)
    return c


def moment_light(c: Canvas, color: RGB, power: float) -> None:
    c.glow(MOMENT_CX, 180, 200, color, power)


def moment_name(
    c: Canvas, owner: str, name: str, y: float, badge: str | None = None
) -> None:
    """별명과 같은 줄의 캐릭터 이름. badge 는 오른쪽 위의 표시, y 는 밑선.

    두 이름이 같으면 한 번만 쓴다. 별명이 길어 캐릭터 이름이 들어갈 자리가 없으면 별명만 쓴다.
    """
    room = MOMENT_ROOM
    if badge:
        left = corner_badge(c, badge)
        room = left - _TITLE_GAP - MOMENT_X if y < 86 else room
    owner, name = both_names(c, owner, name)
    shown = c.fit(owner, SIZE_NAME, False, room)
    c.text(MOMENT_X, y, shown, SIZE_NAME, TEXT)
    used = c.width(shown, SIZE_NAME, False) + _TITLE_GAP
    if name and room - used >= min(100, c.width(name, SIZE_NOTE, False)):
        name = c.fit(name, SIZE_NOTE, False, room - used)
        c.text(MOMENT_X + used, y, name, SIZE_NOTE, MUTED)


def moment_body(
    c: Canvas,
    image: Image.Image | None,
    up: int = 0,
    *,
    x: float = MOMENT_CX,
    zoom: float = _MOMENT_ZOOM,
    reach: tuple[int, int] | None = None,
    shadow: bool = True,
) -> None:
    """왼쪽의 전신. up 만큼 바닥에서 뜬다. 걸어 들어올 때는 장마다의 x 와 `span` 을 넘긴다.

    움직이는 카드는 zoom 에 `moment_zoom` 을 넘긴다.
    """
    c.character(
        image,
        x,
        MOMENT_FLOOR,
        zoom=zoom,
        room=_MOMENT_TALL,
        half=_HALF,
        reach=reach,
        up=up,
        shadow=shadow,
    )


def moment_zoom(
    poses: Sequence[Image.Image | None], walk: Sequence[Image.Image] = ()
) -> float:
    return steady_zoom(poses, _HALF, _MOMENT_ZOOM, _MOMENT_TALL, walk)


def hop_once(
    base: Canvas,
    still: bytes | None,
    jump: bytes | None,
    paint: Callable[[Canvas, int], None] | None = None,
    *,
    motion: bool,
) -> bytes:
    """base 위에서 캐릭터가 한 번 폴짝 뛰고 멈춘다. paint(도화지, 장)는 0~9장에서 함께 변하는 것을 그린다.

    서 있는 그림과 뛰는 그림이 다 있어야 움직인다. 하나라도 없으면 멈춘 그림이다.
    """
    standing, jumping = load_character(still), load_character(jump)
    motion = motion and standing is not None and jumping is not None
    standing, zoom = standing or jumping, moment_zoom((standing, jumping))
    frames = []
    for i in range(len(_HOPS)) if motion else [len(_HOPS) - 1]:
        c = base.copy()
        if paint:
            paint(c, i)
        moment_body(c, jumping if _HOPS[i] else standing, _HOPS[i], zoom=zoom)
        frames.append(c)
    return play_once(frames, _HOP_MS[-len(frames) :], motion=motion)


# ── 여럿이 차례로 폴짝 ──────────────────────────────────────────────────────


def hop_in_turn(
    base: Canvas,
    people: Sequence[tuple[float, bytes | None, bytes | None]],
    floor: float,
    *,
    zoom: float,
    room: float,
    half: int = _HALF,
    motion: bool,
) -> bytes:
    """바닥선 위에 나란히 선 사람들이 왼쪽부터 한 번씩 폴짝 뛴다. people = (x, 서 있는 그림, 뛰는 그림)."""
    high = 22
    hops = (0, high - 10, high, high - 10)
    bodies = []
    for x, still, jump in people:
        images = load_character(still), load_character(jump)
        size = steady_zoom(images, half, zoom, room)
        bodies.append((x, images[0] or images[1], images[1], None not in images, size))
    motion = motion and any(moves for *_, moves, _ in bodies)
    count = len(hops) * len(people) + 1 if motion else 1
    frames = []
    for step in range(count):
        c = base.copy()
        turn, hop = divmod(step, len(hops))
        for i, (x, still, jump, moves, size) in enumerate(bodies):
            up = hops[hop] if moves and i == turn else 0
            image = jump if up else still
            c.character(image, x, floor, zoom=size, room=room, half=half, up=up)
        frames.append(c)
    return play_once(frames, [300, *[80] * (count - 1)], motion=motion)
