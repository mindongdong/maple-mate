"""일일 소식 카드 — 한 명은 한 사람의 순간, 두세 명은 나란히 서서 차례로 폴짝, 네 명부터 얼굴 줄 (순수 렌더, #301).

한 사람은 한 자리에만 나온다. 두 명부터는 모두 축하할 사람이라 아무도 주황으로 칠하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from . import texts
from .canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
    fade_sides,
    load_character,
)
from .card_parts import (
    MOMENT_HEIGHT,
    MOMENT_ROOM,
    MOMENT_X,
    exp_bar,
    hop_once,
    moment_card,
    name_tag,
    play_once,
    same_size,
    title_row,
)
from .tokens import PX, RGB

MAX_STARS = 10  # 넘친 사람은 부르는 쪽이 글로 적는다
FRIEND = "{name}"  # `Deed.text` 에서 상대 이름이 들어갈 자리

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_GAP, _SPACE, _PAD = PX["space-2"], PX["space-3"], PX["space-4"]
_SIZES = (SIZE_VALUE, SIZE_NAME, SIZE_TITLE)  # 한 일의 글자. 칸을 넘으면 줄인다
_BIG_LINE, _LINE = 46, 32  # 큰 글 한 줄과 나머지 한 줄의 높이
# 한 명
_LEVEL_NAME, _LEVEL_Y, _BAR_Y, _BAR, _ENDS_Y = 90, 104, 194, 14, 218
_REACHED_GAP = 10
_FILLED = (0.55, 0.68, 0.84, 1, 1, 1, 1, 1, 1, 1)  # 장마다 막대가 찬 정도
# 두세 명: 인원 → (가운데 x, 바닥선 y, 배율, 글의 폭)
_LAYOUT = {
    2: ((210, 570), 326, 3.5, 330),
    3: ((140, 390, 640), 290, 3, 236),
}
_HALF, _TALL = 42, 78  # 캐릭터의 남길 좌우 폭과 키(원본 px)
_NAMES, _DEEDS = 14, 76  # 바닥선에서 이름표와 한 일까지
_HOP = 24  # 뛰는 높이
_HOPS = (
    _HOP // 2,
    _HOP,
    _HOP // 2,
    0,
)  # 한 사람이 뛰는 네 장. 앞사람이 내려선 다음에 뛴다
_FIRST_MS, _HOP_MS = 300, 90
# 네 명부터
_TOP, _FACE = 64, 56
_TEXT_X = 78  # 칸의 왼쪽 끝에서 글까지
_ONE_A_LINE = 5  # 이 인원까지 한 줄에 한 명
_ROW, _CELL = 72, 76  # 한 줄에 한 명일 때와 두 명일 때의 높이
_ROW_NAME = 150  # 한 일이 길어도 이름에 남기는 폭. 이름이 짧으면 그만큼만
_ROW_FRIEND = 120  # 상대 이름이 이보다 짧아져야 하면 뒤의 일을 `외 N건` 으로 넘긴다


@dataclass(frozen=True)
class Deed:
    """한 사람이 이룬 일 하나."""

    text: str  # "Lv.288", "22성 성공 2번", "전투력으로 {name} 님을 역전"
    friend: str = ""  # 상대 이름. 칸을 넘으면 이것부터 줄인다
    count: int = 1  # `외 N건` 에 셀 수
    reached: bool = False  # `달성!` 을 붙이는 기록인지
    level: int = 0  # 레벨업이면 새 레벨
    brief: str = ""  # 한 줄에 두 명일 때의 짧은 text. "전투력 {name} 님을 역전"

    def named(self, friend: str) -> str:
        return self.text.replace(FRIEND, friend)

    def __str__(self) -> str:
        return self.named(self.friend)


@dataclass(frozen=True)
class Star:
    """소식의 주인공 한 명."""

    name: str  # 서버 별명
    character: str
    deeds: Sequence[Deed]
    image: bytes | None  # 서 있는 그림. 없거나 깨졌으면 실루엣
    jump: bytes | None = None  # 뛰는 그림. 얼굴 줄에는 쓰지 않는다
    more: int = 0  # deeds 에 다 담지 못한 일의 수


def render_daily(
    stars: Sequence[Star],
    *,
    total: int = 0,
    badge: str | None = None,
    rows: bool = False,
    motion: bool,
) -> bytes:
    """stars 는 싣는 순서대로 1~10명, total 은 카드에 못 실은 사람까지 센 수(비우면 stars 의 수).

    세 명까지는 한 번 움직이고 멈추는 GIF, 네 명부터와 rows(인원과 상관없이 얼굴 줄)는 PNG 다.
    """
    if rows or len(stars) not in (1, *_LAYOUT):
        return _rows(stars, total or len(stars), badge)
    if len(stars) == 1:
        return _solo(stars[0], badge, motion)
    return _together(stars, badge, motion)


# ── 글 줄이기 ───────────────────────────────────────────────────────────────


def _short(c: Canvas, deed: Deed, size: int, room: float) -> str:
    """room 안에 드는 글. 상대 이름부터 줄인다."""
    text = str(deed)
    if deed.friend and c.width(text, size, True) > room:
        left = room - c.width(deed.named(""), size, True)
        text = deed.named(c.fit(deed.friend, size, True, int(left)))
    if c.width(text, size, True) > room:
        text = c.fit(text, size, True, int(room))
    return text


def _joined(
    c: Canvas, star: Star, size: int, room: float, *, apart: bool = False
) -> tuple[str, str]:
    """(한 줄로 이은 한 일, `외 N건`). 넘치면 뒤의 일을 통째로 `외 N건` 에 넘긴다.

    apart = `외 N건` 을 다른 자리에 적는다. 아니면 이 줄의 끝에 이어 적을 폭을 남긴다.
    """
    dot = " · "
    for shown in range(len(star.deeds), 0, -1):
        deeds = star.deeds[:shown]
        count = star.more + sum(deed.count for deed in star.deeds[shown:])
        rest = texts.DAILY_FEATS_REST.format(count=count) if count else ""
        least = [_least(c, deed, size) for deed in deeds]
        spare = room - sum(least) - c.width(dot * (shown - 1), size, True)
        if rest and not apart:
            spare -= c.width(f" {rest}", size, True)
        if spare >= 0:
            break
    parts = []
    for deed, width in zip(deeds, least, strict=True):
        parts.append(_short(c, deed, size, width + spare))
        spare -= c.width(parts[-1], size, True) - width
    return dot.join(parts), rest


def _least(c: Canvas, deed: Deed, size: int) -> float:
    """이 일을 적는 데 드는 가장 작은 폭. 상대 이름은 `_ROW_FRIEND` 까지 줄일 수 있다."""
    if not deed.friend:
        return c.width(str(deed), size, True)
    room = c.width(deed.named(""), size, True) + _ROW_FRIEND
    return c.width(_short(c, deed, size, room), size, True)


# ── 한 명 ───────────────────────────────────────────────────────────────────


def _solo(star: Star, badge: str | None, motion: bool) -> bytes:
    first, *others = star.deeds
    if first.reached and not others:
        level = first.level
        top = _LEVEL_Y if level else (MOMENT_HEIGHT - SIZE_NAME - SIZE_MOMENT) / 2 + 29
        c = moment_card(star.name, star.character, badge, y=top - 14)
        _reached(c, top, str(first))
        if not level:
            return hop_once(c, star.image, star.jump, motion=motion)
        end = WIDTH - _PAD
        c.text(MOMENT_X, _ENDS_Y, f"Lv.{level - 1}", SIZE_BODY, MUTED, anchor="la")
        c.text(end, _ENDS_Y, f"Lv.{level}", SIZE_BODY, MUTED, anchor="ra")

        def fill(c: Canvas, step: int) -> None:
            exp_bar(c, MOMENT_X, end, _BAR_Y, _FILLED[step], ACCENT, height=_BAR)

        return hop_once(c, star.image, star.jump, fill, motion=motion)

    height = len(star.deeds) * _BIG_LINE + (_LINE if star.more else 0)
    top = (MOMENT_HEIGHT - SIZE_NAME - height) / 2 + 30
    c = moment_card(star.name, star.character, badge, y=top - 12)
    size = same_size(c, [str(deed) for deed in star.deeds], MOMENT_ROOM, _SIZES)
    for i, deed in enumerate(star.deeds):
        y = top + _BIG_LINE * (i + 0.5)
        color = NAME if i else ACCENT
        text = _short(c, deed, size, MOMENT_ROOM)
        c.text(MOMENT_X, y, text, size, color, bold=True, anchor="lm")
    if star.more:
        rest = texts.DAILY_FEATS_REST.format(count=star.more)
        y = top + _BIG_LINE * len(star.deeds) + _LINE / 2
        c.text(MOMENT_X, y, rest, SIZE_TITLE, TEXT, bold=True, anchor="lm")
    return hop_once(c, star.image, star.jump, motion=motion)


def _reached(c: Canvas, y: float, text: str) -> None:
    """`Lv.288 달성!`. 앞의 값만 크다."""
    word = texts.DAILY_REACHED
    room = MOMENT_ROOM - _REACHED_GAP - c.width(word, SIZE_NAME, True)
    size = same_size(c, [text], room, (SIZE_MOMENT, *_SIZES))
    base = y + SIZE_MOMENT - 4
    text = c.fit(text, size, True, int(room))
    c.text(MOMENT_X - 2, base, text, size, ACCENT, bold=True, anchor="ls")
    x = MOMENT_X + c.width(text, size, True) + _REACHED_GAP
    c.text(x, base, word, SIZE_NAME, ACCENT, bold=True, anchor="ls")


# ── 두세 명 ─────────────────────────────────────────────────────────────────


def _lines(c: Canvas, star: Star, room: int) -> list[tuple[str, int, RGB, int]]:
    """이름표 아래의 (글, 크기, 색, 줄 높이). 첫 일만 크다."""
    lines = []
    for i, deed in enumerate(star.deeds):
        sizes = (SIZE_TITLE,) if i else _SIZES
        size = same_size(c, [str(deed)], room, sizes)
        before, _, after = deed.text.partition(FRIEND)
        if deed.friend and before and c.width(str(deed), size, True) > room:
            # 한 줄에 다 들어가지 않으면 상대 이름 앞에서 줄을 바꾼다
            lines.append((before.strip(), SIZE_TITLE, TEXT, _LINE))
            deed = replace(deed, text=FRIEND + after)
            size = same_size(c, [str(deed)], room, sizes)
        color, height = (TEXT, _LINE) if i else (NAME, _BIG_LINE)
        lines.append((_short(c, deed, size, room), size, color, height))
    if star.more:
        rest = texts.DAILY_FEATS_REST.format(count=star.more)
        lines.append((rest, SIZE_TITLE, TEXT, _LINE))
    return lines


def _together(stars: Sequence[Star], badge: str | None, motion: bool) -> bytes:
    centers, floor, zoom, room = _LAYOUT[len(stars)]
    ruler = Canvas(1, 1)
    written = [_lines(ruler, star, room) for star in stars]
    tall = max(sum(height for *_, height in lines) for lines in written)
    base = Canvas(WIDTH, floor + _DEEDS + tall + _SPACE)
    title_row(base, texts.DAILY_TITLE, challengers=bool(badge))
    base.box(_PAD, floor - 1, WIDTH - _PAD, floor + 2, 1, LINE)
    for star, x, lines in zip(stars, centers, written, strict=True):
        name_tag(base, x, floor + _NAMES, room, owner=star.name, name=star.character)
        y = floor + _DEEDS
        for text, size, color, height in lines:
            base.text(x, y + height / 2 - 4, text, size, color, bold=True, anchor="mm")
            y += height

    bodies = []
    for star in stars:
        still, jump = load_character(star.image), load_character(star.jump)
        moves = motion and None not in (still, jump)
        still = still or jump
        bodies.append(
            (still and fade_sides(still, _HALF), moves and fade_sides(jump, _HALF))
        )
    motion = any(jump for _, jump in bodies)
    frames = []
    for step in range(-1, len(_HOPS) * len(stars)) if motion else [-1]:
        c = Canvas(WIDTH, base.image.height // 2)
        c.image.paste(base.image)
        turn, hop = divmod(step, len(_HOPS))
        for i, (x, (still, jump)) in enumerate(zip(centers, bodies, strict=True)):
            up = _HOPS[hop] if jump and i == turn else 0
            c.character(
                jump if up else still,
                x,
                floor - up,
                zoom=zoom,
                half=_HALF,
                height=_TALL,
                among=(still, jump or None),
            )
        frames.append(c.image)
    ms = [_FIRST_MS, *[_HOP_MS] * (len(frames) - 1)]
    return play_once(frames, ms, motion=motion)


# ── 네 명부터 ───────────────────────────────────────────────────────────────


def _rows(stars: Sequence[Star], total: int, badge: str | None) -> bytes:
    """다섯 명까지 한 줄에 한 명, 여섯 명부터 두 명. 왼쪽 줄을 위에서 아래로 먼저 채운다."""
    two = len(stars) > _ONE_A_LINE
    high = (len(stars) + 1) // 2 if two else len(stars)
    height = _CELL if two else _ROW
    width = (WIDTH - _PAD * 2 - _GAP) / 2 if two else WIDTH - _PAD * 2
    c = Canvas(WIDTH, _TOP + high * (height + _GAP) - _GAP + _PAD)
    count = total if total > max(_LAYOUT) else 0
    title_row(c, texts.DAILY_TITLE, challengers=bool(badge), count=count)
    for i, star in enumerate(stars):
        column, row = divmod(i, high)
        x, y = _PAD + column * (width + _GAP), _TOP + row * (height + _GAP)
        c.box(x, y, x + width, y + height, PX["radius-md"], TILE)
        inset = (height - _FACE) / 2
        c.face(load_character(star.image), x + inset, y + inset, _FACE)
        (_cell if two else _row)(c, star, x + _TEXT_X, x + width, y, height)
    return c.png()


def _name(c: Canvas, star: Star, limit: float) -> str:
    name = c.printable(star.name) or star.character
    return c.fit(name, SIZE_NAME, True, int(limit))


def _row(c: Canvas, star: Star, left, right, y, height) -> None:
    """이름은 왼쪽, 한 일은 오른쪽 끝."""
    right, middle = right - _SPACE, y + height / 2
    room = right - left - _SPACE
    kept = c.width(_name(c, star, _ROW_NAME), SIZE_NAME, True)
    deeds = " ".join(filter(None, _joined(c, star, SIZE_TITLE, room - kept)))
    c.text(right, middle, deeds, SIZE_TITLE, TEXT, bold=True, anchor="rm")
    name = _name(c, star, room - c.width(deeds, SIZE_TITLE, True))
    c.text(left, middle, name, SIZE_NAME, NAME, bold=True, anchor="lm")


def _cell(c: Canvas, star: Star, left, right, y, height) -> None:
    """이름 아래에 한 일. 상대가 있는 일은 길어서 `외 N건` 을 이름 줄의 오른쪽 끝에 둔다."""
    right -= _GAP
    room = right - left
    deeds = [replace(deed, text=deed.brief or deed.text) for deed in star.deeds]
    star, apart = replace(star, deeds=deeds), bool(deeds[0].friend)
    done, rest = _joined(c, star, SIZE_BODY, room, apart=apart)
    if rest and apart:
        c.text(right, y + 26, rest, SIZE_BODY, TEXT, bold=True, anchor="rm")
        room -= c.width(rest, SIZE_BODY, True) + _GAP
    elif rest:
        done = f"{done} {rest}"
    name = _name(c, star, room)
    c.text(left, y + 26, name, SIZE_NAME, NAME, bold=True, anchor="lm")
    c.text(left, y + 56, done, SIZE_BODY, TEXT, bold=True, anchor="lm")
