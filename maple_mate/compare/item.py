"""카드에 나온 사람들의 아이템 (#118, #290). 부위 하나를 사람마다 한 줄로 보고, 버튼으로 넘기거나 메뉴로 고른다.

비교할 사람은 버튼에 담겨 있어 누가 눌러도 같고, 거기에 없는 사람이 누르면 그 사람의 줄을 맨 아래에 더한다.
누를 때마다 아직 이 서버의 참여자인지 다시 본다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import NamedTuple

import discord

from ..bot import texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_compare_card import Gear, Wearer, render_items
from ..bot.names import safe_name
from ..character.item import ItemSlotView
from ..character.motion import pose_image
from ..metrics import service as metrics
from ..nexon.client import NexonClient
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm, realm_of
from . import data, ids
from .context import Context, Notice, Player, Screen
from .fields import FIELDS

_FIRST, _PICK = "weapon", "pick"
_OLD = {"main": _FIRST}  # 이미 올라간 카드의 부위
# custom_id 와 메뉴의 값 → 부위. 넘기는 차례다. `pick` 은 메뉴에서 고른 값을 읽으라는 뜻이다.
SLOTS: dict[str, str] = {
    _FIRST: "무기",
    "sub": "보조무기",
    "emblem": "엠블렘",
    "hat": "모자",
    "top": "상의",
    "bottom": "하의",
    "shoes": "신발",
    "gloves": "장갑",
    "cape": "망토",
    "shoulder": "어깨장식",
    "face": "얼굴장식",
    "eye": "눈장식",
    "earring": "귀고리",
    "belt": "벨트",
    "pendant1": "펜던트",
    "pendant2": "펜던트2",
    "ring1": "반지1",
    "ring2": "반지2",
    "ring3": "반지3",
    "ring4": "반지4",
    "pocket": "포켓 아이템",
    "badge": "뱃지",
    "medal": "훈장",
    "heart": "기계 심장",
}


class Asked(NamedTuple):
    """`아이템` 과 `자세히` 의 버튼에 담긴 것."""

    screen: str  # 돌아갈 화면. `compare` 나 `pair`. 소식에서 열었으면 `news`
    field: str
    world: Realm | None
    users: list[int]
    slot: str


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
        _FIRST,
    )
    return discord.ui.Button(label=texts.COMPARE_ITEM, custom_id=custom_id, row=0)


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:item:<화면>:<분야>:<월드>:<ID들>:<부위>`"""
    if values[4:] == [_PICK]:
        values = values[:4] + (ctx.interaction.data.get("values") or [_FIRST])
    asked = read(values)
    if asked is None:
        return None
    players = players_of(ctx, asked.world, asked.users)
    if not players:
        return None
    ctx.interaction.extras["retry"] = ids.item_id(*asked)
    guest = guest_of(ctx, asked.world, asked.users)
    ctx = only(ctx, asked, players)
    try:
        loaded = await data.load(ctx, "item", SPEC_PER, guest=guest)
    except data.Nothing as exc:
        return replace(exc.notice, buttons=[_back(asked)])
    return await build(ctx, asked, loaded)


async def build(ctx: Context, asked: Asked, loaded: data.Loaded) -> Screen:
    """받은 값으로 그린 줄 화면. 줄의 차례는 `loaded.values` 의 차례다."""
    screen, field, world, users, slot = asked

    def at(slot: str) -> str:
        return ids.item_id(screen, field, world, users, slot)

    detail = discord.ui.Button(
        label=texts.COMPARE_ITEM_DETAIL, custom_id=ids.info_id(*asked), row=1
    )
    ctx = replace(ctx, stale=loaded.stale)
    shown, worn = list(loaded.values), list(loaded.values.values())
    return Screen(
        await _draw(ctx, slot, shown, worn),
        cast=shown,
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
        notes=[*_notes(slot, shown, worn), *not_best(shown, worn)],
        buttons=[_menu(at(_PICK), slot), *_turns(at, slot, worn), detail, _back(asked)],
        counted=metrics.Item.ITEM_VIEW,
    )


def _back(asked: Asked) -> discord.ui.Button:
    """들어온 카드로. 소식에서 열었으면 들어온 카드가 없어 그 월드의 비교를 연다."""
    if asked.screen == "pair":
        custom_id = ids.pair_id(asked.field, asked.world, asked.users)
    else:
        custom_id = ids.compare_id(asked.field, asked.world)
    news = asked.screen == "news"
    label = texts.NEWS_COMPARE if news else texts.COMPARE_RANK_BACK
    return discord.ui.Button(label=label, custom_id=custom_id, row=1)


def read(values: list[str]) -> Asked | None:
    """[화면, 분야, 월드, ID들, 부위] → 값. 모르는 값이 있으면 None."""
    if len(values) != 5:
        return None
    screen, *spot, packed, slot = values
    spot, users = ids.read_spot(spot), ids.unpack_users(packed)
    slot = _OLD.get(slot, slot)
    if (
        screen not in ("compare", "pair", "news")
        or spot is None
        or users is None
        or len(users) != len(set(users))
        or (screen == "pair" and len(users) != 2)
        or slot not in SLOTS
    ):
        return None
    return Asked(screen, *spot, users, slot)


def only(ctx: Context, asked: Asked, players: Sequence[Player]) -> Context:
    """이 사람들만 받는다. 월드를 나누지 않는 분야면 월드 표시도 없다."""
    realm = asked.world or Realm.MAIN
    return replace(ctx, field=asked.field, world=realm, people={realm: players})


