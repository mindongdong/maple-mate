"""`/비교` 카드의 `아이템` (#118, #290)."""

from __future__ import annotations

import time
from dataclasses import replace
from datetime import datetime

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.status import Missing
from maple_mate.character.equipment_slots import SLOT_CHOICES
from maple_mate.compare import commands, data, ids, item, item_detail, limits, respond
from maple_mate.compare.context import Screen
from maple_mate.registration.realm import Realm

from .compare_helpers import (
    LUCKY,
    Click,
    custom_ids,
    files,
    labels,
    remember_powers,
)
from .test_combat_power import _item

CHAL = Realm.CHALLENGERS


def _worn(slot: str, star: int = 0, potential=None, additional=None, **more) -> dict:
    return {
        "item_name": slot,
        "item_equipment_slot": slot,
        "item_icon": f"https://open.api.nexon.com/static/{slot}",
        "starforce": str(star),
        "potential_option_grade": potential,
        "additional_potential_option_grade": additional,
    } | more


WORN = [
    _worn("모자", 17, "에픽"),
    _worn("무기", 22, "레전드리", "유니크"),
    _worn("보조무기", 0, "유니크"),
    _worn("엠블렘", 0, "레전드리", "에픽"),
]


async def _press(server, user_id: int, custom_id: str | None, *values, **kwargs):
    click = Click(server, user_id, custom_id, **({"opened_by": user_id} | kwargs))
    if values:
        click.data["values"] = list(values)
    if custom_id:
        await commands.handle_component(click)
    else:
        await commands.handle_compare(server.deps, click)
    return click


def _dress(server) -> None:
    for target in (t for targets in server.targets.values() for t in targets):
        server.nexon.worn[target.ocid] = WORN


def _forget_items() -> None:
    """장비만 받아 두지 않은 때. 챌린저스가 그렇다."""
    for key in [key for key in data._values if key[0] == "item"]:
        del data._values[key]


def _id(*users: int, screen="compare", spot="power:main", slot="weapon") -> str:
    return f"mm:item:{screen}:{spot}:{ids.pack_users(users)}:{slot}"


def _menu(message: dict) -> discord.ui.Select:
    return message["view"].children[0]


@pytest.fixture
def cards(monkeypatch):
    """그린 카드 (부위, 사람들, 표시)."""
    seen = []

    def render(slot, people, **marks):
        seen.append((slot, people, {name for name, on in marks.items() if on}))
        return b"PNG"

    monkeypatch.setattr(item, "render_items", render)
    return seen


def _names(card) -> list[str]:
    return [person.owner for person in card[1]]


# ── 버튼 ────────────────────────────────────────────────────────────────────


async def test_the_podium_card_gives_the_podium_and_me(server):
    server.fill(8)
    click = await _press(server, 6, None)
    assert labels(click.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]
    # 시상대의 왼쪽부터, 나는 맨 뒤. 아래 줄의 위아래 친구는 없다.
    assert custom_ids(click.result)["아이템"] == _id(2, 1, 3, 6, screen="top")
    click = await _press(server, 2, None, at=60)
    assert custom_ids(click.result)["아이템"] == _id(2, 1, 3, screen="top")


async def test_the_level_card_gives_only_who_opened_it(server):
    """누를 때 정한다. 전투력을 새로 받느라 레벨 카드가 느려지지 않는다."""
    server.fill(8)
    click = await _press(server, 6, "mm:compare:level:main")
    opened = _id(6, screen="open", spot="level:main")
    assert custom_ids(click.result)["아이템"] == opened
    assert server.nexon.total == 8  # 레벨만 한 사람에 한 번


async def test_the_pair_card_gives_both_even_without_a_value(server):
    server.fill(3)
    pair = ids.pair_id("power", Realm.MAIN, (3, 1))
    click = await _press(server, 3, pair)
    assert custom_ids(click.result)["아이템"] == _id(3, 1, screen="pair")
    server.nexon.fail["o1"] = "OPENAPI00001"
    data._values.clear()
    click = await _press(server, 3, pair, at=60)
    assert custom_ids(click.result)["아이템"] == _id(3, 1, screen="pair")


async def test_one_person_has_no_button(server):
    server.fill(1)
    click = await _press(server, 1, None)
    assert "아이템" not in labels(click.result)


def test_the_longest_id_fits():
    biggest = [2**64 - 1 - i for i in range(4)]
    for slot in (*item.SLOTS, "pick"):
        made = ids.item_id("compare", "power", Realm.MAIN, biggest, slot)
        assert len(ids.retry_id(made)) <= 100


# ── 어느 분야에서 열어도 같은 사람 (#401) ───────────────────────────────────

SPOTS = ["power:main", "level:main", "luck:-"]


def _level_backwards(server) -> None:
    """레벨은 전투력과 거꾸로다."""
    for target in server.targets[Realm.MAIN]:
        server.nexon.level[target.ocid] = 250.0 + target.discord_user_id


def _luck(server, *users: int) -> None:
    for uid in users:
        server.strengthen(uid, *LUCKY)


async def _open_from(server, user_id: int, spot: str, **kwargs) -> Click:
    """그 분야의 카드에서 `아이템` 을 누른다."""
    card = await _press(server, user_id, f"mm:compare:{spot}", **kwargs)
    return await _press(server, user_id, custom_ids(card.result)["아이템"], **kwargs)


@pytest.mark.parametrize("spot", SPOTS)
@pytest.mark.parametrize(
    ("me", "people"), [(1, "213"), (3, "213"), (4, "2134"), (5, "2135")]
)
async def test_every_field_opens_the_people_of_the_power_card(
    server, cards, spot, me, people
):
    """강화 운을 끈 1번과 기록이 없는 3번도 나온다."""
    server.fill(5)
    _dress(server)
    _level_backwards(server)
    _luck(server, 1, 2, 4, 5)
    server.luck_off = {1}
    await _open_from(server, me, spot)
    assert _names(cards[0]) == [f"별명{uid}" for uid in people]


