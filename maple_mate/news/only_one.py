"""강화 성공이 친구들이 낀 것 중 하나뿐인지 (순수, #294).

봇이 아는 것은 참여자의 대표 캐릭터가 장비 세팅에 낀 것뿐이고, 넥슨의 장비 값은 강화 이력보다 늦게 바뀐다. 하나라도
모르면 말하지 않는다. 틀린 문장보다 응원이 낫다. 조건의 번호는 ADR-0031 결정 13의 것이다.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

from ..character.equipment_slots import RING_SLOTS
from ..character.item import ItemSlotView, Worn
from ..compare.gear import _star, find
from ..compare.ids import gear_key
from .enhance import Feat, Success

MIN_FRIENDS = 3
BROKEN = 7  # 조건이 아니라 시간 초과나 오류
_MANY = (*RING_SLOTS, "펜던트", "펜던트2")  # 칸이 여럿이라 무엇을 바꿔 꼈는지 모른다


class Friend(NamedTuple):
    """참여자와 그 월드의 대표 캐릭터."""

    character: str
    ocid: str
    worn: Worn
    # 어제와 오늘 20성 이상에 성공한 것. 이력을 받지 않는 사람은 비어 있고, 받지 못했으면 None
    stars: Sequence[Success] | None


def slot_of(gear: ItemSlotView) -> str:
    """제로의 대검은 `보조무기` 칸에 오지만 무기다."""
    return "무기" if gear.part == "대검" else gear.slot


def find_mine(worn: Worn, ocid: str, feat: Feat) -> ItemSlotView | None:
    """소식의 별이 보이는 그 아이템(조건 3). 여벌을 강화했거나 아직 옛 값이면 None."""
    gear = find(worn, ocid, gear_key(ocid, feat.item), f"s{feat.star}")
    if gear is None or gear.slot in _MANY or _star(gear) < feat.star:
        return None
    return gear


def blocked(
    feat: Feat, gear: ItemSlotView, hero: Friend, others: Sequence[Friend]
) -> int:
    """막은 조건의 번호. 0 이면 말해도 된다. gear = `find_mine` 이 찾은 것."""
    everyone = (hero, *others)
    for friend in everyone:
        for worn in (*friend.worn.slots.values(), *friend.worn.rest):
            same_slot = worn is not gear and slot_of(worn) == slot_of(gear)
            if same_slot and _star(worn) >= feat.star:
                return 5
    for friend in everyone:
        if friend.stars is None:
            return 6
        for made in friend.stars:
            if made.star < feat.star or (friend is hero and made.item == feat.item):
                continue
            # 캐릭터 이름이 비었으면 누구의 것인지 모른다
            if made.character not in (friend.character, ""):
                continue
            key = gear_key(friend.ocid, made.item)
            found = find(friend.worn, friend.ocid, key, f"s{made.star}")
            if found is None or slot_of(found) == slot_of(gear):
                return 6
    return 0
