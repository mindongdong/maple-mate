"""소식의 `내 것과 비교` (#292)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.status import Missing
from maple_mate.character.combat_power import Rate
from maple_mate.compare import data, gear, ids, item
from maple_mate.registration.realm import Realm

from .compare_helpers import (
    Click,
    custom_ids,
    files,
    forget_limits,
    labels,
    remember_powers,
)

CHAL = Realm.CHALLENGERS
HAT, RING = "앱솔랩스 헬름", "마이스터링"
SETTINGS = "mm:me:home"


def _worn(slot: str, name: str, star: int = 0, potential=None, **more) -> dict:
    return {
        "item_name": name,
        "item_equipment_slot": slot,
        "item_icon": f"https://open.api.nexon.com/static/{slot}",
        "starforce": str(star),
        "potential_option_grade": potential,
        "potential_option_1": potential and "STR +12%",
    } | more


def _wear(server, user: int, *worn: dict, world: Realm = Realm.MAIN, **presets) -> None:
    """지금 낀 것이 1번 프리셋이다. presets = `p2` 처럼 다른 프리셋."""
    ocid = f"o{user}{'c' if world is CHAL else ''}"
    server.nexon.gear[ocid] = {
        "character_class": "히어로",
        "preset_no": 1,
        "item_equipment": list(worn),
        "item_equipment_preset_1": list(worn),
    } | {f"item_equipment_preset_{key[1:]}": got for key, got in presets.items()}


def _id(user: int = 2, feat="s22", name=HAT, world=Realm.MAIN, ocid=None) -> str:
    ocid = ocid or f"o{user}{'c' if world is CHAL else ''}"
    return ids.gear_id(world, user, feat, ocid, name)


async def _press(server, user: int, custom_id: str, **kwargs) -> Click:
    """소식에서 누른다. 새로 뜬 봇이 받는다."""
    click = Click(server, user, custom_id, **kwargs)
    click.message.components = []
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


def _later(minutes: float) -> None:
    """그만큼 시간이 지났다. 받아 둔 값이 낡는다."""
    for store in (data._values, data._failed):
        for key, got in store.items():
            store[key] = got._replace(at=got.at - timedelta(minutes=minutes))
    forget_limits()


def _said(click: Click) -> list[str]:
    return (click.result["embed"].description or "").split("\n")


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


@pytest.fixture
def town(server):
    """2번이 22성 모자를 띄웠고 1번과 3번도 모자를 꼈다."""
    server.fill(3)
    for user, star in ((1, 18), (2, 22), (3, 17)):
        _wear(server, user, _worn("모자", HAT, star, "유니크"))
    remember_powers(server)
    return server


# ── 친구가 누름 ─────────────────────────────────────────────────────────────


async def test_a_friend_sees_the_one_in_the_news_and_me(town, cards):
    click = await _press(town, 3, _id())
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    [(slot, people, marks)] = cards
    assert (slot, marks) == ("모자", set())
    assert [(p.owner, p.gear.star) for p in people] == [
        ("별명2", 22),
        ("별명3", 17),
    ]
    assert _said(click) == ["별명2 님이 22성에 성공한 모자예요"]


async def test_the_message_never_changes_even_for_who_opened_it(town, cards):
    click = await _press(town, 3, _id(), opened_by=3)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True and cards


async def test_the_buttons_go_on_from_there(town, cards):
    for user in (2, 3):
        hat = _worn("모자", HAT, 22)
        _wear(town, user, hat, _worn("무기", "검"), _worn("벨트", "벨트"))
    click = await _press(town, 3, _id())
    assert labels(click.result, 1) == ["이전", "다음", "자세히", "비교하기"]
    to = custom_ids(click.result)
    assert to["다음"] == "mm:item:news:power:main:2:belt"
    assert to["자세히"] == "mm:info:news:power:main:2:hat"
    assert to["비교하기"] == "mm:compare:power:main"
    blue = [b.label for b in click.result["view"].children[1:] if b.style.value == 1]
    assert blue == ["다음"]

    turned = await _press(town, 3, to["다음"], ephemeral=True, at=1)
    assert turned.steps == ["defer", "edit"]
    assert (cards[1][0], _names(cards[1])) == ("벨트", ["별명2", "별명3"])
    assert labels(turned.result, 1) == ["이전", "다음", "자세히", "비교하기"]
    assert _said(turned) == [""]
    detail = await _press(town, 3, to["자세히"], ephemeral=True, at=2)
    assert detail.steps == ["send", "edit"]
    back = await _press(town, 3, to["비교하기"], ephemeral=True, at=3)
    assert back.steps == ["defer", "edit"] and "전투력" in labels(back.result)


@pytest.mark.parametrize("why", ["값 없음", "그 월드에 없음", "끼지 않음"])
async def test_without_my_gear_only_the_hero_is_there(town, cards, why):
    if why == "값 없음":
        town.nexon.fail["o3"] = "OPENAPI00009"
    elif why == "그 월드에 없음":
        town.targets[Realm.MAIN].pop()
        town.join(3, 1, world=CHAL)
    else:
        _wear(town, 3, _worn("무기", "검"))
    click = await _press(town, 3, _id())
    first = "별명2 님이 22성에 성공한 모자예요"
    if why == "끼지 않음":
        assert _names(cards[0]) == ["별명2", "별명3"]
        assert cards[0][1][1].gear is None
        assert cards[0][1][1].empty == texts.CARD_NOT_WORN
        assert _said(click) == [first]
        return
    assert _names(cards[0]) == ["별명2"]
    missing = Missing.NOT_UPDATED.value.format(who="별명3 님")
    assert _said(click) == ([missing, first] if why == "값 없음" else [first])


@pytest.mark.parametrize(
    ("feat", "slot", "said"),
    [
        ("s22", "반지3", "별명2 님이 22성에 성공한 반지예요"),
        ("s22", "펜던트2", "별명2 님이 22성에 성공한 펜던트예요"),
        ("p", "엠블렘", "별명2 님이 레전드리를 띄운 엠블렘이에요"),
        ("p", "장갑", "별명2 님이 레전드리를 띄운 장갑이에요"),
        ("a", "기계 심장", "별명2 님이 레전드리를 띄운 기계 심장이에요"),
    ],
)
async def test_the_words_under_the_card(town, cards, feat, slot, said):
    more = {"additional_potential_option_grade": "레전드리"}
    _wear(town, 2, _worn(slot, HAT, 22, "레전드리", **more))
    click = await _press(town, 3, _id(feat=feat))
    assert cards[0][0] == slot and _said(click) == [said]


async def test_a_name_cannot_decorate_the_words(town, cards):
    town.members[2] = "**@everyone**"
    click = await _press(town, 3, _id())
    assert "@everyone" not in _said(click)[0] and "\\*\\*" in _said(click)[0]


async def test_the_challengers_news_opens_that_world(town, cards):
    town.join(2, 5, world=CHAL)
    town.join(3, 4, world=CHAL)
    for user in (2, 3):
        _wear(town, user, _worn("모자", HAT, 22), world=CHAL)
    click = await _press(town, 3, _id(world=CHAL))
    assert cards[0][2] == {"challengers"}
    assert custom_ids(click.result)["비교하기"] == "mm:compare:power:chal"
    assert town.nexon.calls.keys() == {"o2c", "o3c"}


# ── 넥슨의 값이 소식보다 늦음 ───────────────────────────────────────────────


async def test_gear_from_before_the_news_is_not_used(town, cards):
    """소식 앞에 미리 받아 둔 21성은 쓰지 않는다. 주인공만 한 번 새로 받는다."""
    _wear(town, 2, _worn("모자", HAT, 21, "유니크"))
    await _press(town, 3, "mm:item:compare:power:main:2:hat")
    _later(10)
    _wear(town, 2, _worn("모자", HAT, 22, "유니크"))
    before = town.nexon.calls.copy()
    click = await _press(town, 3, _id(), posted=5)
    assert town.nexon.calls - before == {"o2": 1}
    assert [p.gear.star for p in cards[-1][1]] == [22, 17]
    assert texts.GEAR_SOON not in _said(click)
    # 뒤에 누른 사람은 그 값을 쓴다
    before = town.nexon.calls["o2"]
    await _press(town, 1, _id(), posted=5)
    assert town.nexon.calls["o2"] == before


@pytest.mark.parametrize(
    ("posted", "star", "note"),
    [(1, 22, texts.GEAR_SOON), (59, 22, texts.GEAR_SOON), (61, 21, texts.GEAR_NOW)],
)
async def test_stars_that_are_not_there_yet(town, cards, posted, star, note):
    """한 시간 안에는 소식의 별, 그 뒤에는 받은 값. 옛 소식이 거짓을 말하지 않는다."""
    _wear(town, 2, _worn("모자", HAT, 21, "유니크"))
    click = await _press(town, 3, _id(), posted=posted)
    assert cards[0][1][0].gear.star == star
    assert _said(click) == ["별명2 님이 22성에 성공한 모자예요", note]


@pytest.mark.parametrize(("feat", "at"), [("p", 0), ("a", 1)])
async def test_a_grade_that_is_not_there_yet(town, cards, feat, at):
    _wear(town, 2, _worn("모자", HAT, 17, "유니크", potential_option_2="STR +12"))
    click = await _press(town, 3, _id(feat=feat))
    seen = cards[0][1][0].gear
    grades = [seen.potential, seen.additional]
    assert grades == (["레전드리", None] if feat == "p" else ["유니크", "레전드리"])
    # 새 옵션은 모른다. 내 줄의 합은 그대로다
    assert seen.total == seen.flat == () and cards[0][1][1].gear.total
    assert _said(click)[1] == texts.GEAR_SOON
    later = await _press(town, 3, _id(feat=feat), posted=90, at=60)
    seen = cards[1][1][0].gear
    assert (seen.potential, seen.additional) == ("유니크", None)
    assert (seen.total, seen.flat) == (("STR 12%",), ("STR 12",))
    assert _said(later)[1] == texts.GEAR_NOW


async def test_more_stars_than_the_news_are_just_shown(town, cards):
    _wear(town, 2, _worn("모자", HAT, 23))
    click = await _press(town, 3, _id())
    assert cards[0][1][0].gear.star == 23 and len(_said(click)) == 1


async def test_the_words_about_the_star_are_not_cut_off(town, cards):
    """장애 안내와 빠진 사람의 이유가 겹쳐 석 줄이 차도, 별을 소식의 값으로 고쳤다는 말은 남는다."""
    _wear(town, 2, _worn("모자", HAT, 21))
    await _press(town, 1, _id())
    _later(60)
    town.nexon.fail |= {"o2": "OPENAPI00010", "o3": "OPENAPI00010"}
    click = await _press(town, 3, _id())
    assert cards[-1][1][0].gear.star == 22
    outage, missing, soon = _said(click)
    assert outage in (texts.COMPARE_UNAVAILABLE, texts.COMPARE_MAINTENANCE)
    assert "별명3" in missing and soon == texts.GEAR_SOON


async def test_the_value_from_the_waiting_hour_is_not_the_record_now(town, cards):
    """소식 뒤 20분에 받은 21성을 61분에 `지금 기록된 값` 이라고 하지 않는다."""
    _wear(town, 2, _worn("모자", HAT, 21))
    await _press(town, 3, _id(), posted=20)
    _later(35)
    _wear(town, 2, _worn("모자", HAT, 22))
    click = await _press(town, 3, _id(), posted=61)
    assert cards[-1][1][0].gear.star == 22 and len(_said(click)) == 1


async def test_days_later_the_news_still_opens(town, cards):
    click = await _press(town, 3, _id(), posted=60 * 24 * 5)
    assert _names(cards[0]) == ["별명2", "별명3"]
    assert _said(click) == ["별명2 님이 22성에 성공한 모자예요"]
    before = town.nexon.total
    await _press(town, 3, _id(), posted=60 * 24 * 5, at=30)
    assert town.nexon.total == before


async def test_turning_back_shows_what_nexon_gave(town, cards):
    _wear(town, 2, _worn("모자", HAT, 21), _worn("무기", "검"))
    click = await _press(town, 3, _id())
    turned = await _press(town, 3, custom_ids(click.result)["다음"], ephemeral=True)
    await _press(town, 3, custom_ids(turned.result)["다음"], ephemeral=True)
    assert [slot for slot, *_ in cards] == ["모자", "무기", "모자"]
    assert [card[1][0].gear.star for card in cards] == [22, 0, 21]


# ── 어느 장비인지 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("stars", "slot", "star"),
    [((17, 22), "반지3", 22), ((22, 17), "반지1", 22), ((17, 21), "반지3", 22)],
)
async def test_of_two_same_rings_the_one_with_the_stars(town, cards, stars, slot, star):
    rings = [_worn(s, RING, n) for s, n in zip(("반지1", "반지3"), stars, strict=True)]
    _wear(town, 2, *rings)
    await _press(town, 3, _id(name=RING))
    assert (cards[0][0], cards[0][1][0].gear.star) == (slot, star)


async def test_of_two_same_rings_the_one_with_the_grade(town, cards):
    """레전드리 소식에는 별이 없다. 별이 높은 반지가 아니라 등급이 오른 반지다."""
    _wear(
        town,
        2,
        _worn("반지1", RING, 22, "유니크"),
        _worn("반지2", RING, 17, "레전드리"),
    )
    click = await _press(town, 3, _id(feat="p", name=RING))
    assert cards[0][0] == "반지2" and len(_said(click)) == 1


async def test_gear_in_another_preset_is_found(town, cards):
    """보스 세팅에만 낀 것. 그 줄만 바꾸고, 다른 모자를 펼칠 `자세히` 는 없다."""
    _wear(
        town,
        2,
        _worn("모자", "사냥 모자", 10),
        _worn("무기", "검"),
        p2=[_worn("모자", HAT, 22)],
    )
    click = await _press(town, 3, _id())
    assert (cards[0][0], cards[0][1][0].gear.name) == ("모자", HAT)
    assert labels(click.result, 1) == ["다음", "비교하기"]
    assert _said(click) == ["별명2 님이 22성에 성공한 모자예요"]


async def test_gear_in_another_preset_is_converted(town, cards):
    """전투력 합계에 없는 장비도 받아 둔 교환비로 바꾼다 (#403)."""
    got = data._values["power", "o2"]
    rate = Rate(("STR",), 280, {"STR": 1.0, "올스탯": 1.1}, {"STR": 0.1})
    data._values["power", "o2"] = got._replace(value=replace(got.value, rate=rate))
    found = _worn("모자", HAT, 22, "유니크", potential_option_2="올스탯 +6%")
    _wear(town, 2, _worn("모자", "다른 모자"), p2=[found])
    click = await _press(town, 3, _id())
    hero, me = cards[0][1]
    assert (hero.gear.total, hero.gear.flat) == (("STR 19%급",), ())
    assert me.gear.total == ("STR 12%",)
    assert _said(click)[-1] == texts.COMPARE_ITEM_WORTH
    # 등급을 소식의 값으로 고친 줄은 합을 모른다. 풀이도 없다
    click = await _press(town, 3, _id(feat="p"), at=60)
    assert cards[1][1][0].gear.total == ()
    assert texts.COMPARE_ITEM_WORTH not in _said(click)


async def test_gear_that_is_now_worn_is_said(town, cards):
    """막 뜬 봇은 전투력을 계산한 세팅을 모른다. 다른 세팅에서 찾은 것은 지금 낀 장비가 아니다."""
    data._values.clear()
    now = "님은 지금 낀 장비예요"
    click = await _press(town, 3, _id())
    assert _said(click)[1:] == [f"별명2 님 외 1명은 {now.split(' ', 1)[1]}"]
    _wear(town, 2, _worn("모자", "사냥 모자", 10), p2=[_worn("모자", HAT, 22)])
    data._values.clear()
    click = await _press(town, 3, _id(), at=60)
    assert _said(click)[1:] == [f"별명3 {now}"]


@pytest.mark.parametrize("why", ["바꿈", "대표를 바꿈", "월드를 옮김"])
async def test_gear_that_is_gone_is_told(town, cards, why):
    if why == "바꿈":  # 팔았거나 파괴됐다
        _wear(town, 2, _worn("모자", "다른 모자", 22))
    [me] = [t for t in town.targets[Realm.MAIN] if t.discord_user_id == 2]
    if why != "바꿈":
        town.targets[Realm.MAIN].remove(me)
    if why == "대표를 바꿈":  # 다른 캐릭터가 같은 이름의 모자를 꼈다
        town.targets[Realm.MAIN].append(replace(me, ocid="new"))
        town.nexon.gear["new"] = town.nexon.gear["o2"]
    if why == "월드를 옮김":
        town.join(2, 1, world=CHAL)
    click = await _press(town, 3, _id())
    assert _said(click) == ["별명2 님은 지금 이 아이템을 끼고 있지 않아요"]
    assert custom_ids(click.result) == {"비교하기": "mm:compare:power:main"}
    assert click.result["view"].children[0].style is discord.ButtonStyle.primary
    assert not cards


@pytest.mark.parametrize("why", ["참여를 취소함", "서버를 떠남"])
async def test_a_hero_who_left_is_not_named(town, cards, why):
    if why == "참여를 취소함":
        town.targets[Realm.MAIN].pop(1)
    else:
        del town.members[2]
    click = await _press(town, 3, _id())
    assert _said(click) == ["이 소식의 주인공은 지금 참여하고 있지 않아요"]
    assert custom_ids(click.result) == {"비교하기": "mm:compare:power:main"}
    assert not cards and town.nexon.total == 0


# ── 주인공이 누름 ───────────────────────────────────────────────────────────


async def test_the_hero_sees_the_top_three_without_new_powers(server, cards):
    server.fill(6)
    for user in range(1, 7):
        _wear(server, user, _worn("모자", HAT, 22))
    remember_powers(server)
    await _press(server, 1, "mm:item:compare:power:main:2.3.4.5:hat")
    cards.clear()
    _later(1)
    before = server.nexon.calls.copy()
    click = await _press(server, 5, _id(5), posted=0.5)
    assert _names(cards[0]) == ["별명1", "별명2", "별명3", "별명5"]
    assert server.nexon.calls - before == {"o5": 1}
    assert _said(click) == ["별명5 님이 22성에 성공한 모자예요", texts.BRAG_BEFORE]
    assert custom_ids(click.result)["자세히"].endswith(":1.2.3.5:hat")
    await _press(server, 2, _id(2), posted=0.5)
    assert _names(cards[1]) == ["별명1", "별명2", "별명3"]


async def test_without_any_power_the_hero_sees_the_first_three(server, cards):
    """봇이 막 다시 떴다. 한 사람에 장비 한 번씩만 부른다."""
    server.fill(6)
    for user in range(1, 7):
        _wear(server, user, _worn("모자", HAT, 22))
    await _press(server, 6, _id(6))
    assert _names(cards[0]) == ["별명1", "별명2", "별명3", "별명6"]
    assert server.nexon.total == 4 + 4  # 장비와 그림 주소


# ── 볼 수 없는 사람, 넥슨 장애 ──────────────────────────────────────────────


async def test_someone_without_a_key_sees_the_way_in(town, cards):
    click = await _press(town, 99, _id())
    assert _said(click) == [texts.COMPARE_NO_KEY]
    assert list(custom_ids(click.result)) == ["시작하기"]
    assert not cards and town.nexon.total == 0


async def test_someone_not_joined_sees_no_friend(town, cards):
    town.has_key.add(50)
    click = await _press(town, 50, _id())
    assert _said(click) == [texts.COMPARE_NOT_JOINED]
    assert labels(click.result) == [texts.START_JOIN]
    assert not cards


@pytest.mark.parametrize("last", [True, False], ids=["마지막 값", "값 없음"])
async def test_nexon_is_down(town, cards, last):
    _wear(town, 2, _worn("모자", HAT, 21))
    if last:
        await _press(town, 3, _id())
        cards.clear()
        _later(90)
    town.nexon.fail |= dict.fromkeys(("o1", "o2", "o3"), "OPENAPI00001")
    click = await _press(town, 3, _id(), posted=90)
    assert _said(click)[0] == texts.COMPARE_UNAVAILABLE
    if last:
        assert cards[0][2] == {"stale"} and texts.GEAR_NOW not in _said(click)
    else:
        assert not cards
    # `다시 시도` 는 답에 달린다. 그 답이 방금 올라왔어도 소식은 90분 전 것이다
    retry = custom_ids(click.result)[texts.RETRY]
    assert len(retry) <= 100
    town.nexon.fail.clear()
    data._failed.clear()
    click = await _press(town, 3, retry, ephemeral=True, posted=0, at=60)
    assert click.steps == ["defer", "edit"]
    assert cards[-1][1][0].gear.star == 21 and _said(click)[1] == texts.GEAR_NOW


async def test_an_old_value_does_not_say_it_is_not_worn(town, cards):
    """장애라 소식 앞의 값만 있다. 거기에 없다고 지금 끼지 않은 것은 아니다."""
    _wear(town, 2, _worn("모자", "사냥 모자", 10))
    await _press(town, 3, "mm:item:compare:power:main:2.3:hat")
    cards.clear()
    _later(30)
    town.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00001"}
    click = await _press(town, 3, _id())
    assert _said(click) == [texts.COMPARE_UNAVAILABLE] and not cards
    assert list(custom_ids(click.result)) == [texts.RETRY]


async def test_too_often_keeps_the_time_of_the_news(town, cards):
    """간격에 걸린 안내의 `다시 시도` 도 소식의 시각을 안다."""
    _wear(town, 1, _worn("모자", HAT, 22))
    await _press(town, 3, _id())
    _wear(town, 2, _worn("모자", HAT, 21))
    data._values.clear()
    click = await _press(town, 3, _id(1), posted=300, message_id=78, at=1)
    assert "잠시 뒤에" in _said(click)[0]
    retry = custom_ids(click.result)[texts.RETRY]
    _wear(town, 1, _worn("모자", HAT, 21))
    click = await _press(town, 3, retry, ephemeral=True, posted=0, at=60)
    assert cards[-1][1][0].gear.star == 21 and _said(click)[1] == texts.GEAR_NOW


async def test_the_news_is_never_later_than_the_pressed_message(town, cards):
    """적힌 시각이 누른 메시지보다 뒤면 메시지의 시각으로 본다. 받아 둔 값이 있으면 넥슨에 다시 묻지 않는다."""
    await _press(town, 3, _id(), posted=30)
    asked = town.nexon.calls["o2"]
    tomorrow = ids.stamp(
        _id().split(":")[2:], datetime.now(timezone.utc) + timedelta(days=1)
    )
    for _ in range(2):
        _later(1)
        click = await _press(town, 3, f"mm:gear:{':'.join(tomorrow)}", posted=30)
        assert files(click.result)
    assert town.nexon.calls["o2"] == asked


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:gear",
        "mm:gear:main:2:s22",
        "mm:gear:-:2:s22:abcdef",
        "mm:gear:main:2.3:s22:abcdef",
        "mm:gear:main:2:x:abcdef",
        "mm:gear:main:2:b2:abcdef",
        "mm:gear:main:2:s2:abcdef",
        "mm:gear:main:2:s22:모자",
        "mm:gear:main:2:s22:abcdef:zzzzzzzz",
        "mm:gear:main:2:s22:abcdef:1:1",
    ],
)
async def test_unknown_values_are_buttons_that_are_gone(town, cards, custom_id):
    click = await _press(town, 3, custom_id)
    assert click.steps == ["send", "edit"]
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"
    assert not cards


