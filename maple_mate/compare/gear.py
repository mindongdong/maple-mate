"""소식과 자랑 카드의 `내 것과 비교` (#292, #293). 그 아이템을 주인공과 나, 두 줄로 바로 본다. 누른 사람만 본다.

강화 이력에는 부위가 없어 버튼에 이름의 해시를 담고, 누를 때 주인공의 장비에서 찾아 부위를 안다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta

import discord

from ..bot import status, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.names import with_is
from ..character.item import ItemSlotView, PotentialView
from ..nexon.client import KST
from ..registration.realm import Realm
from . import brag, data, ids, item
from .context import Context, Notice, Player, Screen

# 넥슨의 장비 값에 강화가 반영되기를 기다리는 동안. 임시값이다(`docs/qa-checklist.md` 에서 잰다)
SOON = timedelta(hours=1)
_LEGEND = "레전드리"
_BRAG = "b"  # 자랑. 강화한 것이 아니라 받은 값으로 만들었다
_POTENTIALS = {"p": "potential", "a": "additional_potential"}  # 한 일 → 장비의 잠재
_KEYS = {name: key for key, name in item.SLOTS.items()}


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:gear:<월드>:<유저 ID>:<한 일>:<해시>` 와 소식의 시각(`ids.stamp`)"""
    read = ids.read_gear(values)
    if read is None:
        return None
    world, user, feat, key, at = read
    heroes = item.players_of(ctx, world, [user])
    if not heroes:
        others = item.players_of(ctx, None, [user])  # 대표를 다른 월드로 바꿨다
        return _nothing(world, others[0] if others else None, feat)
    [hero] = heroes
    players = heroes if user != ctx.me else _leaders(ctx.people[world], hero)
    users = [p.discord_user_id for p in players]
    asked = item.Asked("news", "power", world, users, "")
    guest = item.guest_of(ctx, world, users)
    ctx = item.only(ctx, asked, players)
    soon = datetime.now(KST) - at < SOON
    since = None if feat == _BRAG else {hero: at if soon else at + SOON}
    try:
        loaded = await data.load(ctx, "item", SPEC_PER, guest=guest, since=since)
    except data.Nothing as exc:
        return replace(exc.notice, buttons=[_compare(world)])

    worn = loaded.values[hero]
    gear = find(worn, hero.ocid, key, feat)
    if gear is None:
        if loaded.outage:  # 소식보다 옛 값일 수 있어 끼지 않았다고 할 수 없다
            raise data.Unavailable(loaded.outage)
        return _nothing(world, hero, feat)
    asked = asked._replace(slot=_KEYS[gear.slot])
    notes = [_said(hero, feat, gear.slot)]
    shown = gear
    behind = _behind(gear, feat)
    if behind:
        if soon:
            shown = _caught_up(gear, feat)
            # 별이나 등급을 소식의 값으로 고쳤다는 말이라 꼭 남긴다. 다른 안내가 있으면 석 줄에서 잘리지 않게 앞에 둔다
            crowded = loaded.outage or loaded.missing
            notes.insert(0 if crowded else 1, texts.GEAR_SOON)
        elif not loaded.outage:
            notes.append(texts.GEAR_NOW)
    # 다른 세팅에서 찾았다. 지금 낀 장비가 아니고, `자세히` 는 보여 줄 세팅의 것을 펼쳐 뺀다
    elsewhere = worn.slots.get(gear.slot) is not gear
    worn = replace(
        worn,
        slots={**worn.slots, gear.slot: shown},
        best=worn.best or elsewhere,
    )
    loaded = replace(loaded, values={**loaded.values, hero: worn})
    screen = await item.build(ctx, asked, loaded)
    buttons = [
        button
        for button in screen.buttons
        if not (elsewhere and button.custom_id.startswith("mm:info:"))
    ]
    # 주인공이 자기 소식에서 열었다. 올라갈 것은 받은 값의 보여 줄 세팅이라 화면과 다르면 빼고, `다시 시도` 가
    # 붙으면 그것을 먼저 누르게 뺀다.
    if user == ctx.me and feat != _BRAG and not (behind or elsewhere or screen.retry):
        if offer := brag.button(ctx, asked.slot, heroes, loaded):
            # 한 줄에 다 들어가지 않는다. 부위는 위의 메뉴로 바꾼다
            turns = texts.COMPARE_RANK_PREVIOUS, texts.COMPARE_RANK_NEXT
            buttons = [b for b in buttons if getattr(b, "label", "") not in turns]
            buttons.append(offer)
            # 버튼이 있으면 이 글도 꼭 있어야 한다. 빠진 친구의 이유가 두 줄이면 석 줄에 하나만 더 든다
            notes.insert(0 if loaded.missing else 1, texts.BRAG_BEFORE)
    notes += screen.notes
    return replace(screen, private=True, notes=notes, buttons=buttons)


