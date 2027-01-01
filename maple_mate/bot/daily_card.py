"""일일 소식 카드 — 한 명은 한 사람의 순간, 두세 명은 나란히 서서 차례로 폴짝, 네 명부터 얼굴 줄 (순수 렌더, #301).

한 사람은 한 자리에만 나온다. 두 명부터는 모두 축하할 사람이라 아무도 주황으로 칠하지 않는다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple

from . import texts
from .canvas import (
    ACCENT,
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import (
    MOMENT_END,
    MOMENT_HEIGHT,
    MOMENT_ROOM,
    MOMENT_X,
    both_names,
    exp_bar,
    hop_in_turn,
    hop_once,
    moment_name,
    moment_stage,
    name_row,
    name_tag,
    same_size,
    title_row,
)
from .tokens import RGB

MAX_STARS = 10  # 넘친 사람은 부르는 쪽이 글로 적는다
FRIEND = "{name}"  # `Deed.text` 에서 상대 이름이 들어갈 자리

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_SIZES = (SIZE_VALUE, SIZE_NAME, SIZE_TITLE)  # 한 일의 글자. 칸을 넘으면 줄인다
_BIG_LINE, _LINE = 44, 30  # 큰 글 한 줄과 나머지 한 줄의 높이
# 한 명
_FILLED = (0.55, 0.68, 0.84, 1, 1, 1, 1, 1, 1, 1)  # 장마다 막대가 찬 정도
# 두세 명: 인원 → (가운데 x, 배율, 글의 폭)
_LAYOUT = {2: ((210, 570), 3, 330), 3: ((142, 390, 638), 2.8, 236)}
_FLOOR = 306
# 네 명부터
_TOP, _ROW = 74, 76
_COLUMNS = 28  # 두 줄 사이
_TEXT_X = 70  # 줄의 왼쪽 끝에서 글까지
_ONE_A_LINE = 5  # 이 인원까지 한 줄에 한 명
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

    세 명까지는 한 번 움직이고 멈춘다. 네 명부터와 rows(인원과 상관없이 얼굴 줄)는 움직이지 않는다.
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
    c = moment_stage(ACCENT[1], 0.09)
    first, *others = star.deeds
    if first.reached and not others:
        level, down = first.level, 0 if first.level else 24
        moment_name(c, star.name, star.character, 92 + down, badge)
        if not level:
            _reached(c, 160 + down, str(first))
            return hop_once(c, star.image, star.jump, motion=motion)
        at = MOMENT_X - 2, 176
        c.number(*at, f"Lv.{level}", SIZE_HERO, ACCENT[:2], unit=TEXT)
        c.text(MOMENT_X, 246, str(level - 1), SIZE_NOTE, MUTED)
        reached = f"{level} {texts.DAILY_REACHED}"
        c.text(MOMENT_END, 246, reached, SIZE_NOTE, TEXT, anchor="rs")

        def fill(c: Canvas, step: int) -> None:
            exp_bar(c, MOMENT_X, MOMENT_END, 208, _FILLED[step], ACCENT, height=6)

        return hop_once(c, star.image, star.jump, fill, motion=motion)

    height = len(star.deeds) * _BIG_LINE + (_LINE if star.more else 0)
    y = (MOMENT_HEIGHT - 40 - height) / 2 + 22
    moment_name(c, star.name, star.character, y, badge)
    y += 4
    size = same_size(c, [str(deed) for deed in star.deeds], MOMENT_ROOM, _SIZES)
    for i, deed in enumerate(star.deeds):
        y += _BIG_LINE
        text = _short(c, deed, size, MOMENT_ROOM)
        c.text(MOMENT_X, y, text, size, NAME if i else ACCENT[:2], bold=True)
    if star.more:
        rest = texts.DAILY_FEATS_REST.format(count=star.more)
        c.text(MOMENT_X, y + _LINE + 2, rest, SIZE_BODY, TEXT)
    return hop_once(c, star.image, star.jump, motion=motion)


def _reached(c: Canvas, y: float, text: str) -> None:
    """`전투력 3억 달성`. 앞의 값만 크다."""
    word = texts.DAILY_REACHED
    room = MOMENT_ROOM - 10 - c.width(word, SIZE_NAME, True)
    size = same_size(c, [text], room, (SIZE_MOMENT, *_SIZES))
    text = c.fit(text, size, True, room)
    c.text(MOMENT_X - 2, y, text, size, ACCENT[:2], bold=True)
    x = MOMENT_X + c.width(text, size, True) + 10
    c.text(x, y, word, SIZE_NAME, NAME, bold=True)


# ── 두세 명 ─────────────────────────────────────────────────────────────────


def _lines(c: Canvas, star: Star, room: float) -> list[tuple[str, int, RGB, int]]:
    """이름표 아래의 (글, 크기, 색, 줄 높이). 첫 일만 크다."""
    lines = []
    for i, deed in enumerate(star.deeds):
        sizes = (SIZE_BODY,) if i else _SIZES
        size = same_size(c, [str(deed)], room, sizes)
        before, _, after = deed.text.partition(FRIEND)
        if deed.friend and before and c.width(str(deed), size, True) > room:
            # 한 줄에 다 들어가지 않으면 상대 이름 앞에서 줄을 바꾼다
            lines.append((before.strip(), SIZE_BODY, TEXT, _LINE))
            deed = replace(deed, text=FRIEND + after)
            size = same_size(c, [str(deed)], room, sizes)
        color, height = (TEXT, _LINE) if i else (NAME, _BIG_LINE)
        lines.append((_short(c, deed, size, room), size, color, height))
    if star.more:
        rest = texts.DAILY_FEATS_REST.format(count=star.more)
        lines.append((rest, SIZE_BODY, TEXT, _LINE))
    return lines


def _together(stars: Sequence[Star], badge: str | None, motion: bool) -> bytes:
    centers, zoom, room = _LAYOUT[len(stars)]
    ruler = Canvas(1, 1)
    written = [_lines(ruler, star, room) for star in stars]
    row = name_row(ruler, [_Named(star.name, star.character) for star in stars])
    tall = max(sum(height for *_, height in lines) for lines in written)
    c = Canvas(WIDTH, _FLOOR + 60 + row + tall + 16, ((WIDTH / 2, 130, 420, 0.18),))
    title_row(c, texts.DAILY_TITLE, challengers=bool(badge))
    c.hair(PAD, WIDTH - PAD, _FLOOR, 1)
    for star, x, lines in zip(stars, centers, written, strict=True):
        name_tag(c, x, _FLOOR + 42, room, owner=star.name, name=star.character)
        y = _FLOOR + 48 + row
        for text, size, color, height in lines:
            y += height
            c.text(x, y, text, size, color, bold=size > SIZE_BODY, anchor="ms")
    people = [
        (x, star.image, star.jump) for x, star in zip(centers, stars, strict=True)
    ]
    room = _FLOOR - 70
    return hop_in_turn(c, people, _FLOOR + 1, zoom=zoom, room=room, motion=motion)


class _Named(NamedTuple):
    owner: str
    name: str


# ── 네 명부터 ───────────────────────────────────────────────────────────────


def _rows(stars: Sequence[Star], total: int, badge: str | None) -> bytes:
    """다섯 명까지 한 줄에 한 명, 여섯 명부터 두 명. 왼쪽 줄을 위에서 아래로 먼저 채운다."""
    two = len(stars) > _ONE_A_LINE
    high = (len(stars) + 1) // 2 if two else len(stars)
    width = (WIDTH - PAD * 2 - (_COLUMNS if two else 0)) / (2 if two else 1)
    c = Canvas(WIDTH, _TOP + high * _ROW + 16, ((WIDTH / 2, 60, 420, 0.14),))
    count = total if total > max(_LAYOUT) else 0
    title_row(c, texts.DAILY_TITLE, challengers=bool(badge), count=count)
    for i, star in enumerate(stars):
        column, row = divmod(i, high)
        x, y = PAD + column * (width + _COLUMNS), _TOP + row * _ROW
        if row:
            c.hair(x, x + width, y)
        middle = y + _ROW / 2
        c.face(load_character(star.image), x + 28, middle, 26)
        (_cell if two else _row)(c, star, x + _TEXT_X, x + width, middle)
    return c.still()


def _name(c: Canvas, star: Star, size: int, limit: float) -> str:
    return c.fit(both_names(c, star.name, star.character)[0], size, True, limit)


def _row(c: Canvas, star: Star, left: float, right: float, middle: float) -> None:
    """이름은 왼쪽, 한 일은 오른쪽 끝."""
    room = right - left - 16
    kept = c.width(_name(c, star, SIZE_NAME, _ROW_NAME), SIZE_NAME, True)
    deeds = " ".join(filter(None, _joined(c, star, SIZE_TITLE, room - kept)))
    c.text(right, middle + 8, deeds, SIZE_TITLE, TEXT, bold=True, anchor="rs")
    name = _name(c, star, SIZE_NAME, room - c.width(deeds, SIZE_TITLE, True))
    c.text(left, middle + 9, name, SIZE_NAME, NAME, bold=True)


def _cell(c: Canvas, star: Star, left: float, right: float, middle: float) -> None:
    """이름 아래에 한 일. 상대가 있는 일은 길어서 `외 N건` 을 이름 줄의 오른쪽 끝에 둔다."""
    room = right - left
    deeds = [replace(deed, text=deed.brief or deed.text) for deed in star.deeds]
    star, apart = replace(star, deeds=deeds), bool(deeds[0].friend)
    done, rest = _joined(c, star, SIZE_BODY, room, apart=apart)
    if rest and apart:
        c.text(right, middle - 4, rest, SIZE_NOTE, TEXT, anchor="rs")
        room -= c.width(rest, SIZE_NOTE, False) + 8
    elif rest:
        done = f"{done} {rest}"
    name = _name(c, star, SIZE_NOTE, room)
    c.text(left, middle - 4, name, SIZE_NOTE, MUTED, bold=True)
    c.text(left, middle + 22, done, SIZE_BODY, NAME, bold=True)
