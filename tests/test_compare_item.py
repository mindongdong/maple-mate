"""`/비교` 카드의 `아이템` (#118)."""

from __future__ import annotations

import time

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.character.equipment_slots import SLOT_CHOICES
from maple_mate.compare import commands, data, ids, item
from maple_mate.registration.realm import Realm

from .compare_helpers import Click, custom_ids, files, labels

CHAL = Realm.CHALLENGERS


def _worn(slot: str, star: int = 0, potential=None, additional=None) -> dict:
    return {
        "item_name": slot,
        "item_equipment_slot": slot,
        "item_icon": f"https://open.api.nexon.com/static/{slot}",
        "starforce": str(star),
        "potential_option_grade": potential,
        "additional_potential_option_grade": additional,
    }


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


def _id(*users: int, screen="compare", spot="power:main", slot="main") -> str:
    return f"mm:item:{screen}:{spot}:{ids.pack_users(users)}:{slot}"


def _parts(message: dict) -> tuple[discord.ui.Select, discord.ui.Button]:
    menu, back = message["view"].children
    return menu, back


@pytest.fixture
def tables(monkeypatch):
    """그린 표 (부위들, 사람들, 표시)."""
    seen = []

    def render(slots, people, *, badge=None):
        seen.append((slots, people, badge))
        return b"PNG"

    monkeypatch.setattr(item, "render_items", render)
    return seen


def _names(table) -> list[str]:
    return [person.name for person in table[1]]


# ── 버튼 ────────────────────────────────────────────────────────────────────


async def test_the_podium_card_gives_the_podium_and_me(server):
    server.fill(8)
    click = await _press(server, 6, None)
    assert labels(click.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]
    # 시상대의 왼쪽부터, 나는 맨 뒤. 아래 줄의 위아래 친구는 없다.
    assert custom_ids(click.result)["아이템"] == _id(2, 1, 3, 6)
    click = await _press(server, 2, None, at=60)
    assert custom_ids(click.result)["아이템"] == _id(2, 1, 3)


async def test_the_level_card_gives_who_stands_there(server):
    server.fill(8)
    click = await _press(server, 6, "mm:compare:level:main")
    assert custom_ids(click.result)["아이템"] == _id(7, 6, 5, spot="level:main")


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


# ── 첫 화면 ─────────────────────────────────────────────────────────────────


async def test_weapon_secondary_and_emblem_come_first(server, tables):
    server.fill(8)
    _dress(server)
    server.nexon.worn["o3"] = WORN[:2]
    click = await _press(server, 6, _id(2, 1, 3, 6))
    assert click.steps == ["defer", "edit"]
    [table] = tables
    slots, people, badge = table
    assert (slots, badge) == (("무기", "보조무기", "엠블렘"), None)
    assert _names(table) == ["캐릭2", "캐릭1", "캐릭3", "캐릭6"]
    assert [p.mine for p in people] == [False, False, False, True]
    weapon, secondary, emblem = people[0].gears
    assert (weapon.star, weapon.potential, weapon.additional) == (
        22,
        "레전드리",
        "유니크",
    )
    assert (secondary.star, secondary.potential, secondary.additional) == (
        0,
        "유니크",
        None,
    )
    assert (emblem.star, emblem.potential) == (0, "레전드리")
    assert weapon.icon and people[0].image
    assert people[2].gears[1:] == [None, None]


async def test_someone_else_sees_the_same_people_alone(server, tables):
    server.fill(8)
    _dress(server)
    click = await _press(server, 8, _id(2, 1, 3, 6), opened_by=6)
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    assert _names(tables[0]) == ["캐릭2", "캐릭1", "캐릭3", "캐릭6"]
    assert not any(person.mine for person in tables[0][1])


async def test_the_other_world_has_its_mark(server, tables):
    server.fill(2)
    server.join(1, 1, world=CHAL)
    server.join(2, 2, world=CHAL)
    _dress(server)
    await _press(server, 1, _id(1, 2, spot="power:chal"))
    assert tables[0][2] == "챌린저스"
    assert server.nexon.calls["o1c"] and not server.nexon.calls["o1"]


async def test_without_a_world_the_main_character_comes_first(server, tables):
    """강화 운은 월드를 나누지 않는다."""
    server.fill(2)
    server.join(2, 1, world=CHAL)
    server.join(3, 1, world=CHAL)
    _dress(server)
    click = await _press(server, 1, _id(2, 3, spot="luck:-"))
    assert click.steps == ["defer", "edit"]
    assert server.nexon.calls["o2"] and server.nexon.calls["o3c"]
    assert not server.nexon.calls["o2c"]
    assert tables[0][2] is None
    assert _parts(click.result)[1].custom_id == "mm:compare:luck:-"


# ── 다른 부위 ───────────────────────────────────────────────────────────────


