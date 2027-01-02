"""전투력 분야 — 누가 불러도 1·2·3위가 선 시상대와 그 밑의 얼굴 칸."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from ...bot import drawing, texts
from ...bot.canvas import Canvas
from ...bot.cooldowns import SPEC_PER
from ...bot.podium_card import Stand, render_podium
from ...bot.rank_card import RankCell
from ...character.motion import FRAME_MS, pose_image, walk_frames
from ...character.service import (
    format_eok,
    format_power_behind,
    format_power_lead,
)
from .. import cast, data, solo
from ..context import Context, Player, Screen
from . import level

KEY = "power"
LABEL = "전투력"
READY = True
WORLDS = True


def label(power: data.Power) -> str:
    return format_eok(power.value)


behind = format_power_behind


def lead(ahead: cast.Place, other: cast.Place) -> tuple[str, str]:
    """`+2637만` 과 `서준 님이 7% 높아요`."""
    gap = format_power_lead(ahead.value, other.value)
    if ahead.value == other.value:
        return gap, ""
    percent = round((ahead.value / other.value - 1) * 100) if other.value else 0
    more = texts.PAIR_POWER.format(percent=percent) if percent else texts.PAIR_AHEAD
    return gap, more


async def build(ctx: Context) -> Screen:
    loaded = await data.load(ctx, KEY, SPEC_PER)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: power.value for p, power in loaded.values.items()})
    if ctx.only:
        stands, cells = cast.pair(places, ctx.only), []
    else:
        stands = cast.podium(places)
        cells = cast.below(places, ctx.me, len(ctx.players))
    if len(stands) == 1:
        [only] = stands
        power = loaded.values[only.player]
        picture = await solo.draw(
            ctx,
            only.player,
            power.image_url,
            label(power),
            title=LABEL,
            detail=level.label(power) if power.entry else "",
        )
    else:
        picture = await draw(
            ctx,
            loaded.values,
            stands,
            cells,
            title=LABEL,
            label=label,
            behind=behind,
            lead=lead,
        )
    mine = [p for p in cells if p.player.discord_user_id == ctx.me]
    return Screen(
        picture,
        cast=[p.player for p in (*stands, *mine)],
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
    )


async def draw(
    ctx: Context,
    values: Mapping[Player, Any],
    stands: Sequence[cast.Place],
    cells: Sequence[cast.Place],
    *,
    title: str,
    label: Callable[[Any], str],
    behind: Callable[[Any, Any], str],
    lead: Callable[[cast.Place, cast.Place], tuple[str, str]],
    sub: Callable[[Any], str] | None = None,
    cell: Callable[[Any], str] | None = None,
    count: int = 0,
) -> bytes:
    """stands 를 왼쪽부터 단상에, cells 를 그 밑에 세운다. 어느 분야든 이 카드를 쓴다.

    label 은 값을 적는 법이다. 셋이 서면 1위가 아닌 사람의 단상에 behind(1위 값, 이 사람 값)를, 둘이 서면
    가운데에 lead(앞선 사람, 다른 사람)의 (차이, 앞선 이름에 이어 적을 말)를 놓는다. sub 는 차이 대신 모두의
    단상에 적는 글, cell 은 밑의 칸에서 값 아래에 적는 글, count 는 제목 옆의 인원수다.
    """
    nexon = ctx.deps.nexon
    walks, faces = await asyncio.gather(
        asyncio.gather(
            *(
                data.picture(
                    walk_frames(nexon, values[p.player].image_url, emotion(p, stands)),
                    [],
                )
                for p in stands
            )
        ),
        draw_cells(ctx, values, cells, label, sub=cell),
    )
    people, between = standing(
        values, stands, walks, label=label, behind=behind, lead=lead, sub=sub
    )
    return await drawing.draw(
        render_podium,
        people,
        title=title,
        cells=faces,
        count=count,
        frame_ms=FRAME_MS,
        motion=ctx.deps.config.card_motion,
        **between,
        **ctx.marks,
    )


def standing(
    values: Mapping[Player, Any],
    stands: Sequence[cast.Place],
    walks: Sequence[Sequence[bytes]],
    *,
    label: Callable[[Any], str],
    behind: Callable[[Any, Any], str],
    lead: Callable[[cast.Place, cast.Place], tuple[str, str]],
    sub: Callable[[Any], str] | None = None,
) -> tuple[list[Stand], dict]:
    """단상에 설 사람들과, 둘이 설 때 가운데에 적는 차이(`render_podium` 의 gap, gap_note). 인자는 `draw` 와 같다."""
    first = min(stands, key=lambda place: place.rank)

    def under(place: cast.Place) -> str:
        """단상의 값 아래 줄."""
        if sub:
            return sub(values[place.player])
        if len(stands) != 3 or place.rank == first.rank:
            return ""
        return behind(first.value, place.value)

    gap, note = lead(stands[1], stands[0]) if len(stands) == 2 else ("", "")
    ahead = stands[-1].player
    owner = Canvas(1, 1).printable(ahead.owner) or ahead.nickname

    people = [
        Stand(
            place.player.nickname,
            place.player.owner,
            label(values[place.player]),
            rank=place.rank,
            sub=under(place),
            place=texts.PAIR_PLACE.format(rank=place.written),
            frames=frames,
        )
        for place, frames in zip(stands, walks, strict=True)
    ]
    return people, {"gap": gap, "gap_note": (owner, note)}


async def draw_cells(
    ctx: Context,
    values: Mapping[Player, Any],
    places: Sequence[cast.Place],
    label: Callable[[Any], str],
    sub: Callable[[Any], str] | None = None,
) -> list[RankCell]:
    """순위 얼굴 칸에 넣을 사람들. cell 은 좁은 칸에만 다르게 적을 글과 그것이 넘칠 때의 짧은 글,
    sub 는 넓은 칸의 값 아래에 적는 글이다.
    """
    faces = await asyncio.gather(
        *(
            data.picture(
                pose_image(ctx.deps.nexon, values[p.player].image_url, "A00", "E02"),
                None,
            )
            for p in places
        )
    )
    cells = []
    for place, face in zip(places, faces, strict=True):
        got = values[place.player]
        cells.append(
            RankCell(
                place.rank,
                place.player.nickname,
                place.player.owner,
                label(got),
                face,
                sub=sub(got) if sub else "",
            )
        )
    return cells


def emotion(place: cast.Place, stands: Sequence[cast.Place]) -> str:
    """걷는 표정(`DESIGN.md` 자세와 표정). 둘이면 앞선 사람과 다른 사람만 가른다."""
    if len(stands) == 2:
        return "E09" if place.rank == min(p.rank for p in stands) else "E02"
    return {1: "E09", 2: "E01"}.get(place.rank, "E02")