# ── 사용 지표 ───────────────────────────────────────────────────────────────


async def test_a_press_is_counted_as_news_and_as_this(town, cards):
    click = await _press(town, 3, _id())
    assert town.counted == {"item_view": 1, "news_reaction": 1, "item_news": 1}
    await _press(town, 3, custom_ids(click.result)["자세히"], ephemeral=True, at=1)
    del town.members[2]
    await _press(town, 3, _id(), at=2)  # 안내만 나와도 누른 것이다
    assert town.counted == {"item_view": 1, "news_reaction": 2, "item_news": 2}


# ── 찾기 ────────────────────────────────────────────────────────────────────


def test_the_key_is_the_same_after_a_restart():
    assert ids.gear_key("o2", HAT) == "e75d64"
    assert ids.gear_key("o3", HAT) != ids.gear_key("o2", HAT)


def test_the_longest_id_fits():
    made = ids.gear_id(CHAL, 2**64 - 1, "s30", "o" * 32, "가" * 50)
    assert len(ids.retry_id(made)) <= 43
    now = data.datetime.now(data.KST)
    stamped = ids.stamp(made.split(":")[2:], now)
    assert ids.read_gear(stamped) and ids.stamp(stamped, now) == stamped


def test_the_waiting_time_is_longer_than_a_value_lasts():
    assert gear.SOON > data.FRESH
