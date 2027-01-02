"""스케줄러 지난 기록 카드 — 한 캐릭터의 지난주나 이번 주 (순수 렌더, #191)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from . import texts
from .canvas import (
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import exp_bar

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_RIGHT = WIDTH - PAD
_HEAD = 126  # 머리의 높이. 바닥선까지
_LINE_H = 40
_BAR = 158, 330  # 막대의 양 끝
_COUNT = 400  # `10/12` 의 오른쪽 끝
_MISSED = 424  # 놓친 것의 왼쪽 끝
_ALT_NAMES = 3  # 대신 읽는 글의 한 줄에 적는 이름
_ALT_MAX = 1024  # 디스코드가 받는 길이


class Line(NamedTuple):
    """한 줄. said 가 있으면 막대와 수 대신 그 글을 적는다."""

    label: str
    done: int = 0
    total: int = 0
    missed: Sequence[str] = ()
    said: str = ""


def render_scheduler_week(
    name: str,
    info: str,
    title: str,
    span: str,
    heading: str,
    blocks: Sequence[Line],
    days: Sequence[Line],
    picture: bytes | None,
) -> bytes:
    """info = 레벨과 월드. span = 날짜의 범위. heading = blocks 의 이름들이 무엇인지(놓친 것, 남은 것).

    blocks = 주간 보스, 주간, 월간. days = 일일, 어제부터. 줄이 없는 덩어리는 제목째 빼고, 적을 이름이 없으면 heading 도
    빼 접속하지 않은 주가 놓친 것으로 읽히지 않게 한다.
    """
    parts = [
        (texts.SCHEDULER_WEEK_BLOCKS, heading, blocks),
        (texts.SCHEDULER_WEEK_DAILY, texts.SCHEDULER_MISSED, days),
    ]
    parts = [part for part in parts if part[2]]
    high = sum(46 + _LINE_H * len(lines) for *_, lines in parts)
    c = Canvas(WIDTH, _HEAD + high + 12 * len(parts) + 2, ((110, 80, 260, 0.2),))
    _head(c, name, info, title, span, picture)
    y = _HEAD + 32
    for i, (label, said, lines) in enumerate(parts):
        if i:
            c.hair(PAD, _RIGHT, y - 34, 0.6)
        c.text(PAD, y, label, SIZE_BODY, TEXT, bold=True)
        if any(line.missed for line in lines):
            c.text(_MISSED, y, said, SIZE_NOTE, MUTED)
        for line in lines:
            y += _LINE_H
            _line(c, line, y)
        y += 58
    return c.still()


def week_alt(
    name: str,
    title: str,
    span: str,
    heading: str,
    blocks: Sequence[Line],
    days: Sequence[Line],
) -> str:
    """카드를 못 보는 사람을 위한 글."""

    def said(line: Line, missed: str) -> str:
        if line.said:
            return f"{line.label} {line.said}"
        names = _names(line.missed, _ALT_NAMES)
        if names and not names.startswith(texts.SCHEDULER_MISSED):
            names = f"{missed} {names}"  # 지난 말일의 줄은 이름 앞에 이미 적혀 있다
        return ", ".join(
            filter(None, [f"{line.label} {line.done}/{line.total}", names])
        )

    parts = [f"{name} {title}", span, *(said(line, heading) for line in blocks)]
    if days:
        parts.append(texts.SCHEDULER_WEEK_DAILY)
        parts += [said(line, texts.SCHEDULER_MISSED) for line in days]
    return ". ".join(parts)[:_ALT_MAX]


def _head(
    c: Canvas, name: str, info: str, title: str, span: str, picture: bytes | None
) -> None:
    body = load_character(picture)
    c.character(body, 78, _HEAD - 3, zoom=1.55, room=104, half=34)
    c.hair(PAD, _RIGHT, _HEAD - 4, 1)
    x = 140
    c.text(_RIGHT, 62, title, SIZE_NAME, NAME, bold=True, anchor="rs")
    c.text(_RIGHT, 90, span, SIZE_NOTE, MUTED, anchor="rs")
    room = _RIGHT - x - c.width(title, SIZE_NAME, True) - 16
    c.text(x, 62, c.fit(name, SIZE_NAME, True, room), SIZE_NAME, NAME, bold=True)
    room = _RIGHT - x - c.width(span, SIZE_NOTE, False) - 16
    c.text(x, 90, c.fit(info, SIZE_NOTE, False, room), SIZE_NOTE, MUTED)


def _line(c: Canvas, line: Line, y: float) -> None:
    """y 는 밑선. 놓친 것이 없으면 수가 흐리다."""
    left, right = _BAR
    c.text(PAD, y, line.label, SIZE_BODY, TEXT)
    if line.said:
        c.text(left, y, line.said, SIZE_NOTE, MUTED)
        return
    exp_bar(c, left, right, y - 9, line.done / line.total)
    count, color = f"{line.done}/{line.total}", TEXT if line.missed else MUTED
    c.text(_COUNT, y, count, SIZE_NOTE, color, anchor="rs")
    if line.missed:
        c.text(_MISSED, y, _fitted(c, line.missed), SIZE_BODY, NAME)


def _names(names: Sequence[str], most: int) -> str:
    """`하드 스우 · 카오스 벨룸 외 3개`. most 개까지 이름을 적는다."""
    return " · ".join(names[:most]) + _more(len(names) - most)


def _more(rest: int) -> str:
    return " " + texts.SCHEDULER_MISSED_MORE.format(count=rest) if rest > 0 else ""


def _fitted(c: Canvas, names: Sequence[str]) -> str:
    """칸에 들어가는 만큼의 이름. 하나도 안 들어가면 첫 이름을 줄이고 남은 수는 남긴다."""
    room = _RIGHT - _MISSED
    names = [c.printable(name) for name in names]
    for most in range(len(names), 0, -1):
        said = _names(names, most)
        if c.width(said, SIZE_BODY, False) <= room:
            return said
    more = _more(len(names) - 1)
    room -= c.width(more, SIZE_BODY, False)
    return c.fit(names[0], SIZE_BODY, False, room) + more
