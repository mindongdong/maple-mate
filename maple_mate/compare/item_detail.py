"""아이템 자세히 (#291). 부위 하나를 친구 한 명과 나, 두 칸으로 펼쳐 본다. 누른 사람만 본다.

줄 화면의 `자세히` 는 새 메시지로 열고, 그 안에서 친구를 넘기면 그 메시지가 바뀐다(`commands.handle_component`).
값은 줄 화면이 받아 둔 것을 쓴다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import discord

from ..bot import drawing, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_detail_card import render_item_detail
from ..character.item_summary import Detail
from ..registration.realm import realm_of
from ..share import button as share
from . import brag, data, ids, item
from .context import Context, Notice, Player, Screen


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:info:<화면>:<분야>:<월드>:<ID들>:<부위>[:<차례>]`"""
    asked, turn = item.read(values[:5]), "".join(values[5:]) or "0"
    if asked is None or not item.players_of(ctx, asked.world, asked.users):
        return None
    others = [user for user in asked.users if user != ctx.me]
    if turn not in map(str, range(max(1, len(others)))):
        return None
    friends = item.players_of(ctx, asked.world, others)
    mine = item.players_of(ctx, asked.world, [ctx.me])
    ctx = item.only(ctx, asked, [*friends, *mine])
    try:
        loaded = await data.load(ctx, "item", SPEC_PER, without_me=True)
    except data.Nothing as exc:
        return exc.notice
    ctx = replace(ctx, stale=loaded.stale)
    ready = {
        others.index(friend.discord_user_id): friend
        for friend in friends
        if friend in loaded.values
    }
    # 누른 차례의 친구부터 한 바퀴. 값이 없는 친구는 건너뛴다.
    around = sorted(ready, key=lambda n: (n - int(turn)) % len(others))
    shown = [ready[n] for n in around[:1]] + [p for p in mine if p in loaded.values]
    worn = [loaded.values[player] for player in shown]
    offer = brag.button(ctx, asked.slot, mine, loaded, primary=True)
    link = None
    if brag.has(asked.slot, mine, loaded):
        world = realm_of(mine[0].world)
        link = share.button(ctx, ids.share_brag_id(world, asked.slot))
    first = [*_next(asked, around[1:]), *([offer] if offer else [])]
    for button in first:  # `링크로 공유하기` 는 둘째 줄에 혼자 선다
        button.row = 0
    return Screen(
        await _draw(ctx, asked.slot, shown, worn),
        cast=shown,
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
        notes=[*([texts.BRAG_BEFORE] if offer else []), *item.not_best(shown, worn)],
        buttons=[*first, *([link] if link else [])],
    )


def _next(asked: item.Asked, others: Sequence[int]) -> list[discord.ui.Button]:
    """`다음 친구`. 누를 때마다 한 명씩 넘어가 한 바퀴 돈다. 넘길 친구가 없으면 없다."""
    return [
        discord.ui.Button(
            label=texts.COMPARE_FRIEND_NEXT,
            custom_id=ids.info_id(*asked, turn),
            row=1,
        )
        for turn in others[:1]
    ]


async def _draw(
    ctx: Context, slot: str, players: Sequence[Player], worn: Sequence[data.Worn]
) -> bytes:
    people = await asyncio.gather(
        *(
            item.wearer(ctx, player, one, slot)
            for player, one in zip(players, worn, strict=True)
        )
    )
    found = [one.slots.get(item.SLOTS[slot]) for one in worn]
    details = [gear.summary.detail if gear else Detail() for gear in found]
    cells = list(zip(people, details, strict=True))
    return await drawing.draw(render_item_detail, item.SLOTS[slot], cells, **ctx.marks)