@pytest.mark.parametrize("spot", SPOTS)
async def test_three_people_are_three_whoever_opens(server, cards, spot):
    server.fill(3)
    _dress(server)
    _luck(server, 1, 2, 3)
    for me in (1, 2, 3):
        await _open_from(server, me, spot, at=me * 60)
    assert [_names(card) for card in cards] == [["별명2", "별명1", "별명3"]] * 3


@pytest.mark.parametrize("spot", SPOTS[1:])
async def test_whoever_presses_gets_the_same_people(server, cards, spot):
    server.fill(8)
    _dress(server)
    _luck(server, *range(1, 9))
    card = await _press(server, 6, f"mm:compare:{spot}")
    opened = custom_ids(card.result)["아이템"]
    await _press(server, 6, opened)
    await _press(server, 2, opened, opened_by=6)
    await _press(server, 8, opened, opened_by=6)
    same = ["별명2", "별명1", "별명3", "별명6"]
    assert [_names(card) for card in cards] == [same, same, [*same, "별명8"]]


@pytest.mark.parametrize(
    ("spot", "back"),
    [("level:main", "mm:compare:level:main"), ("luck:-", "mm:compare:luck:-")],
)
async def test_the_chosen_people_stay_while_turning(server, cards, details, spot, back):
    """그사이 전투력 순위가 바뀌어도 처음 정해진 사람이다. `돌아가기` 는 들어온 분야로 간다."""
    server.fill(6)
    _dress(server)
    _luck(server, *range(1, 7))
    first = await _open_from(server, 5, spot)
    server.nexon.power["o6"] = 10**12
    for key in [key for key in data._values if key[0] == "power"]:
        del data._values[key]
    chosen = {"screen": "top", "spot": f"{spot.split(':')[0]}:main"}
    to = custom_ids(first.result)
    assert to["메뉴"] == _id(2, 1, 3, 5, slot="pick", **chosen)
    assert to["자세히"] == _info(2, 1, 3, 5, **chosen)
    assert to["돌아가기"] == back
    await _press(server, 5, to["다음"], at=60)
    await _press(server, 5, to["이전"], at=61)
    await _press(server, 5, to["메뉴"], "hat", at=62)
    assert [_names(card) for card in cards] == [
        ["별명2", "별명1", "별명3", "별명5"]
    ] * 4
    await _press(server, 5, to["자세히"], at=63)
    assert _pairs(details) == [["별명2", "별명5"]]
    click = await _press(server, 5, back, at=120)
    assert click.steps == ["defer", "edit"]


async def test_known_powers_need_no_call(server, cards):
    server.fill(5)
    _dress(server)
    await _press(server, 1, None)
    before = server.nexon.total
    await _open_from(server, 5, "level:main", at=60)
    assert server.nexon.total == before and len(cards) == 1


async def test_luck_opens_the_main_world(server, cards):
    """두 월드에 다 둘 이상이면 본서버다. 본서버에 없는 사람은 서지 않는다."""
    server.fill(2)
    for uid in (1, 3, 4):
        server.join(uid, 10**12 + uid, world=CHAL)
    _dress(server)
    _luck(server, 1, 2, 3, 4)
    await _open_from(server, 1, "luck:-")
    assert _names(cards[0]) == ["별명2", "별명1"] and cards[0][2] == set()


async def test_luck_opens_challengers_when_main_has_one(server, cards):
    server.fill(1)
    for uid in (1, 2, 3):
        server.join(uid, 100 * uid, world=CHAL)
    _dress(server)
    _luck(server, 1, 2, 3)
    click = await _open_from(server, 1, "luck:-")
    assert _names(cards[0]) == ["별명2", "별명3", "별명1"]
    assert cards[0][2] == {"challengers"}
    assert custom_ids(click.result)["돌아가기"] == "mm:compare:luck:-"


async def test_luck_keeps_both_when_each_world_has_one(server, cards):
    server.fill(1)
    server.join(2, 100, world=CHAL)
    _dress(server)
    _luck(server, 1, 2)
    await _open_from(server, 1, "luck:-")
    assert _names(cards[0]) == ["별명2", "별명1"]


@pytest.mark.parametrize("spot", SPOTS)
async def test_a_friend_without_power_is_named_on_every_slot(server, cards, spot):
    server.fill(4)
    _dress(server)
    _luck(server, 1, 2, 3, 4)
    server.nexon.fail["o2"] = "OPENAPI00009"
    click = await _open_from(server, 1, spot)
    for at in (1, 2):
        assert _names(cards[-1]) == ["별명3", "별명1", "별명4"]
        said = click.result["embed"].description
        assert "별명2 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요" in said
        click = await _press(server, 1, custom_ids(click.result)["다음"], at=at)


@pytest.mark.parametrize("spot", SPOTS)
async def test_retry_brings_the_friend_back(server, cards, spot):
    server.fill(5)
    _dress(server)
    _luck(server, *range(1, 6))
    server.nexon.fail["o2"] = "OPENAPI00001"
    click = await _open_from(server, 5, spot)
    click = await _press(server, 5, custom_ids(click.result)["다음"], at=1)
    assert "별명2 님 기록은 지금 불러올 수 없어요" in click.result["embed"].description
    server.nexon.fail.clear()
    data._failed.clear()
    click = await _press(server, 5, custom_ids(click.result)[texts.RETRY], at=60)
    assert _names(cards[-1]) == ["별명2", "별명1", "별명3", "별명5"]
    assert cards[-1][0] == "보조무기"  # 보던 부위 그대로
    assert "불러올 수 없어요" not in click.result["embed"].description


