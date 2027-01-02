"""레벨 분야 — 앞사람을 쫓아가는 카드. 나와 가까운 순위의 친구까지 세 명이 선다."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from itertools import pairwise

from ...bot import drawing, texts
from ...bot.canvas import Canvas
from ...bot.cooldowns import SPEC_PER
from ...bot.level_card import Racer, render_level
from ...character.motion import pose_image
from ...news.messages import format_gap, percent
from ...nexon.client import KST
from .. import cast, data, people, solo
from ..context import Context, Player, Screen

KEY = "level"
LABEL = "레벨"
READY = True
WORLDS = True

_AHEAD, _ME, _BEHIND = ("A02.1", "E01"), ("A00", "E02"), ("A02.1", "E07")


def label(got: data.Level | data.Power) -> str:
    """시상대와 얼굴 칸, 전투력의 한 명 카드에 적는 레벨."""
    return f"Lv.{got.entry.level} {percent(got.entry)}%"


def gap(ahead: float, behind: float) -> str:
    return format_gap(ahead - behind) if ahead != behind else texts.COMPARE_TIED


def behind(first: float, other: float) -> str:
    """단상에 적는 1위와의 차이. `−0.8레벨`."""
    text = gap(first, other)
    return f"−{text}" if text[0].isdigit() else text


def lead(ahead: cast.Place, other: cast.Place) -> tuple[str, str]:
    more = "" if ahead.value == other.value else texts.PAIR_AHEAD
    return gap(ahead.value, other.value), more


async def build(ctx: Context) -> Screen:
    loaded = await data.load(ctx, KEY, SPEC_PER)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: level.value for p, level in loaded.values.items()})
    if ctx.only:
        line = cast.pair(places, ctx.only)
    else:
        line = cast.neighbors(places, ctx.me)
    if len(line) == 1:
        [only] = line
        level = loaded.values[only.player]
        picture = await solo.draw(
            ctx,
            only.player,
            level.image_url,
            f"Lv.{level.entry.level}",
            title=LABEL,
            exp=_ratio(level),
        )
    else:
        picture = await draw(ctx, loaded.values, line, await my_week(ctx, line))
    return Screen(
        picture,
        cast=[p.player for p in line],
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
    )


async def draw(
    ctx: Context,
    levels: Mapping[Player, data.Level],
    line: Sequence[cast.Place],
    week: tuple[str, str] | None = None,
) -> bytes:
    """line 을 뒤 → 앞(왼쪽 → 오른쪽)으로 세운다. 두 명이나 세 명. week 는 7일 동안 오른 (내 별명, 만큼)."""
    racers = await racers_of(ctx, levels, line)
    gaps = gaps_of(ctx, line)
    return await drawing.draw(render_level, racers, gaps, week=week, **ctx.marks)


async def racers_of(
    ctx: Context, levels: Mapping[Player, data.Level], line: Sequence[cast.Place]
) -> list[Racer]:
    mine = cast.index_of(line, ctx.me)
    images = await asyncio.gather(
        *(
            data.picture(
                pose_image(
                    ctx.deps.nexon,
                    levels[p.player].image_url,
                    *_pose(i, mine, len(line)),
                ),
                None,
            )
            for i, p in enumerate(line)
        )
    )
    return [
        Racer(
            place.player.nickname,
            place.player.owner,
            levels[place.player].entry.level,
            _ratio(levels[place.player]),
            rank=place.rank,
            image=image,
        )
        for place, image in zip(line, images, strict=True)
    ]


def gaps_of(ctx: Context, line: Sequence[cast.Place]) -> list[tuple[str, bool]]:
    """이웃 사이의 (차이, 주황인지). 나와 바로 위 친구의 격차만 강조한다."""
    mine = cast.index_of(line, ctx.me)
    return [
        (gap(ahead.value, behind.value), i == mine)
        for i, (behind, ahead) in enumerate(pairwise(line))
    ]


def _ratio(got: data.Level) -> float:
    """그 레벨에서 채운 경험치(0~1)."""
    return got.value - got.entry.level


def _pose(i: int, mine: int | None, count: int) -> tuple[str, str]:
    """(동작, 표정). 내가 없으면 맨 앞 사람을 나머지가 쫓는다."""
    if i == mine:
        return _ME
    leading = i == count - 1 if mine is None else i > mine
    return _AHEAD if leading else _BEHIND


async def my_week(ctx: Context, line: Sequence[cast.Place]) -> tuple[str, str] | None:
    """7일 동안 오른 (내 별명, 만큼). 내가 없거나, 기록이 없거나, 오르지 않았으면 비운다."""
    mine = cast.index_of(line, ctx.me)
    if mine is None:
        return None
    before = await people.progress_on(
        ctx.deps.session_factory,
        line[mine].player,
        datetime.now(KST).date() - timedelta(days=7),
    )
    gain = line[mine].value - before if before is not None else 0
    if gain < 0.01:
        return None
    me = line[mine].player
    return Canvas(1, 1).printable(me.owner) or me.nickname, format_gap(gain)