def find(worn: data.Worn, ocid: str, key: str, feat: str) -> ItemSlotView | None:
    """해시(`ids.gear_key`)가 같은 장비. 보여 줄 세팅부터 다른 세팅까지 본다. 없으면 None.

    여럿이면 한 일이 그대로 보이는 것(별이 같거나 등급이 레전드리. 자랑은 보여 줄 세팅의 것), 없으면 별이 가장 높은 것이다.
    """
    same = [
        gear
        for gear in (*worn.slots.values(), *worn.rest)
        if ids.gear_key(ocid, gear.item_name) == key
    ]

    def fits(gear: ItemSlotView) -> bool:
        if feat == _BRAG:
            return worn.slots.get(gear.slot) is gear
        if feat in _POTENTIALS:
            return not _behind(gear, feat)
        return _star(gear) == int(feat[1:])

    return max(same, key=lambda gear: (fits(gear), _star(gear)), default=None)


def _star(gear: ItemSlotView) -> int:
    return int(gear.starforce or 0)


def _behind(gear: ItemSlotView, feat: str) -> bool:
    """받은 값이 소식보다 뒤처졌는지."""
    if feat == _BRAG:
        return False
    if feat in _POTENTIALS:
        potential = getattr(gear, _POTENTIALS[feat])
        return potential is None or potential.grade != _LEGEND
    return _star(gear) < int(feat[1:])


def _caught_up(gear: ItemSlotView, feat: str) -> ItemSlotView:
    """소식의 값으로 고친 장비. 새 옵션은 모르므로 등급을 고치면 잠재 합을 뺀다."""
    if feat not in _POTENTIALS:
        return replace(gear, starforce=str(int(feat[1:])))
    legend = {_POTENTIALS[feat]: PotentialView(_LEGEND, ())}
    summary = replace(gear.summary, potential=(), flat=())
    return replace(gear, summary=summary, **legend)


def _said(hero: Player, feat: str, slot: str) -> str:
    """`지우 님이 22성에 성공한 모자예요`"""
    form = texts.GEAR_LEGEND if feat in _POTENTIALS else texts.GEAR_STAR
    if feat == _BRAG:
        form = texts.GEAR_BRAG
    part = with_is(item.part(slot))
    return form.format(who=item.who([hero.owner]), star=feat[1:], part=part)


def _leaders(people: Sequence[Player], me: Player) -> list[Player]:
    """전투력이 앞선 세 명과 나. 기억된 값만 본다. 새로 받으면 한 명에 13번쯤 부른다."""

    def power(player: Player) -> int:
        got = data.remembered("power", player)
        return got.value.value if got else 0

    first = sorted(people, key=power, reverse=True)[:3]
    return first if me in first else [*first, me]


def _nothing(world: Realm, hero: Player | None, feat: str) -> Notice:
    if hero is None:
        text = texts.GEAR_BRAG_LEFT if feat == _BRAG else texts.GEAR_LEFT
    else:
        text = texts.GEAR_NOT_WORN.format(who=item.who([hero.owner]))
    button = _compare(world)
    button.style = discord.ButtonStyle.primary  # 이 안내의 하나뿐인 다음 행동
    return Notice(status.empty(text), [button])


def _compare(world: Realm) -> discord.ui.Button:
    return discord.ui.Button(
        label=texts.NEWS_COMPARE, custom_id=ids.compare_id("power", world), row=1
    )
