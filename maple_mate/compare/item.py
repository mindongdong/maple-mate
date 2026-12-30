"""카드에 나온 사람들의 아이템 (#118). 무기·보조무기·엠블렘을 먼저 보여 주고, 다른 부위는 메뉴로 고른다.

비교할 사람은 버튼에 담겨 있어 누가 눌러도 같다. 누를 때마다 아직 이 서버의 참여자인지 다시 본다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace

import discord

from ..bot import texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_compare_card import Gear, Wearer, render_items
from ..character.item import ItemSlotView
from ..character.motion import pose_image
from ..nexon.client import NexonClient
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm
from . import data, ids
from .context import Context, Notice, Player, Screen
from .fields import FIELDS

_MAIN, _PICK = "main", "pick"
# custom_id 와 메뉴의 값 → 보여 줄 부위. `pick` 은 메뉴에서 고른 값을 읽으라는 뜻이다.
SLOTS: dict[str, tuple[str, ...]] = {
    _MAIN: ("무기", "보조무기", "엠블렘"),
    "hat": ("모자",),
    "face": ("얼굴장식",),
    "eye": ("눈장식",),
    "earring": ("귀고리",),
    "top": ("상의",),
    "bottom": ("하의",),
    "shoes": ("신발",),
    "gloves": ("장갑",),
    "cape": ("망토",),
    "belt": ("벨트",),
    "shoulder": ("어깨장식",),
    "pendant1": ("펜던트",),
    "pendant2": ("펜던트2",),
    "ring1": ("반지1",),
    "ring2": ("반지2",),
    "ring3": ("반지3",),
    "ring4": ("반지4",),
    "medal": ("훈장",),
    "badge": ("뱃지",),
    "pocket": ("포켓 아이템",),
    "heart": ("기계 심장",),
}


def button(ctx: Context, screen: Screen | Notice) -> discord.ui.Button | None:
    """비교할 사람은 `screen.cast` 다."""
    users = [p.discord_user_id for p in screen.cast]
    # 둘이 선 카드에서 한 명의 값이 없어도, 돌아가려면 두 사람이 다 있어야 한다.
    users += [user for user in ctx.only if user not in users]
    if not users:
        return None
    custom_id = ids.item_id(
        "pair" if ctx.only else "compare",
        ctx.field,
        ctx.world if FIELDS[ctx.field].WORLDS else None,
        users,
        _MAIN,
    )
    return discord.ui.Button(label=texts.COMPARE_ITEM, custom_id=custom_id, row=0)


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:item:<화면>:<분야>:<월드>:<ID들>:<부위>`"""
    if len(values) != 5:
        return None
    screen, *spot, packed, slot = values
    spot, users = ids.read_spot(spot), ids.unpack_users(packed)
    if slot == _PICK:
        [slot] = ctx.interaction.data.get("values") or [_MAIN]
    if (
        screen not in ("compare", "pair")
        or spot is None
        or users is None
        or len(users) != len(set(users))
        or (screen == "pair" and len(users) != 2)
        or slot not in SLOTS
    ):
        return None
    field, world = spot
    players = _players(ctx, world, users)
    if not players:
        return None
    ctx.interaction.extras["retry"] = ids.item_id(screen, field, world, users, slot)
    # 이 사람들만 받는다. 월드를 나누지 않는 분야면 월드 표시도 없다.
    realm = world or Realm.MAIN
    ctx = replace(ctx, field=field, world=realm, people={realm: players})
    if screen == "pair":
        back = ids.pair_id(field, world, users)
    else:
        back = ids.compare_id(field, world)
    go_back = discord.ui.Button(label=texts.COMPARE_RANK_BACK, custom_id=back)
    try:
        loaded = await data.load(ctx, "item", SPEC_PER)
    except data.Nothing as exc:
        return replace(exc.notice, buttons=[go_back])
    ctx = replace(ctx, stale=loaded.stale)
    shown = [p for p in players if p in loaded.values]
    return Screen(
        await _draw(ctx, loaded, shown, SLOTS[slot]),
        cast=shown,
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
        buttons=[
            _menu(ids.item_id(screen, field, world, users, _PICK), slot),
            go_back,
        ],
    )


def _players(ctx: Context, world: Realm | None, users: list[int]) -> list[Player]:
    """이 사람들 가운데 지금 참여자인 사람. world 가 None 이면 본서버, 없으면 챌린저스 캐릭터."""
    worlds = [Realm.CHALLENGERS, Realm.MAIN] if world is None else [world]
    found = {p.discord_user_id: p for w in worlds for p in ctx.people[w]}
    return [found[user] for user in users if user in found]


def _menu(custom_id: str, now: str) -> discord.ui.Select:
    """고른 부위는 메뉴에 남는다."""
    return discord.ui.Select(
        custom_id=custom_id,
        placeholder=texts.COMPARE_ITEM_PICK,
        options=[
            discord.SelectOption(
                label=texts.COMPARE_ITEM_MAIN if key == _MAIN else slots[0],
                value=key,
                default=key == now != _MAIN,
            )
            for key, slots in SLOTS.items()
        ],
    )


async def _draw(
    ctx: Context,
    loaded: data.Loaded,
    players: Sequence[Player],
    slots: tuple[str, ...],
) -> bytes:
    people = await asyncio.gather(
        *(_wearer(ctx, player, loaded.values[player], slots) for player in players)
    )
    return await asyncio.to_thread(render_items, slots, people, badge=ctx.badge)


async def _wearer(
    ctx: Context, player: Player, worn: data.Worn, slots: tuple[str, ...]
) -> Wearer:
    nexon = ctx.deps.nexon
    face, *gears = await asyncio.gather(
        _face(ctx, player),
        *(_gear(nexon, worn.slots.get(slot)) for slot in slots),
    )
    mine = player.discord_user_id == ctx.me
    return Wearer(player.nickname, face, gears, mine)


async def _face(ctx: Context, player: Player) -> bytes | None:
    url = await data.image_url(ctx.deps, player)
    return await data.picture(pose_image(ctx.deps.nexon, url, "A00", "E02"), None)


async def _gear(nexon: NexonClient, item: ItemSlotView | None) -> Gear | None:
    if item is None:
        return None
    return Gear(
        await data.picture(_icon(nexon, item.icon_url), None),
        int(item.starforce or 0),
        item.potential and item.potential.grade,
        item.additional_potential and item.additional_potential.grade,
    )


async def _icon(nexon: NexonClient, url: str | None) -> bytes | None:
    if not url:
        return None
    try:
        return await nexon.fetch_image(url)
    except NexonAPIError:
        return None
