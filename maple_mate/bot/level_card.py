"""`/비교` 의 레벨 카드 PNG — 뒤에서 앞으로 두세 명이 서고, 사람마다 경험치 막대가 있다 (순수 렌더).

막대의 자는 언제나 그 레벨의 0~100% 다. 누가 서고 무엇이 주황인지는 부르는 쪽이 정한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import texts
from .canvas import (
    ACCENT,
    DARK,
    LINE,
    NAME,
    NEUTRAL,
    PANEL,
    SIZE_BODY,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from .card_parts import exp_bar, exp_text, name_tag, one_line, title_row
from .tokens import PX

_PAD = PX["space-4"]
_NAMES = 22  # 바닥선에서 이름표까지
_RIM = 4  # 알약이 캐릭터와 붙어 보이지 않게 두르는 바탕색


@dataclass(frozen=True)
class Racer:
    """카드에 서는 한 사람. ratio = 그 레벨에서 채운 경험치(0~1), image = 자세 PNG."""

    name: str
    owner: str  # 서버 별명
    level: int
    ratio: float
    rank: str  # `공동 1위` 처럼 다 쓴 글
    accent: bool = False  # 이름과 막대를 주황으로 (1위)
    mine: bool = False
    image: bytes | None = None  # 없거나 깨졌으면 실루엣


@dataclass(frozen=True)
class _Layout:
    floor: int  # 바닥선
    centers: Sequence[int]
    zoom: float
    half: int  # 캐릭터를 남길 좌우 폭(원본 px)
    room: int  # 이름표 폭
    bar: int  # 막대 폭
    size: int  # 격차 글자
    height: int


_LAYOUTS = {
    2: _Layout(322, (196, 584), 3.5, 56, 320, 232, SIZE_TITLE, 492),
    3: _Layout(296, (142, 390, 638), 3, 44, 236, 184, SIZE_BODY, 470),
}


def render_level(
    racers: Sequence[Racer],
    gaps: Sequence[tuple[str, bool]],
    *,
    week: str = "",
    **marks,
) -> bytes:
    """racers 는 뒤 → 앞(왼쪽 → 오른쪽) 두세 명, gaps 는 이웃 사이의 (글, 주황인지)다.

    week 는 내가 7일 동안 오른 만큼(`0.4레벨`), marks 는 `title_row` 에 넘기는 표시다.
    """
    at = _LAYOUTS[len(racers)]
    c = Canvas(WIDTH, at.height + (36 if week else 0))
    c.box(_PAD, at.floor - 1, WIDTH - _PAD, at.floor + 2, 1, LINE)
    for racer, cx in zip(racers, at.centers, strict=True):
        c.character(
            load_character(racer.image),
            cx,
            at.floor,
            zoom=at.zoom,
            half=at.half,
            height=int((at.floor - 50) / at.zoom),  # 높은 장식은 제목 줄 밑에서 자른다
        )
    for i, (text, accent) in enumerate(gaps):
        _draw_gap(c, (at.centers[i] + at.centers[i + 1]) / 2, at, text, accent)
    percent = percents([(racer.level, racer.ratio) for racer in racers])
    for racer, cx, text in zip(racers, at.centers, percent, strict=True):
        draw_racer(c, racer, text, cx, at.floor + _NAMES, room=at.room, bar=at.bar)
    for racer in racers:
        if week and racer.mine:
            _draw_week(c, racer, at.floor + 164, week)
    title_row(c, "레벨", **marks)
    return c.png()


def draw_racer(
    c: Canvas, racer: Racer, percent: str, cx: float, y: float, *, room: int, bar: int
) -> None:
    """한 사람의 이름표, `Lv.288 19%`, 폭 bar 의 경험치 막대. y 부터 126 안에 그린다.

    percent 는 `percents` 가 준 글이다.
    """
    name_tag(
        c,
        cx,
        y,
        room,
        owner=racer.owner,
        name=racer.name,
        rank=racer.rank,
        accent=racer.accent,
        mine=racer.mine,
    )
    level = (f"Lv.{racer.level}", SIZE_VALUE, NAME, True)
    one_line(c, cx, y + 100, [level, (f"  {percent}", SIZE_BODY, TEXT, False)])
    fill = ACCENT if racer.accent else TEXT
    exp_bar(c, cx - bar / 2, cx + bar / 2, y + 116, racer.ratio, fill)


def percents(levels: Sequence[tuple[int, float]]) -> list[str]:
    """(레벨, 채운 경험치)마다 적을 %. 차이가 있는데 같은 글이 되는 사람들은 둘째 자리까지 적는다."""
    short = [(level, exp_text(ratio)) for level, ratio in levels]
    return [
        exp_text(ratio, 2)
        if any(
            other == same and values != (level, ratio)
            for other, values in zip(short, levels, strict=True)
        )
        else same[1]
        for same, (level, ratio) in zip(short, levels, strict=True)
    ]


def _draw_gap(c: Canvas, cx: float, at: _Layout, text: str, accent: bool) -> None:
    """두 사람 사이의 바닥에 놓는 차이. 머리를 덮지 않는다."""
    wide = c.pill_width(text, at.size) / 2 + _RIM
    high = at.size / 2 + PX["space-2"] + _RIM
    c.box(cx - wide, at.floor - high, cx + wide, at.floor + high, high, PANEL)
    color = ACCENT if accent else NEUTRAL
    c.pill(cx, at.floor - high + _RIM, text, at.size, DARK, color)


def _draw_week(c: Canvas, me: Racer, y: float, week: str) -> None:
    """`지우 님은 7일 동안 0.4레벨 올랐어요`. 넘치면 별명만 줄인다."""
    rest = c.width(texts.COMPARE_MY_WEEK.format(name="", gain=week), SIZE_BODY, False)
    name = c.printable(me.owner) or me.name
    name = c.fit(name, SIZE_BODY, False, int(WIDTH - _PAD * 2 - rest))
    line = texts.COMPARE_MY_WEEK.format(name=name, gain=week)
    c.text(WIDTH / 2, y, line, SIZE_BODY, TEXT)
