"""전체 순위 (#115). 첫 쪽은 1~3위의 시상대와 4위부터의 작은 칸, 둘째 쪽부터는 목록이다."""

from __future__ import annotations

from dataclasses import replace

import discord

from ..bot import drawing, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.rank_card import render_rank_page
from ..registration.realm import Realm
from . import cast, data, ids
from .cast import RANKING
from .context import Context, Screen
from .fields import FIELDS, enter, luck, power


def button(ctx: Context) -> discord.ui.Button | None:
    if not _has_ranking(ctx):
        return None
    return discord.ui.Button(
        label=texts.COMPARE_RANK,
        custom_id=ids.rank_id(ctx.field, _world(ctx), 0),
        row=1,
    )


async def show(ctx: Context, values: list[str]) -> Screen | None:
    """`mm:rank:<분야>:<월드>:<쪽>`"""
    found = ids.read_rank(values)
    if found is None:
        return None
    field, world, page = found
    ctx = enter(replace(ctx, world=world or ctx.world), field)
    if field == luck.KEY:
        luck.check(ctx)
    if not _has_ranking(ctx):  # 버튼이 나온 뒤에 인원이 줄었다
        return None
    if field == luck.KEY:
        loaded = await luck.load(ctx)
    else:
        loaded = await data.load(ctx, field, SPEC_PER)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: got.value for p, got in loaded.values.items()})
    page = page_of(len(places), cast.index_of(places, ctx.me), page)
    shown = places[(page - 1) * RANKING : page * RANKING]
    if field == luck.KEY:
        loaded = await data.with_images(ctx, loaded, [p.player for p in shown])
    kind = FIELDS[field]
    sub = listed = cell = None
    if field == luck.KEY:
        sub, listed, cell = luck.sub, luck.listed, luck.cell
    title = texts.COMPARE_RANK_TITLE.format(field=kind.LABEL)
    if page == 1:
        picture = await power.draw(
            ctx,
            loaded.values,
            cast.podium(shown),
            shown[3:],
            title=title,
            label=kind.label,
            behind=kind.behind,
            lead=kind.lead,
            sub=sub,
            cell=cell,
            count=len(places),
        )
    else:
        picture = await drawing.draw(
            render_rank_page,
            title,
            len(places),
            await power.draw_cells(ctx, loaded.values, shown, kind.label, sub=listed),
            **ctx.marks,
        )
    return Screen(
        picture,
        cast=(),
        missing=loaded.missing,
        as_of=loaded.as_of,
        percent=loaded.percent,
        outage=loaded.outage,
        buttons=_buttons(ctx, page, last=page * RANKING >= len(places)),
    )


def page_of(count: int, mine: int | None, page: int) -> int:
    """열 쪽. page 0 은 내가 있는 쪽이고, 순위에 없으면 첫 쪽이다. mine = 내 자리(0부터)."""
    if page == 0:
        return 1 if mine is None else mine // RANKING + 1
    return min(page, -(-count // RANKING))


def _has_ranking(ctx: Context) -> bool:
    return len(ctx.players) >= RANKING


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
    return discord.ui.Button(label=texts.BACK, custom_id=custom_id)


def _world(ctx: Context) -> Realm | None:
    """버튼에 담을 월드. 나누지 않는 분야면 None."""
    return ctx.world if FIELDS[ctx.field].WORLDS else None