def test_the_menu_covers_every_slot():
    main, *others = item.SLOTS.values()
    assert main == ("무기", "보조무기", "엠블렘")
    assert [slot for [slot] in others] == [s for s in SLOT_CHOICES if s not in main]


async def test_the_menu_and_the_way_back(server, tables):
    server.fill(3)
    _dress(server)
    click = await _press(server, 1, _id(2, 1, 3))
    menu, back = _parts(click.result)
    assert menu.placeholder == "다른 부위 고르기"
    assert menu.custom_id == _id(2, 1, 3, slot="pick")
    assert len(menu.options) == 22
    assert menu.options[0].label == "무기·보조무기·엠블렘"
    assert not any(option.default for option in menu.options)
    assert (back.label, back.custom_id) == ("돌아가기", "mm:compare:power:main")
    assert back.style is discord.ButtonStyle.secondary

    pair = _id(3, 1, screen="pair", spot="level:main")
    click = await _press(server, 1, pair, at=60)
    back = _parts(click.result)[1]
    assert back.custom_id == ids.pair_id("level", Realm.MAIN, (3, 1))


async def test_picking_a_slot_does_not_call_nexon_again(server, tables):
    server.fill(3)
    _dress(server)
    await _press(server, 1, None)
    _forget_items()
    before = server.nexon.total
    await _press(server, 1, _id(2, 1, 3))
    assert server.nexon.total == before + 3  # 한 사람에 한 번
    for at, slot in enumerate(("hat", "cape", "main", "hat")):
        click = await _press(server, 1, _id(2, 1, 3, slot="pick"), slot, at=at)
        assert click.steps == ["defer", "edit"]
    assert server.nexon.total == before + 3
    assert [slots for slots, *_ in tables[1:3]] == [("모자",), ("망토",)]
    assert tables[-1][1][0].gears[0].star == 17
    menu = _parts(click.result)[0]
    assert [option.label for option in menu.options if option.default] == ["모자"]


async def test_retry_opens_the_picked_slot(server, tables):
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
    assert tables[0][0] == ("모자",)


# ── 빠지는 사람 ─────────────────────────────────────────────────────────────


async def test_a_friend_nexon_cannot_give_is_explained(server, tables):
    server.fill(3)
    _dress(server)
    server.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00009"}
    click = await _press(server, 1, _id(2, 1, 3))
    assert _names(tables[0]) == ["캐릭1"]
    assert click.result["embed"].description.split("\n") == [
        "별명3 님은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요",
        "별명2 님 기록은 지금 불러올 수 없어요",
    ]


async def test_people_who_are_not_here_are_left_out_quietly(server, tables):
    """참여를 취소했거나, 서버를 떠났거나, 다른 서버의 사람."""
    server.fill(4)
    _dress(server)
    server.targets[Realm.MAIN].pop()
    del server.members[3]
    click = await _press(server, 1, _id(4, 1, 3, 999))
    assert _names(tables[0]) == ["캐릭1"]
    assert not click.result["embed"].description
    assert server.nexon.calls.keys() == {"o1"}


async def test_people_outside_the_comparison_see_only_a_notice(server, tables):
    server.fill(3)
    click = await _press(server, 99, _id(2, 1, 3), opened_by=1)
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert not tables and server.nexon.total == 0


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
        _id(1, 2, spot="union:main"),
        _id(1, 2, spot="power:mars"),
        _id(1, 2, slot="무기"),
        _id(1, 2) + ":x",
        "mm:item:compare:power:main:-1:main",
    ],
)
async def test_unknown_values_are_buttons_that_are_gone(server, tables, custom_id):
    server.fill(3)
    click = await _press(server, 1, custom_id)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    assert not tables


async def test_a_picked_value_outside_the_menu_is_refused(server, tables):
    server.fill(3)
    click = await _press(server, 1, _id(1, 2, slot="pick"), "pick")
    assert click.steps == ["defer", "followup"]
    assert not tables


# ── 간격과 시간 ─────────────────────────────────────────────────────────────


async def test_the_wait_counts_only_when_nexon_is_called(server, tables):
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


async def test_slow_pictures_do_not_hold_the_table(server, tables, monkeypatch):
    server.fill(2)
    _dress(server)
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.05)
    server.nexon.picture_latency = 1.0
    await _press(server, 1, _id(2, 1))
    [person, _] = tables[0][1]
    assert person.image is None and person.gears[0].icon is None
    assert person.gears[0].star == 22


async def test_the_equipment_of_the_power_card_needs_no_call(server, tables):
    """전투력 카드를 본 뒤의 `아이템` 은 그때 받은 장비를 쓴다."""
    server.fill(3)
    _dress(server)
    await _press(server, 1, None)
    before = server.nexon.total
    await _press(server, 1, _id(2, 1, 3))
    assert server.nexon.total == before
    assert tables[0][1][0].gears[0].star == 22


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
    assert picture.filename == "compare.png"
