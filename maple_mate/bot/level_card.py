"""`/비교` 의 레벨 카드 — 뒤에서 앞으로 두세 명이 서고, 사람마다 경험치 막대가 있다 (순수 렌더).

막대의 자는 언제나 그 레벨의 0~100% 다. 누가 서고 어느 차이가 주황인지는 부르는 쪽이 정한다. 둘이면
앞선 사람이 크고, 차이가 가운데에 가장 크게 선다. 두 사람의 순위 소식(`news_card`)도 같은 자리를 쓴다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import texts
from .canvas import (
    ACCENT,
    METAL,
    MUTED,
    NAME,
    NEUTRAL,
    PAD,
    SIZE_BIG,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_VALUE,
    TEXT,
    TILE,
    TRACK,
    WIDTH,
    Canvas,
    Tint,
    load_character,
)
from .card_parts import (
    exp_bar,
    exp_text,
    name_row,
    name_tag,
    one_line,
    same_size,
    title_row,
)

# 두 사람
PAIR_FLOOR, PAIR_X = 282, (168, 612)
_CLOSE_X = (252, 528)  # 차이가 없을 때(공유 링크)
_PAIR_HEIGHT, _PAIR_BAR, _PAIR_ROOM = 436, 200, 272
# 세 사람
_FLOOR, _HEIGHT, _CENTERS = 306, 474, (142, 390, 638)
_BAR, _ROOM = 176, 216


@dataclass(frozen=True)
class Racer:
    """카드에 서는 한 사람. ratio = 그 레벨에서 채운 경험치(0~1), image = 자세 PNG.

    ratio 가 None 이면 %와 막대가 없다(공유 링크에서 가린 친구).
    """

    name: str
    owner: str  # 서버 별명
    level: int
    ratio: float | None
    rank: int
    image: bytes | None = None  # 없거나 깨졌으면 실루엣


def render_level(
    racers: Sequence[Racer],
    gaps: Sequence[tuple[str, bool]],
    *,
    week: tuple[str, str] | None = None,
    png: bool = False,
    **marks,
) -> bytes:
    """racers 는 뒤 → 앞(왼쪽 → 오른쪽) 두세 명, gaps 는 이웃 사이의 (글, 주황인지)다. 글이 비면 그 차이는 없다.

    week 는 7일 동안 오른 (별명, `0.4레벨`), marks 는 `title_row` 에 넘기는 표시다.
    """
    if len(racers) == 2:
        gap = gaps[0][0] if gaps else ""
        xs = PAIR_X if gap else _CLOSE_X
        c = pair_stage(racers, extra=36 if week else 0, xs=xs)
        tied = racers[0].rank == racers[1].rank
        for racer, x, zoom in zip(racers, xs, (2.4, 3.2), strict=True):
            zoom = 2.8 if tied else zoom
            body = load_character(racer.image)
            c.character(body, x, PAIR_FLOOR + 1, zoom=zoom, room=PAIR_FLOOR - 60)
        if gap:
            pair_gap(c, gap)
    else:
        c = _three(racers, gaps, 36 if week else 0)
    if week:
        _draw_week(c, *week)
    title_row(c, "레벨", **marks)
    return c.still(png=png)


# ── 두 사람 ─────────────────────────────────────────────────────────────────


def pair_stage(
    racers: Sequence[Racer],
    *,
    extra: int = 0,
    xs: tuple[float, float] = PAIR_X,
) -> Canvas:
    """뒤처진 사람과 앞선 사람의 바닥선 아래까지. 캐릭터와 가운데 글은 부르는 쪽이 그린다."""
    row = name_row(Canvas(1, 1), racers)
    lights = ((xs[1], 120, 300, 0.22),)
    c = Canvas(WIDTH, _PAIR_HEIGHT + row + extra, lights)
    tied = racers[0].rank == racers[1].rank
    if not tied:
        c.glow(xs[1], 190, 230, ACCENT[1], 0.12)
    c.hair(PAD, WIDTH - PAD, PAIR_FLOOR, 1)
    for i, (racer, x, percent) in enumerate(
        zip(racers, xs, percents(racers), strict=True)
    ):
        fill = ACCENT if i and not tied else NEUTRAL
        _draw_racer(c, racer, percent, x, PAIR_FLOOR, _PAIR_ROOM, _PAIR_BAR, row, fill)
    return c


def pair_gap(c: Canvas, now: str, before: str = "") -> None:
    """두 사람 사이의 차이. before 를 주면 줄을 그은 전의 차이를 위에 적는다. `거의 동률` 은 글만."""
    x = WIDTH / 2
    if before:
        c.text(x, 120, before, SIZE_BODY, MUTED, anchor="ms")
        half = c.width(before, SIZE_BODY, False) / 2 + 3
        c.box(x - half, 112, x + half, 113.5, 0.5, MUTED)
    number, unit, _ = now.partition("레벨")
    sizes = (SIZE_MOMENT, SIZE_BIG)
    size = same_size(c, [number + unit], 190, sizes, number=True)
    color = NAME if now == texts.COMPARE_TIED else ACCENT[:2]
    c.number(x, 184, number + unit, size, color, unit=ACCENT[1], anchor="ms")
    if unit:
        c.text(x, 218, texts.CARD_GAP, SIZE_BODY, TEXT, anchor="ms")


# ── 세 사람 ─────────────────────────────────────────────────────────────────


def _three(
    racers: Sequence[Racer], gaps: Sequence[tuple[str, bool]], extra: int
) -> Canvas:
    row = name_row(Canvas(1, 1), racers)
    c = Canvas(WIDTH, _HEIGHT + row + extra, ((WIDTH / 2, 120, 420, 0.16),))
    c.hair(PAD, WIDTH - PAD, _FLOOR, 1)
    for racer, x in zip(racers, _CENTERS, strict=True):
        body = load_character(racer.image)
        c.character(body, x, _FLOOR + 1, zoom=2.8, room=_FLOOR - 66)
    for i, (gap, hot) in enumerate(gaps):
        if gap:
            _gap_pill(c, (_CENTERS[i] + _CENTERS[i + 1]) / 2, gap, hot)
    for racer, x, percent in zip(racers, _CENTERS, percents(racers), strict=True):
        fill = METAL.get(racer.rank, NEUTRAL)
        _draw_racer(c, racer, percent, x, _FLOOR + 18, _ROOM, _BAR, row, fill)
    return c


def _gap_pill(c: Canvas, x: float, gap: str, hot: bool) -> None:
    """두 사람 사이의 바닥에 놓는 차이. 머리를 덮지 않는다."""
    size = SIZE_NAME if any(letter.isdigit() for letter in gap) else SIZE_BODY
    half = c.number_width(gap, size) / 2 + 14
    c.box(x - half, _FLOOR - 21, x + half, _FLOOR + 21, 21, (TILE, TRACK))
    color, unit = (ACCENT[:2], ACCENT[1]) if hot else (TEXT, MUTED)
    c.number(x, _FLOOR + size * 0.36, gap, size, color, unit=unit, anchor="ms")


# ── 한 사람 ─────────────────────────────────────────────────────────────────


def _draw_racer(
    c: Canvas,
    racer: Racer,
    percent: str,
    x: float,
    floor: float,
    room: float,
    bar: float,
    row: int,
    fill: Tint,
) -> None:
    """한 사람의 이름표, `Lv.288 19%`, 폭 bar 의 경험치 막대. row = 캐릭터 이름 줄의 높이."""
    y = floor + 42
    name_tag(c, x, y, room, owner=racer.owner, name=racer.name, rank=racer.rank)
    level = [
        ("Lv.", SIZE_BODY, MUTED, False),
        (str(racer.level), SIZE_VALUE, NAME, True),
    ]
    if racer.ratio is None:
        one_line(c, x, y + row + 52, level)
        return
    level.append((f"  {percent}", SIZE_NOTE, MUTED, False))
    one_line(c, x, y + row + 52, level)
    exp_bar(c, x - bar / 2, x + bar / 2, y + row + 78, racer.ratio, fill)


def percents(racers: Sequence[Racer]) -> list[str]:
    """사람마다 적을 %. 차이가 있는데 같은 글이 되는 사람들은 둘째 자리까지 적는다.

    %를 적지 않는 사람은 비어 있고 견주지도 않는다. 그 사람 때문에 자릿수가 늘면 그 사람의 %가 드러난다.
    """
    levels = [(r.level, r.ratio) for r in racers if r.ratio is not None]

    def written(racer: Racer) -> str:
        if racer.ratio is None:
            return ""
        short = exp_text(racer.ratio)
        close = any(
            level == racer.level and ratio != racer.ratio and exp_text(ratio) == short
            for level, ratio in levels
        )
        return exp_text(racer.ratio, 2) if close else short

    return [written(racer) for racer in racers]


def _draw_week(c: Canvas, owner: str, gain: str) -> None:
    """`지우 님은 7일 동안 0.4레벨 올랐어요`. 넘치면 별명만 줄인다."""
    rest = c.width(texts.COMPARE_MY_WEEK.format(name="", gain=gain), SIZE_BODY, False)
    owner = c.fit(owner, SIZE_BODY, False, WIDTH - PAD * 2 - rest)
    line = texts.COMPARE_MY_WEEK.format(name=owner, gain=gain)
    c.text(WIDTH / 2, c.height - 24, line, SIZE_BODY, TEXT, anchor="ms")
