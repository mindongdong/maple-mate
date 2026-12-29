"""전투력 분야 — 누가 불러도 1·2·3위가 선 시상대와, 4위 아래인 나의 한 줄."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace

from ...bot.cooldowns import SPEC_PER
from ...bot.podium_card import Stand, render_podium
from ...bot.rank_card import RankCell
from ...character.motion import FRAME_MS, pose_image, walk_frames
from ...character.service import format_eok
from ...news.messages import level_label
from .. import cast, data, solo
from ..context import Context, Player, Screen

KEY = "power"
LABEL = "전투력"
READY = True
WORLDS = True


async def build(ctx: Context) -> Screen:
    loaded = await data.load(ctx, KEY, SPEC_PER)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: power.value for p, power in loaded.values.items()})
    if ctx.only:
        stands, cells = cast.pair(places, ctx.only), []
    else:
        stands, cells = cast.podium(places), cast.below(places, ctx.me)
    if len(stands) == 1:
        [only] = stands
        power = loaded.values[only.player]
        detail = level_label(power.entry) if power.entry else ""
        text = format_eok(only.value)
        picture = await solo.draw(ctx, only, power.image_url, detail, LABEL, text)
    else:
        picture = await draw(ctx, loaded.values, stands, cells)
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
    values: Mapping[Player, data.Power | data.Luck],
    stands: Sequence[cast.Place],
    cells: Sequence[cast.Place] = (),
    *,
    label: Callable[[float], str] = format_eok,
    owner: Callable[[Player], str] = lambda player: player.owner,
    top: float | None = None,
) -> bytes:
    """stands 를 왼쪽부터 단상에, cells 를 그 밑의 한 줄에 세운다.

    top 은 단상이 가장 높아지는 값이다. 비우면 이 카드에서 가장 높은 값이다.
    """
    nexon, top = ctx.deps.nexon, top or max(p.value for p in stands) or 1
    walks = asyncio.gather(
        *(
            data.picture(
                walk_frames(nexon, values[p.player].image_url, _emotion(p, stands)), []
            )
            for p in stands
        )
    )
    faces = asyncio.gather(
        *(
            data.picture(
                pose_image(nexon, values[p.player].image_url, "A00", "E02"), None
            )
            for p in cells
        )
    )
    return await asyncio.to_thread(
        render_podium,
        [
            Stand(
                place.player.nickname,
                owner(place.player),
                label(place.value),
                ratio=place.value / top,
                rank=place.rank,
                tied=place.tied,
                accent=place.rank == 1,
                mine=place.player.discord_user_id == ctx.me,
                frames=frames,
            )
            for place, frames in zip(stands, await walks, strict=True)
        ],
        cells=[
            RankCell(
                place.rank,
                place.player.nickname,
                label(place.value),
                face,
                tied=place.tied,
                accent=place.rank == 1,
                mine=place.player.discord_user_id == ctx.me,
            )
            for place, face in zip(cells, await faces, strict=True)
        ],
        badge=ctx.badge,
        frame_ms=FRAME_MS,
    )


def _emotion(place: cast.Place, stands: Sequence[cast.Place]) -> str:
    """걷는 표정(`DESIGN.md` 자세와 표정). 둘이면 앞선 사람과 다른 사람만 가른다."""
    if len(stands) == 2:
        return "E09" if place.rank == min(p.rank for p in stands) else "E02"
    return {1: "E09", 2: "E01"}.get(place.rank, "E02")
