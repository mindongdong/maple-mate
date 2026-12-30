"""아이템 자세히 (#291). 부위 하나를 친구 한 명과 나, 두 칸으로 펼쳐 본다. 누른 사람만 본다.

줄 화면의 `자세히` 는 새 메시지로 열고, 그 안에서 친구를 넘기면 그 메시지가 바뀐다(`commands.handle_component`).
값은 줄 화면이 받아 둔 것을 쓴다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import discord

from ..bot import texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_detail_card import render_item_detail
from ..character.item_summary import Detail
from ..registration.realm import Realm, realm_of
from . import data, ids, item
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
    return Screen(
        await _draw(ctx, asked.slot, shown, worn),
        cast=shown,
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
        notes=_notes(shown, worn),
        buttons=_turns(asked, around[1:]),
    )


def _turns(asked: item.Asked, others: Sequence[int]) -> list[discord.ui.Button]:
    """`이전 친구` 와 `다음 친구`. 둘이 같은 친구를 가리키면 `다음 친구` 만 둔다."""
    turns = [(texts.COMPARE_FRIEND_PREVIOUS, others[-1])] if len(others) > 1 else []
    turns += [(texts.COMPARE_FRIEND_NEXT, others[0])] if others else []
    return [
        discord.ui.Button(label=label, custom_id=ids.info_id(*asked, turn), row=1)
        for label, turn in turns
    ]


def _notes(players: Sequence[Player], worn: Sequence[data.Worn]) -> list[str]:
    """전투력을 계산한 세팅이 아닌 사람. 챌린저스는 늘 지금 낀 장비라 적지 않는다."""
    names = [
        player.owner
        for player, one in zip(players, worn, strict=True)
        if not one.best and realm_of(player.world) is Realm.MAIN
    ]
    return [texts.COMPARE_ITEM_NOW.format(who=item.who(names))] if names else []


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
    return await asyncio.to_thread(
        render_item_detail, item.SLOTS[slot], cells, **ctx.marks
    )