async def test_last_values_in_an_outage_are_not_called_missing(server, cards):
    """넥슨 장애에 마지막 값으로 4위 아래에 선 친구."""
    server.fill(5)
    _dress(server)
    await _press(server, 1, None)
    for key, got in data._values.items():
        data._values[key] = got._replace(at=got.at - data.FRESH)
    for uid in range(1, 6):
        server.nexon.fail[f"o{uid}"] = "OPENAPI00001"
    click = await _open_from(server, 1, "power:main", at=60)
    assert _names(cards[0]) == ["별명2", "별명1", "별명3"]
    said = click.result["embed"].description
    assert "별명4" not in said and "별명5" not in said


async def test_nobody_has_power(server, cards):
    server.fill(3)
    await _press(server, 1, "mm:compare:level:main")
    for uid in (1, 2, 3):
        server.nexon.fail[f"o{uid}"] = "OPENAPI00009"
    click = await _press(server, 1, _id(1, screen="open", spot="level:main"))
    assert click.steps == ["defer", "followup"] and not cards
    assert custom_ids(click.result) == {
        "돌아가기": "mm:compare:level:main",
        texts.RETRY: "mm:retry:item:open:level:main:1:weapon",
    }


async def test_old_buttons_open_the_same_people_as_before(server, cards):
    """0.2.0 이 올린 카드. 담긴 사람들만 나오고 글도 늘지 않는다."""
    server.fill(5)
    _dress(server)
    server.nexon.fail["o3"] = "OPENAPI00001"
    await _press(server, 1, None)
    for at, spot in enumerate(("level:main", "luck:-", "power:main"), 1):
        click = await _press(server, 1, _id(2, 1, spot=spot), at=at)
        assert _names(cards[-1]) == ["별명2", "별명1"]
        assert "별명3" not in click.result["embed"].description
        assert custom_ids(click.result)["다음"] == _id(2, 1, spot=spot, slot="sub")
        assert custom_ids(click.result)["돌아가기"] == f"mm:compare:{spot}"


@pytest.mark.parametrize("stranger", [7, 999])
async def test_the_opener_in_the_button_must_be_here(server, cards, stranger):
    """고쳐 보낸 custom_id. 참여하지 않은 사람과 다른 서버의 사람은 나오지 않는다."""
    server.fill(4)
    server.members[7] = "참여하지 않은 친구"
    _dress(server)
    await _press(server, 1, _id(stranger, screen="open", spot="level:main"))
    assert _names(cards[0]) == ["별명2", "별명1", "별명3"]
    assert server.nexon.calls.keys() - {"guild"} == {"o1", "o2", "o3", "o4"}


# ── 첫 화면 ─────────────────────────────────────────────────────────────────


async def test_the_weapon_comes_first_one_row_for_each(server, cards):
    server.fill(8)
    _dress(server)
    first = custom_ids((await _press(server, 6, None)).result)["아이템"]
    click = await _press(server, 6, first)
    assert click.steps == ["defer", "edit"]
    [(slot, people, marks)] = cards
    assert (slot, marks) == ("무기", set())
    assert [p.owner for p in people] == ["별명2", "별명1", "별명3", "별명6"]
    assert [p.name for p in people] == ["캐릭2", "캐릭1", "캐릭3", "캐릭6"]
    gear = people[0].gear
    assert (gear.name, gear.star) == ("무기", 22)
    assert (gear.potential, gear.additional) == ("레전드리", "유니크")
    assert gear.icon and people[0].image


async def test_the_summary_is_on_the_row(server, cards):
    server.fill(2)
    weapon = _worn(
        "무기",
        22,
        "레전드리",
        potential_option_1="보스 몬스터 데미지 +40%",
        potential_option_2="공격력 +12%",
        potential_option_3="공격력 +12",
        item_add_option={"boss_damage": "14"},
        scroll_upgrade="7",
        scroll_upgradeable_count="2",
    )
    for ocid in ("o1", "o2"):
        gear = {"character_class": "히어로", "item_equipment": [weapon]}
        server.nexon.gear[ocid] = gear
    await _press(server, 1, _id(2, 1))
    gear = cards[0][1][0].gear
    assert (gear.total, gear.flat) == (("보뎀40%", "공12%"), ("공 12",))
    assert gear.notes == ("보뎀14%", "7/9작")


def _convertible(server, user_id: int, *options: str) -> None:
    """전투력을 계산할 수 있는 모자. 잠재의 줄은 options 다."""
    ocid = f"o{user_id}"
    hat = _item("모자", attack_power=round(server.nexon.power[ocid] / 61.56))
    hat["potential_option_grade"] = "유니크"
    hat |= {f"potential_option_{n}": text for n, text in enumerate(options, 1)}
    server.nexon.gear[ocid] = {
        "character_class": "히어로",
        "preset_no": 1,
        "item_equipment": [hat],
        "item_equipment_preset_1": [hat],
    }


async def test_a_converted_sum_is_explained_under_the_card(server, cards):
    server.fill(2)
    _convertible(server, 1, "올스탯 +6%", "STR +18")
    _convertible(server, 2, "STR +9%")
    click = await _press(server, 1, None)
    click = await _press(server, 1, custom_ids(click.result)["아이템"], at=1)
    assert texts.COMPARE_ITEM_WORTH not in click.result["embed"].description
    click = await _press(server, 1, _id(2, 1, screen="top", slot="hat"), at=2)
    assert [person.gear.total for person in cards[-1][1]] == [
        ("STR 9%",),
        ("STR 8%급",),
    ]
    assert click.result["embed"].description == texts.COMPARE_ITEM_WORTH