def players_of(ctx: Context, world: Realm | None, users: list[int]) -> list[Player]:
    """이 사람들 가운데 지금 참여자인 사람. world 가 None 이면 본서버, 없으면 챌린저스 캐릭터."""
    worlds = [Realm.CHALLENGERS, Realm.MAIN] if world is None else [world]
    found = {p.discord_user_id: p for w in worlds for p in ctx.people[w]}
    return [found[user] for user in users if user in found]


def guest_of(ctx: Context, world: Realm | None, users: list[int]) -> Player | None:
    """버튼에 담긴 사람이 아니면 맨 아래에 더할 나."""
    mine = [] if ctx.me in users else players_of(ctx, world, [ctx.me])
    return mine[0] if mine else None


def _menu(custom_id: str, now: str) -> discord.ui.Select:
    """부위 이름만 적는다. 친구들의 별이나 등급은 넣지 않는다(소유자 결정)."""
    return discord.ui.Select(
        custom_id=custom_id,
        placeholder=texts.COMPARE_ITEM_PICK,
        options=[
            discord.SelectOption(label=name, value=key, default=key == now)
            for key, name in SLOTS.items()
        ],
    )


def _turns(
    at: Callable[[str], str], now: str, worn: Sequence[data.Worn]
) -> list[discord.ui.Button]:
    """`이전` 과 `다음`. 아무도 끼지 않은 부위는 건너뛰고, 둘이 같은 부위를 가리키면 `다음` 만 둔다."""
    keys = list(SLOTS)
    start = keys.index(now)
    around = keys[start + 1 :] + keys[:start]
    seen = [key for key in around if any(SLOTS[key] in one.slots for one in worn)]
    grey, blue = discord.ButtonStyle.secondary, discord.ButtonStyle.primary
    turns = [(texts.COMPARE_RANK_PREVIOUS, seen[-1], grey)] if len(seen) > 1 else []
    turns += [(texts.COMPARE_RANK_NEXT, seen[0], blue)] if seen else []
    return [
        discord.ui.Button(label=label, custom_id=at(key), style=style, row=1)
        for label, key, style in turns
    ]


def _notes(
    slot: str, players: Sequence[Player], worn: Sequence[data.Worn]
) -> list[str]:
    """직업을 몰라 뺀 값의 이유."""
    names, left_out = [], set()
    for player, one in zip(players, worn, strict=True):
        item = one.slots.get(SLOTS[slot])
        if item is None or item.summary.knows_job:
            continue
        detail = item.summary.detail
        lost = {"추옵"} if detail.flame.parts else set()
        lost |= {"잠재 합"} if detail.potential or detail.additional else set()
        if lost:
            names.append(player.owner)
            left_out |= lost
    if not names:
        return []
    what = {1: f"{min(left_out)}을", 2: "추옵과 잠재 합을"}[len(left_out)]
    return [texts.COMPARE_ITEM_NO_JOB.format(who=who(names), what=what)]


def not_best(players: Sequence[Player], worn: Sequence[data.Worn]) -> list[str]:
    """전투력을 계산한 세팅이 아닌 사람. 챌린저스는 늘 지금 낀 장비라 적지 않는다."""
    names = [
        player.owner
        for player, one in zip(players, worn, strict=True)
        if not one.best and realm_of(player.world) is Realm.MAIN
    ]
    return [texts.COMPARE_ITEM_NOW.format(who=who(names))] if names else []


def who(names: Sequence[str]) -> str:
    """`도윤 님`, `도윤 님 외 1명`"""
    others = f" 외 {len(names) - 1}명" if len(names) > 1 else ""
    return f"{safe_name(names[0])} 님{others}"


def part(slot: str) -> str:
    """글에 쓰는 부위 이름. 반지와 펜던트는 번호를 뗀다."""
    return slot.rstrip("0123456789")


async def _draw(
    ctx: Context, slot: str, players: Sequence[Player], worn: Sequence[data.Worn]
) -> bytes:
    people = await asyncio.gather(
        *(
            _wearer(ctx, player, one, slot)
            for player, one in zip(players, worn, strict=True)
        )
    )
    return await asyncio.to_thread(render_items, SLOTS[slot], people, **ctx.marks)


async def _wearer(ctx: Context, player: Player, worn: data.Worn, slot: str) -> Wearer:
    face, person = await asyncio.gather(
        _face(ctx, player), wearer(ctx, player, worn, slot)
    )
    return replace(person, image=face)


async def wearer(ctx: Context, player: Player, worn: data.Worn, slot: str) -> Wearer:
    """캐릭터 그림을 뺀 한 사람."""
    gear = await _gear(ctx.deps.nexon, worn.slots.get(SLOTS[slot]))
    top = worn.slots.get(SLOTS["top"])
    overall = slot == "bottom" and top is not None and top.part == "한벌옷"
    return Wearer(
        player.nickname,
        player.owner,
        None,
        gear,
        mine=player.discord_user_id == ctx.me,
        empty=texts.CARD_OVERALL if overall else texts.CARD_NOT_WORN,
    )


async def _face(ctx: Context, player: Player) -> bytes | None:
    url = await data.image_url(ctx.deps, player)
    return await data.picture(pose_image(ctx.deps.nexon, url, "A00", "E02"), None)


async def _gear(nexon: NexonClient, item: ItemSlotView | None) -> Gear | None:
    if item is None:
        return None
    summary = item.summary
    return Gear(
        item.item_name,
        await data.picture(_icon(nexon, item.icon_url), None),
        int(item.starforce or 0),
        item.potential and item.potential.grade,
        item.additional_potential and item.additional_potential.grade,
        summary.potential,
        tuple(filter(None, (summary.flame, summary.scroll))),
        summary.ring_level,
    )


async def _icon(nexon: NexonClient, url: str | None) -> bytes | None:
    if not url:
        return None
    try:
        return await nexon.fetch_image(url)
    except NexonAPIError:
        return None
