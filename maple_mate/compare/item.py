"""카드에 나온 사람들의 아이템 (#118, #290). 부위 하나를 사람마다 한 줄로 보고, 버튼으로 넘기거나 메뉴로 고른다.

어느 분야에서 열어도 그 월드의 전투력 카드와 같은 사람이다(#401). 누가 눌러도 같고, 거기에 없는 사람이 누르면 그
사람의 줄을 맨 아래에 더한다. 누를 때마다 아직 이 서버의 참여자인지 다시 본다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import NamedTuple

import discord

from ..bot import drawing, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_compare_card import Gear, Wearer, render_items
from ..bot.names import safe_name
from ..bot.status import Missing
from ..character.item import ItemSlotView
from ..character.motion import pose_image
from ..metrics import service as metrics
from ..nexon.client import NexonClient
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm, realm_of
from . import cast, data, ids
from .context import Context, Notice, Player, Screen
from .fields import FIELDS

_FIRST, _PICK = "weapon", "pick"
_OLD = {"main": _FIRST}  # 이미 올라간 카드의 부위
# `아이템` 으로 들어온 화면.
# `open`: 버튼에는 카드를 연 사람만 있다. 누르면 전투력 카드에 설 사람을 정하고, 그 뒤로는 `top` 이다.
# `top`: 그렇게 정한 사람들. `compare`: 0.2.0 이 올린 카드에 선 사람들. `pair`: 두 사람 카드. `news`: 소식
SCREENS = ("open", "top", "compare", "pair", "news")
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

    screen: str  # `SCREENS`
    field: str
    world: Realm | None
    users: list[int]
    slot: str


def button(ctx: Context, screen: Screen | Notice) -> discord.ui.Button | None:
    """전투력과 두 사람 카드면 `screen.cast` 를 견준다. 그 밖에는 누를 때 정한다 — 카드가 전투력을 기다리지 않게."""
    users = [p.discord_user_id for p in screen.cast]
    # 둘이 선 카드에서 한 명의 값이 없어도, 돌아가려면 두 사람이 다 있어야 한다.
    users += [user for user in ctx.only if user not in users]
    if not users:
        return None
    came = "pair" if ctx.only else "top"
    if came == "top" and not (ctx.field == "power" and isinstance(screen, Screen)):
        came, users = "open", [ctx.me]
    custom_id = ids.item_id(
        came,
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
    if asked.screen == "open":
        if not _everyone(ctx, asked.world):
            return None
        ctx.interaction.extras["retry"] = ids.item_id(*asked)
        try:
            asked = await _choose(ctx, asked)
        except data.Nothing as exc:
            return replace(exc.notice, buttons=[_back(asked)])
    players = players_of(ctx, asked.world, asked.users)
    if not players:
        return None
    ctx.interaction.extras["retry"] = ids.item_id(*asked)
    guest = guest_of(ctx, asked.world, asked.users)
    absent = _without_power(ctx, asked) if asked.screen == "top" else []
    ctx = only(ctx, asked, players)
    try:
        loaded = await data.load(ctx, "item", SPEC_PER, guest=guest)
    except data.Nothing as exc:
        return replace(exc.notice, buttons=[_back(asked)])
    if any(why is Missing.UNAVAILABLE for _, why in absent):
        # 그 친구까지 다시 받아 설 사람을 다시 정한다. 네 번째가 카드를 연 사람이다.
        again = asked._replace(screen="open", users=asked.users[3:] or [ctx.me])
        ctx.interaction.extras["retry"] = ids.item_id(*again)
    loaded = replace(loaded, missing=[*loaded.missing, *absent])
    return await build(ctx, asked, loaded)


async def _choose(ctx: Context, asked: Asked) -> Asked:
    """전투력 카드에 설 사람들. 시상대의 세 명과, 거기에 없으면 카드를 연 사람이다.

    강화 운에는 월드가 없어 본서버로, 본서버에 둘이 안 되면 챌린저스로 정한다. 둘 다 안 되면 두 월드를 합친다.
    """
    crowded = (world for world in Realm if len(ctx.people[world]) > 1)
    asked = asked._replace(screen="top", world=asked.world or next(crowded, None))
    everyone = only(ctx, asked, _everyone(ctx, asked.world))
    loaded = await data.load(everyone, "power", SPEC_PER, without_me=True)
    places = cast.rank({p: power.value for p, power in loaded.values.items()})
    users = [place.player.discord_user_id for place in cast.podium(places)]
    opener = [user for user in asked.users if user not in users]
    users += [p.discord_user_id for p in players_of(ctx, asked.world, opener)]
    return asked._replace(users=users)


def _without_power(ctx: Context, asked: Asked) -> list[tuple[str, Missing]]:
    """전투력을 받지 못해 서지 못한 친구와 이유. 나는 줄이 있거나 따로 이유가 나온다."""
    absent = data.left_out(only(ctx, asked, _everyone(ctx, asked.world)), "power")
    shown = {*asked.users, ctx.me}
    return [
        (p.owner, why) for p, why in absent.items() if p.discord_user_id not in shown
    ]


def _everyone(ctx: Context, world: Realm | None) -> list[Player]:
    users = {p.discord_user_id for players in ctx.people.values() for p in players}
    return players_of(ctx, world, list(users))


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
        notes=[
            *_notes(slot, shown, worn),
            *not_best(shown, worn),
            *_converted(slot, worn),
        ],
        buttons=[_menu(at(_PICK), slot), *_turns(at, slot, worn), detail, _back(asked)],
        counted=metrics.Item.ITEM_VIEW,
    )


def _back(asked: Asked) -> discord.ui.Button:
    """들어온 카드로. 소식에서 열었으면 들어온 카드가 없어 그 월드의 비교를 연다."""
    if asked.screen == "pair":
        custom_id = ids.pair_id(asked.field, asked.world, asked.users)
    else:
        world = asked.world if FIELDS[asked.field].WORLDS else None
        custom_id = ids.compare_id(asked.field, world)
    news = asked.screen == "news"
    label = texts.NEWS_COMPARE if news else texts.BACK
    return discord.ui.Button(label=label, custom_id=custom_id, row=1)


def read(values: list[str]) -> Asked | None:
    """[화면, 분야, 월드, ID들, 부위] → 값. 모르는 값이 있으면 None."""
    if len(values) != 5:
        return None
    screen, *spot, packed, slot = values
    spot, users = ids.read_spot(spot), ids.unpack_users(packed)
    slot = _OLD.get(slot, slot)
    if (
        screen not in SCREENS
        or spot is None
        or users is None
        or len(users) != len(set(users))
        or (screen == "pair" and len(users) != 2)
        or (screen == "open" and len(users) != 1)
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


def _converted(slot: str, worn: Sequence[data.Worn]) -> list[str]:
    """`STR 29%급` 의 풀이. 석 줄을 넘으면 먼저 빠지게 맨 뒤에 둔다."""
    items = [item for one in worn if (item := one.slots.get(SLOTS[slot]))]
    words = (word for item in items for word in item.summary.potential)
    return [texts.COMPARE_ITEM_WORTH] if any(w.endswith("급") for w in words) else []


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
    return await drawing.draw(render_items, SLOTS[slot], people, **ctx.marks)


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
        summary.flat,
    )


async def _icon(nexon: NexonClient, url: str | None) -> bytes | None:
    if not url:
        return None
    try:
        return await nexon.fetch_image(url)
    except NexonAPIError:
        return None