async def test_no_converted_sum_has_no_explanation(server, cards):
    server.fill(2)
    _convertible(server, 1, "STR +9%")
    _convertible(server, 2, "STR +12%")
    await _press(server, 1, None)
    click = await _press(server, 1, _id(2, 1, screen="top", slot="hat"), at=1)
    assert texts.COMPARE_ITEM_WORTH not in (click.result["embed"].description or "")


async def test_the_explanation_gives_way_to_reasons(server, cards):
    """석 줄을 넘으면 이 줄부터 뺀다."""
    server.fill(4)
    _convertible(server, 1, "올스탯 +6%", "STR +18")
    _convertible(server, 3, "STR +9%")
    server.nexon.gear["o3"]["character_class"] = None
    await _press(server, 1, None)
    server.nexon.fail["o2"] = "OPENAPI00009"
    del data._values["item", "o2"]
    data._values["item", "o4"] = data._values["item", "o4"]._replace(
        value=replace(data._values["item", "o4"].value, best=False)
    )
    click = await _press(server, 1, _id(1, 2, 3, 4, screen="top", slot="hat"), at=1)
    said = click.result["embed"].description.split("\n")
    assert cards[0][1][0].gear.total == ("STR 8%급",)
    assert len(said) == 3 and texts.COMPARE_ITEM_WORTH not in said


async def test_a_special_ring_and_an_overall(server, cards):
    server.fill(2)
    ring = _worn("반지1", special_ring_level=4)
    server.nexon.worn["o1"] = [ring, _worn("상의", item_equipment_part="한벌옷")]
    server.nexon.worn["o2"] = [_worn("상의", item_equipment_part="상의")]
    await _press(server, 1, _id(2, 1, slot="ring1"))
    second, first = cards[0][1]
    assert first.gear.ring_level == 4
    assert second.gear is None and second.empty == texts.CARD_NOT_WORN
    await _press(server, 1, _id(2, 1, slot="bottom"), at=1)
    assert [p.empty for p in cards[1][1]] == [texts.CARD_NOT_WORN, texts.CARD_OVERALL]


async def test_the_old_button_opens_the_weapon(server, cards):
    """이미 올라간 카드의 `아이템` 과 메뉴의 첫 옵션."""
    server.fill(3)
    _dress(server)
    await _press(server, 1, _id(2, 1, 3, slot="main"))
    await _press(server, 1, _id(2, 1, 3, slot="pick"), "main", at=1)
    assert [slot for slot, *_ in cards] == ["무기", "무기"]


# ── 남이 연 카드 ────────────────────────────────────────────────────────────


async def test_someone_else_sees_the_same_people_and_me_below(server, cards):
    server.fill(8)
    _dress(server)
    click = await _press(server, 8, _id(2, 1, 3, 6), opened_by=6)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    assert _names(cards[0]) == ["별명2", "별명1", "별명3", "별명6", "별명8"]
    # 버튼에는 처음의 네 사람만 있어, 넘겨도 그대로다.
    turn = custom_ids(click.result)["다음"]
    assert turn.split(":")[-2] == ids.pack_users((2, 1, 3, 6))
    await _press(server, 8, turn, ephemeral=True)
    assert _names(cards[1]) == _names(cards[0])


@pytest.mark.parametrize("why", ["값 없음", "그 월드에 없음"])
async def test_friends_are_shown_without_me(server, cards, why):
    server.fill(4)
    _dress(server)
    if why == "값 없음":
        server.nexon.fail["o4"] = "OPENAPI00009"
    else:
        [me] = [t for t in server.targets[Realm.MAIN] if t.discord_user_id == 4]
        server.targets[Realm.MAIN].remove(me)
        server.join(4, 1, world=CHAL)
    click = await _press(server, 4, _id(2, 1, 3), opened_by=1)
    assert _names(cards[0]) == ["별명2", "별명1", "별명3"]
    said = click.result["embed"].description or ""
    assert ("별명4" in said) is (why == "값 없음")


async def test_the_pair_card_gives_me_a_row_too(server, cards):
    server.fill(3)
    _dress(server)
    click = await _press(server, 3, _id(2, 1, screen="pair"), opened_by=1)
    assert _names(cards[0]) == ["별명2", "별명1", "별명3"]
    pair = ids.pair_id("power", Realm.MAIN, (2, 1))
    assert custom_ids(click.result)["돌아가기"] == pair


async def test_the_other_world_has_its_mark(server, cards):
    server.fill(2)
    server.join(1, 1, world=CHAL)
    server.join(2, 2, world=CHAL)
    _dress(server)
    await _press(server, 1, _id(1, 2, spot="power:chal"))
    assert cards[0][2] == {"challengers"}
    assert server.nexon.calls["o1c"] and not server.nexon.calls["o1"]


async def test_without_a_world_the_main_character_comes_first(server, cards):
    """강화 운은 월드를 나누지 않는다."""
    server.fill(2)
    server.join(2, 1, world=CHAL)
    server.join(3, 1, world=CHAL)
    _dress(server)
    click = await _press(server, 1, _id(2, 3, spot="luck:-"))
    assert click.steps == ["defer", "edit"]
    assert server.nexon.calls["o2"] and server.nexon.calls["o3c"]
    assert not server.nexon.calls["o2c"]
    assert cards[0][2] == set()
    assert custom_ids(click.result)["돌아가기"] == "mm:compare:luck:-"


# ── 다른 부위 ───────────────────────────────────────────────────────────────


def test_the_menu_covers_every_slot():
    assert list(item.SLOTS.values())[:4] == ["무기", "보조무기", "엠블렘", "모자"]
    assert sorted(item.SLOTS.values()) == sorted(SLOT_CHOICES)


