"""전체 순위 (#115). 첫 쪽은 1~3위의 시상대와 4위부터의 작은 칸, 둘째 쪽부터는 목록이다."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import discord

from ..bot import texts
from ..bot.cooldowns import SPEC_PER
from ..bot.podium_card import Stand, render_podium
from ..bot.rank_card import RankCell, render_rank_page
from ..character.motion import FRAME_MS, pose_image, walk_frames
from ..character.service import format_eok
from ..news.messages import level_label
from ..registration.realm import Realm
from . import cast, data, ids
from .context import Context, Notice, Screen
from .fields import FIELDS, enter, luck, power

SIZE = 10  # 한 쪽의 인원이자 버튼이 나오는 인원

# 순위가 있는 분야 → 값을 적는 법
_LABELS = {
    "power": lambda power: format_eok(power.value),
    "level": lambda level: level_label(level.entry),
    "luck": lambda got: luck.label(got.value),
}
# 레벨은 1위와의 비율이 모두 1에 가까워 순위로 단상 높이를 정한다.
_LEVEL_HEIGHTS = {1: 1.0, 2: 0.65, 3: 0.35}


def button(ctx: Context) -> discord.ui.Button | None:
    if not _has_ranking(ctx):
        return None
    return discord.ui.Button(
        label=texts.COMPARE_RANK,
        custom_id=ids.rank_id(ctx.field, _world(ctx), 0),
        row=1,
    )


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:rank:<분야>:<월드>:<쪽>`"""
    found = ids.read_rank(values)
    if found is None:
        return None
    field, world, page = found
    ctx = enter(replace(ctx, world=world or ctx.world), field)
    if not _has_ranking(ctx):  # 버튼이 나온 뒤에 인원이 줄었다
        return None
    if field == luck.KEY:
        loaded = await luck.load(ctx)
        if isinstance(loaded, Notice):  # 버튼이 나온 뒤에 모두의 기록이 7일을 넘겼다
            return replace(loaded, buttons=[_back(ctx)])
    else:
        loaded = await data.load(ctx, field, SPEC_PER)
    places = cast.rank({p: got.value for p, got in loaded.values.items()})
    page = page_of(len(places), cast.index_of(places, ctx.me), page)
    shown = places[(page - 1) * SIZE : page * SIZE]
    if field == luck.KEY:
        loaded = await data.with_images(ctx, loaded, [p.player for p in shown])
    if page == 1:
        picture = await _draw_first(ctx, loaded, shown)
    else:
        picture = await asyncio.to_thread(
            render_rank_page,
            texts.COMPARE_RANK_TITLE.format(field=FIELDS[field].LABEL),
            len(places),
            await _cells(ctx, loaded, shown),
            badge=ctx.badge,
        )
    return Screen(
        picture,
        cast=(),
        missing=loaded.missing,
        as_of=loaded.as_of,
        buttons=_buttons(ctx, page, last=page * SIZE >= len(places)),
    )


def page_of(count: int, mine: int | None, page: int) -> int:
    """열 쪽. page 0 은 내가 있는 쪽이고, 순위에 없으면 첫 쪽이다. mine = 내 자리(0부터)."""
    if page == 0:
        return 1 if mine is None else mine // SIZE + 1
    return min(page, -(-count // SIZE))


def _has_ranking(ctx: Context) -> bool:
    return ctx.field in _LABELS and len(ctx.players) >= SIZE


def _buttons(ctx: Context, page: int, *, last: bool) -> list[discord.ui.Button]:
    made = []
    if page > 1:
        to = ids.rank_id(ctx.field, _world(ctx), page - 1)
        made.append((texts.COMPARE_RANK_PREVIOUS, to))
    if not last:
        to = ids.rank_id(ctx.field, _world(ctx), page + 1)
        made.append((texts.COMPARE_RANK_NEXT, to))
    turns = [discord.ui.Button(label=label, custom_id=to) for label, to in made]
    return [*turns, _back(ctx)]


def _back(ctx: Context) -> discord.ui.Button:
    custom_id = ids.compare_id(ctx.field, _world(ctx))
    return discord.ui.Button(label=texts.COMPARE_RANK_BACK, custom_id=custom_id)


def _world(ctx: Context) -> Realm | None:
    """버튼에 담을 월드. 나누지 않는 분야면 None."""
    return ctx.world if FIELDS[ctx.field].WORLDS else None


async def _draw_first(
    ctx: Context, loaded: data.Loaded, places: Sequence[cast.Place]
) -> bytes:
    podium = cast.podium(places)
    walks, cells = await asyncio.gather(
        asyncio.gather(
            *(
                data.picture(
                    walk_frames(
                        ctx.deps.nexon,
                        loaded.values[p.player].image_url,
                        power._emotion(p, podium),
                    ),
                    [],
                )
                for p in podium
            )
        ),
        _cells(ctx, loaded, places[3:]),
    )
    stands = [
        Stand(
            place.player.nickname,
            _owner(ctx, place, loaded),
            _LABELS[ctx.field](loaded.values[place.player]),
            ratio=_height(ctx, place, places[0]),
            rank=place.rank,
            tied=place.tied,
            accent=place.rank == 1,
            mine=place.player.discord_user_id == ctx.me,
            frames=frames,
        )
        for place, frames in zip(podium, walks, strict=True)
    ]
    return await asyncio.to_thread(
        render_podium, stands, cells=cells, badge=ctx.badge, frame_ms=FRAME_MS
    )


def _owner(ctx: Context, place: cast.Place, loaded: data.Loaded) -> str:
    if ctx.field == luck.KEY:
        return luck.owner(place.player, loaded.values)
    return place.player.owner


def _height(ctx: Context, place: cast.Place, first: cast.Place) -> float:
    """단상 높이의 비율."""
    if ctx.field == "level":
        return _LEVEL_HEIGHTS[place.rank]
    if ctx.field == luck.KEY:
        return place.value / 100
    return place.value / (first.value or 1)


async def _cells(
    ctx: Context, loaded: data.Loaded, places: Sequence[cast.Place]
) -> list[RankCell]:
    faces = await asyncio.gather(
        *(
            data.picture(
                pose_image(
                    ctx.deps.nexon, loaded.values[p.player].image_url, "A00", "E02"
                ),
                None,
            )
            for p in places
        )
    )
    return [
        RankCell(
            place.rank,
            place.player.nickname,
            _LABELS[ctx.field](loaded.values[place.player]),
            face,
            tied=place.tied,
            accent=place.rank == 1,
            mine=place.player.discord_user_id == ctx.me,
        )
        for place, face in zip(places, faces, strict=True)
    ]