async def test_the_menu_has_only_the_names(server, cards):
    """친구들의 별이나 등급은 메뉴에 띄우지 않는다."""
    server.fill(3)
    _dress(server)
    click = await _press(server, 1, _id(2, 1, 3))
    menu = _menu(click.result)
    assert menu.placeholder == "부위 고르기"
    assert menu.custom_id == _id(2, 1, 3, slot="pick")
    assert len(menu.options) == 24
    assert [option.label for option in menu.options] == list(item.SLOTS.values())
    assert not any(option.description or option.emoji for option in menu.options)
    assert [option.label for option in menu.options if option.default] == ["무기"]


async def test_the_buttons_turn_the_slots_and_lead_back(server, cards):
    server.fill(3)
    server.members[99] = "참여하지 않은 친구"  # `친구 초대하기` 는 없다
    _dress(server)
    click = await _press(server, 1, _id(2, 1, 3))
    assert labels(click.result, 1) == ["이전", "다음", "자세히", "돌아가기"]
    # 아무도 끼지 않은 부위는 건너뛰고, 처음에서 앞으로 가면 끝이다.
    to = custom_ids(click.result)
    assert to["다음"] == _id(2, 1, 3, slot="sub")
    assert to["이전"] == _id(2, 1, 3, slot="hat")
    assert to["돌아가기"] == "mm:compare:power:main"
    assert to["자세히"] == "mm:info:compare:power:main:2.1.3:weapon"
    styles = {b.label: b.style for b in click.result["view"].children[1:]}
    assert styles["다음"] is discord.ButtonStyle.primary
    grey = discord.ButtonStyle.secondary
    assert styles["이전"] is styles["자세히"] is styles["돌아가기"] is grey

    pair = _id(3, 1, screen="pair", spot="level:main")
    click = await _press(server, 1, pair, at=60)
    back = ids.pair_id("level", Realm.MAIN, (3, 1))
    assert custom_ids(click.result)["돌아가기"] == back


@pytest.mark.parametrize(
    ("worn", "now", "turns"),
    [
        (("무기",), "weapon", {}),
        (("무기", "모자"), "weapon", {"다음": "hat"}),
        (("무기", "모자"), "hat", {"다음": "weapon"}),
        (("무기", "모자", "벨트"), "hat", {"이전": "weapon", "다음": "belt"}),
        (("무기",), "belt", {"다음": "weapon"}),  # 메뉴로 빈 부위를 골랐다
    ],
)
async def test_two_buttons_never_point_to_the_same_slot(
    server, cards, worn, now, turns
):
    server.fill(3)
    for ocid in ("o1", "o2"):
        server.nexon.worn[ocid] = [_worn(slot) for slot in worn]
    server.nexon.fail["o3"] = "OPENAPI00001"  # `다시 시도` 까지 붙은 화면
    click = await _press(server, 1, _id(2, 1, 3, slot=now))
    to = custom_ids(click.result)
    assert {
        k: v.split(":")[-1] for k, v in to.items() if k in ("이전", "다음")
    } == turns
    made = [part.custom_id for part in click.result["view"].children]
    assert len(made) == len(set(made)) == len(turns) + 4
    assert set(labels(click.result, 1)) == {*turns, "자세히", "돌아가기"}
    assert labels(click.result, 2) == [texts.RETRY]


async def test_picking_a_slot_does_not_call_nexon_again(server, cards):
    server.fill(3)
    _dress(server)
    await _press(server, 1, None)
    _forget_items()
    before = server.nexon.total
    await _press(server, 1, _id(2, 1, 3))
    assert server.nexon.total == before + 3  # 한 사람에 한 번
    for at, slot in enumerate(("hat", "cape", "weapon", "hat")):
        click = await _press(server, 1, _id(2, 1, 3, slot="pick"), slot, at=at)
        assert click.steps == ["defer", "edit"]
    assert server.nexon.total == before + 3
    assert [slot for slot, *_ in cards[1:3]] == ["모자", "망토"]
    assert cards[-1][1][0].gear.star == 17
    menu = _menu(click.result)
    assert [option.label for option in menu.options if option.default] == ["모자"]


async def test_retry_opens_the_picked_slot(server, cards):
    server.fill(3)
    for ocid in ("o1", "o2", "o3"):
        server.nexon.fail[ocid] = "OPENAPI00001"
    click = await _press(server, 1, _id(2, 1, 3, slot="pick"), "hat")
    assert click.steps == ["defer", "followup"]
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    retry = custom_ids(click.result)[texts.RETRY]
    server.nexon.fail.clear()
    _dress(server)
    data._failed.clear()
    await _press(server, 1, retry, at=60)
    assert cards[0][0] == "모자"


# ── 빠지는 사람 ─────────────────────────────────────────────────────────────


async def test_a_friend_nexon_cannot_give_is_explained(server, cards):
    server.fill(3)
    _dress(server)
    server.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00009"}
    click = await _press(server, 1, _id(2, 1, 3))
    assert _names(cards[0]) == ["별명1"]
    assert click.result["embed"].description.split("\n") == [
        "별명3 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요",
        "별명2 님 기록은 지금 불러올 수 없어요",
        "별명1 님은 지금 낀 장비예요",
    ]


async def test_a_job_we_do_not_know_is_explained(server, cards):
    """추옵과 잠재 합이 빠진 이유. 잃은 것이 없으면 적지 않는다."""
    server.fill(3)
    flame = {"item_add_option": {"str": "30"}}
    line = {"potential_option_1": "STR +12%"}
    hat = _worn("모자", 17, "유니크", **flame, **line)
    ring = _worn("반지1", 17, "유니크", **line)
    known = {"character_class": "히어로", "item_equipment": [hat, ring]}
    server.nexon.gear["o1"] = known
    server.nexon.worn |= {"o2": [hat, ring, _worn("훈장")], "o3": [hat]}
    said = []
    for at, slot in enumerate(("hat", "ring1", "medal")):
        click = await _press(server, 1, _id(2, 1, 3, slot=slot), at=at)
        said.append(click.result["embed"].description.split("\n"))
        assert said[-1].pop() == "별명2 님 외 2명은 지금 낀 장비예요"
    assert said == [
        ["별명2 님 외 1명의 직업을 아직 몰라서 추옵과 잠재 합을 뺐어요"],
        ["별명2 님의 직업을 아직 몰라서 잠재 합을 뺐어요"],
        [],
    ]
    assert cards[0][1][0].gear.total == () and cards[0][1][1].gear.total


def test_the_reason_of_a_job_gives_way_to_missing_friends(server):
    """카드 밑의 글은 세 줄까지다."""
    missing = [("서준", Missing.NOT_UPDATED), ("하늘", Missing.UNAVAILABLE)]
    now = datetime.now(data.KST)
    given = {"cast": (), "as_of": now, "notes": ["직업"]}
    for outage, last in (("장애", "하늘"), (None, "직업")):
        screen = Screen(b"PNG", missing=missing, outage=outage, **given)
        text = respond._message(Click(server, 1, _id(1, 2)), screen)[
            "embed"
        ].description
        lines = text.split("\n")
        assert len(lines) == 3 and last in lines[-1]


async def test_people_who_are_not_here_are_left_out_quietly(server, cards):
    """참여를 취소했거나, 서버를 떠났거나, 다른 서버의 사람."""
    server.fill(4)
    _dress(server)
    server.targets[Realm.MAIN].pop()
    del server.members[3]
    click = await _press(server, 1, _id(4, 1, 3, 999))
    assert _names(cards[0]) == ["별명1"]
    assert click.result["embed"].description == "별명1 님은 지금 낀 장비예요"
    assert server.nexon.calls.keys() == {"o1"}


async def test_the_best_set_needs_no_words(server, cards):
    """전투력을 계산한 세팅이면 적지 않는다. 아닌 사람만 적고, 챌린저스는 늘 그래서 적지 않는다."""
    server.fill(3)
    remember_powers(server)
    click = await _press(server, 1, _id(2, 1, 3))
    assert not click.result["embed"].description
    del data._values["power", "o3"], data._values["item", "o3"]
    click = await _press(server, 1, _id(2, 1, 3), at=60)
    assert click.result["embed"].description == "별명3 님은 지금 낀 장비예요"
    server.join(2, 2, world=CHAL)
    click = await _press(server, 1, _id(2, spot="power:chal"), at=120)
    assert not click.result["embed"].description


async def test_people_outside_the_comparison_see_only_a_notice(server, cards):
    server.fill(3)
    click = await _press(server, 99, _id(2, 1, 3), opened_by=1)
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert not cards and server.nexon.total == 0


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:item",
        "mm:item:compare:power:main:1",
        _id(8, 9),  # 남은 사람이 없다
        _id(1, 2, 3, 4, 5),
        _id(1, 1),
        _id(1, screen="pair"),
        _id(1, 2, screen="rank"),
        _id(1, 2, screen="open"),  # 카드를 연 사람은 한 명이다
        _id(1, screen="open", spot="level:chal"),  # 그 월드에 아무도 없다
        _id(1, 2, spot="union:main"),
        _id(1, 2, spot="power:mars"),
        _id(1, 2, slot="무기"),
        _id(1, 2) + ":x",
        "mm:item:compare:power:main:-1:main",
    ],
)
async def test_unknown_values_are_buttons_that_are_gone(server, cards, custom_id):
    server.fill(3)
    click = await _press(server, 1, custom_id)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    assert not cards


async def test_a_picked_value_outside_the_menu_is_refused(server, cards):
    server.fill(3)
    click = await _press(server, 1, _id(1, 2, slot="pick"), "pick")
    assert click.steps == ["defer", "followup"]
    assert not cards


# ── 자세히 (#291) ───────────────────────────────────────────────────────────


def _info(*users: int, slot="weapon", turn: int | None = None, **kwargs) -> str:
    made = _id(*users, slot=slot, **kwargs).replace("mm:item:", "mm:info:")
    return made if turn is None else f"{made}:{turn}"


@pytest.fixture
def details(monkeypatch):
    """그린 자세히 카드 (부위, [(사람, 자세한 값)], 표시)."""
    seen = []

    def render(slot, people, **marks):
        seen.append((slot, people, {name for name, on in marks.items() if on}))
        return b"PNG"

    monkeypatch.setattr(item_detail, "render_item_detail", render)
    return seen


# 내가 그 부위를 꼈으면 늘 끝에 있다(`tests/test_compare_brag.py`)
BRAG = {"내 무기 자랑하기": "mm:brag:main:weapon"}


def _pairs(details) -> list[list[str]]:
    return [[person.owner for person, _ in people] for _, people, _ in details]


@pytest.mark.parametrize(
    "opened", [{"opened_by": 1}, {"opened_by": 2}, {"ephemeral": True}]
)
async def test_the_detail_is_always_a_new_message(server, cards, details, opened):
    """내가 연 카드든, 남이 연 카드든, 본인만 보던 화면이든 보던 카드는 그대로다."""
    server.fill(3)
    _dress(server)
    row = await _press(server, 1, _id(2, 1, 3, slot="hat"))
    click = await _press(server, 1, custom_ids(row.result)["자세히"], **opened)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    [(slot, people, marks)] = details
    assert (slot, marks, _pairs(details)) == ("모자", set(), [["별명2", "별명1"]])
    assert people[0][0].gear.star == 17 and people[0][0].gear.icon


@pytest.mark.parametrize("retry", [False, True])
async def test_the_detail_never_changes_a_public_card(server, details, retry):
    """자세히는 본인만 본다. 채널의 카드 자리에는 열리지 않는다."""
    server.fill(3)
    _dress(server)
    pressed = _info(2, 1, 3, turn=0)
    click = await _press(server, 1, ids.retry_id(pressed) if retry else pressed)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True


async def test_the_detail_has_every_line(server, details):
    server.fill(2)
    hat = _worn(
        "모자",
        22,
        "유니크",
        potential_option_1="STR +12%",
        potential_option_2="최대 HP +9%",
        item_add_option={"str": "84", "all_stat": "6"},
    )
    known = {"character_class": "히어로", "item_equipment": [hat]}
    server.nexon.gear["o1"], server.nexon.worn["o2"] = known, [hat]
    await _press(server, 1, _info(2, 1, slot="hat"))
    [(_, theirs), (_, mine)] = details[0][1]
    assert mine.potential == theirs.potential == ("STR 12%", "최대 HP 9%")
    assert (mine.flame.name, mine.flame.parts) == ("144급", "STR 84 · 올스탯 6%")
    assert (theirs.flame.name, theirs.flame.parts) == ("", "STR 84 · 올스탯 6%")


async def test_turning_friends_keeps_me_and_comes_around(server, details):
    """남이 연 카드에 내가 붙은 다섯 줄. 친구 넷을 돌면 처음으로 온다."""
    server.fill(8)
    _dress(server)
    click = await _press(server, 8, _info(2, 1, 3, 6), opened_by=6)
    for at in range(4):
        assert labels(click.result) == ["다음 친구", *BRAG]
        turn = custom_ids(click.result)["다음 친구"]
        click = await _press(server, 8, turn, ephemeral=True, at=at)
        assert click.steps == ["defer", "edit"]
    assert _pairs(details) == [[f"별명{n}", "별명8"] for n in (2, 1, 3, 6, 2)]
    # 이미 열어 둔 화면에는 `이전 친구` 가 있다
    await _press(server, 8, _info(2, 1, 3, 6, turn=3), ephemeral=True, at=5)
    assert _pairs(details)[-1] == ["별명6", "별명8"]


async def test_a_friend_without_a_value_is_skipped(server, details):
    server.fill(8)
    _dress(server)
    server.nexon.fail["o1"] = "OPENAPI00009"
    click = await _press(server, 8, _info(2, 1, 3, 6), opened_by=6)
    assert custom_ids(click.result) == {
        "다음 친구": _info(2, 1, 3, 6, turn=2),
        **BRAG,
    }
    assert "별명1" in click.result["embed"].description


@pytest.mark.parametrize(
    ("users", "turns"),
    [
        ((2, 1), {}),
        ((2, 1, 3), {"다음 친구": 1}),
        ((2, 1, 3, 4), {"다음 친구": 1}),
    ],
)
async def test_friend_buttons_never_collide(server, details, users, turns):
    server.fill(5)
    _dress(server)
    click = await _press(server, 1, _info(*users))
    to = custom_ids(click.result)
    assert to == {k: _info(*users, turn=n) for k, n in turns.items()} | BRAG
    assert len(set(to.values())) == len(to)


def test_the_longest_detail_id_fits():
    biggest = [2**64 - 1 - i for i in range(4)]
    for slot in item.SLOTS:
        made = ids.info_id("compare", "power", Realm.MAIN, biggest, slot, 3)
        assert len(made) <= 100 and len(ids.retry_id(made)) <= 100


async def test_the_detail_does_not_call_nexon(server, cards, details):
    server.fill(4)
    _dress(server)
    await _press(server, 1, _id(2, 1, 3, 4))
    before = server.nexon.total
    click = await _press(server, 1, _info(2, 1, 3, 4))
    turn = custom_ids(click.result)["다음 친구"]
    await _press(server, 1, turn, ephemeral=True)
    assert server.nexon.total == before and len(details) == 2


@pytest.mark.parametrize("why", ["값 없음", "그 월드에 없음"])
@pytest.mark.parametrize("users", [(2, 1), (2, 1, 4)])
async def test_the_friend_stands_alone_without_me(server, details, why, users):
    """버튼에 내가 담겨 있든 아니든 같다."""
    server.fill(4)
    _dress(server)
    if why == "값 없음":
        server.nexon.fail["o4"] = "OPENAPI00009"
    else:
        server.targets[Realm.MAIN].pop()
        server.join(4, 1, world=CHAL)
    click = await _press(server, 4, _info(*users), opened_by=1)
    assert _pairs(details) == [["별명2"]]
    said = click.result["embed"].description or ""
    assert ("별명4" in said) is (why == "값 없음")
    assert list(custom_ids(click.result)) == ["다음 친구"]


async def test_i_stand_alone_without_any_friend(server, details):
    server.fill(3)
    _dress(server)
    server.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00001"}
    click = await _press(server, 1, _info(2, 1, 3))
    assert _pairs(details) == [["별명1"]]
    assert "별명2 님" in click.result["embed"].description
    retry = {texts.RETRY: ids.retry_id(_info(2, 1, 3))}
    assert custom_ids(click.result) == BRAG | retry


async def test_retry_changes_the_notice_into_the_card(server, details):
    server.fill(3)
    for ocid in ("o1", "o2", "o3"):
        server.nexon.fail[ocid] = "OPENAPI00001"
    click = await _press(server, 1, _info(2, 1, 3))
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    [retry] = custom_ids(click.result).values()
    server.nexon.fail.clear()
    _dress(server)
    data._failed.clear()
    click = await _press(server, 1, retry, ephemeral=True, at=60)
    assert click.steps == ["defer", "edit"]
    assert _pairs(details) == [["별명2", "별명1"]]


async def test_nobody_with_a_value_leaves_only_retry(server, details):
    server.fill(2)
    server.nexon.fail |= {"o1": "OPENAPI00009", "o2": "OPENAPI00009"}
    click = await _press(server, 1, _info(2, 1))
    assert list(custom_ids(click.result)) == [texts.RETRY] and not details


async def test_an_error_is_a_new_message_too(server, monkeypatch):
    server.fill(2)
    _dress(server)

    def broken(*args, **kwargs):
        raise RuntimeError("x")

    monkeypatch.setattr(item_detail, "render_item_detail", broken)
    click = await _press(server, 1, _info(2, 1))
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == texts.BROKEN


async def test_gear_that_is_not_the_best_set_is_said(server, details):
    """본서버만. 챌린저스는 늘 지금 낀 장비라 적지 않는다."""
    server.fill(3)
    server.nexon.worn["o2"] = WORN  # 프리셋 번호가 없는 응답
    await _press(server, 1, None)
    click = await _press(server, 1, _info(2, 1, 3))
    said = click.result["embed"].description
    assert said == "별명2 님은 지금 낀 장비예요"
    server.nexon.worn["o1"] = WORN
    data._values.clear()
    click = await _press(server, 1, _info(2, 1, 3), at=60)
    said = click.result["embed"].description
    assert said == f"{texts.BRAG_BEFORE}\n별명2 님 외 1명은 지금 낀 장비예요"

    server.join(1, 1, world=CHAL)
    server.join(2, 2, world=CHAL)
    click = await _press(server, 1, _info(1, 2, spot="power:chal"), at=120)
    assert not click.result["embed"].description
    assert details[-1][2] == {"challengers"}


async def test_the_detail_does_not_wait_for_the_row(server, details):
    """줄 화면을 넘기는 중에 눌러도 열린다. 서로 다른 메시지라 덮지 않는다."""
    server.fill(2)
    _dress(server)
    row = Click(server, 1, _id(2, 1), opened_by=1)
    with limits.alone(row):
        click = await _press(server, 1, _info(2, 1))
    assert click.steps == ["send", "edit"] and details


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:info",
        _info(8, 9),
        _info(1, 2, slot="pick"),
        _info(1, 2, turn=1),  # 친구는 한 명뿐이다
        _info(1, 2, turn=-1),
        _info(1, 2) + ":x",
        _info(1, 2) + ":0:0",
    ],
)
async def test_unknown_details_are_buttons_that_are_gone(server, details, custom_id):
    server.fill(3)
    click = await _press(server, 1, custom_id)
    assert click.log[0][1].get("ephemeral") or click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    assert not details


# ── 간격과 시간 ─────────────────────────────────────────────────────────────


async def test_the_wait_counts_only_when_nexon_is_called(server, cards):
    server.fill(4)
    _dress(server)
    await _press(server, 1, _id(2, 1))
    click = await _press(server, 1, _id(2, 1), at=1)
    assert click.steps == ["defer", "edit"]
    click = await _press(server, 1, _id(3, 4), at=2)
    assert click.steps == ["defer", "followup"]
    assert "잠시 뒤에 다시 눌러 주세요" in click.result["embed"].description
    click = await _press(server, 1, _id(3, 4), at=13)
    assert click.steps == ["defer", "edit"]


async def test_slow_pictures_do_not_hold_the_table(server, cards, monkeypatch):
    server.fill(2)
    _dress(server)
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.05)
    server.nexon.picture_latency = 1.0
    await _press(server, 1, _id(2, 1))
    [person, _] = cards[0][1]
    assert person.image is None and person.gear.icon is None
    assert person.gear.star == 22


async def test_every_screen_that_is_drawn_is_counted(server, cards):
    """본인만 보는 것도 센다. 안내는 세지 않는다."""
    server.fill(3)
    _dress(server)
    await _press(server, 1, _id(2, 1))
    await _press(server, 3, _id(2, 1), opened_by=1)
    await _press(server, 1, "mm:compare:level:main")
    await _press(server, 1, _id(8, 9))
    assert server.counted["item_view"] == len(cards) == 2


async def test_the_equipment_of_the_power_card_needs_no_call(server, cards):
    """전투력 카드를 본 뒤의 `아이템` 은 그때 받은 장비를 쓴다."""
    server.fill(3)
    _dress(server)
    await _press(server, 1, None)
    before = server.nexon.total
    await _press(server, 1, _id(2, 1, 3))
    assert server.nexon.total == before
    assert cards[0][1][0].gear.star == 22


@pytest.mark.slow
@pytest.mark.parametrize("warm", [False, True], ids=["처음", "미리 받음"])
async def test_four_people_come_within_the_budget(server, warm):
    """`PRODUCT.md` 의 성능 예산 — 95% 3초. 올리는 시간 0.3초는 뺀다."""
    server.client = server.deps.nexon = server.nexon.client(throttle=0.02)
    server.fill(8)
    _dress(server)
    await _press(server, 6, None)
    if not warm:
        _forget_items()
    before = server.nexon.total
    server.nexon.latency = server.nexon.picture_latency = 0.3
    start = time.monotonic()
    click = await _press(server, 6, _id(2, 1, 3, 6))
    assert time.monotonic() - start < 2.7
    assert server.nexon.total == before + (0 if warm else 4)
    [picture] = files(click.result)
    assert picture.filename == "compare.webp"
