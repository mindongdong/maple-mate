"""아이템 자랑하기 (#293) — 무엇이 누구의 이름으로 채널에 올라가는지, 올라가면 안 되는 때."""

from __future__ import annotations

import asyncio
import re
from dataclasses import replace
from datetime import timedelta

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.canvas import MUTED, SIZE_NAME, SIZE_TITLE, SIZE_VALUE
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.item_brag_card import render_brag
from maple_mate.bot.item_compare_card import Gear, Wearer
from maple_mate.bot.names import safe_name
from maple_mate.compare import brag, data, ids, item
from maple_mate.news.rules import DAY_START_HOUR
from maple_mate.registration.realm import Realm

from .card_helpers import opened, text_boxes
from .card_helpers import texts as drawn_texts
from .compare_helpers import (
    WRITERS,
    Click,
    custom_ids,
    files,
    forget_limits,
    labels,
    remember_powers,
)

CHAL = Realm.CHALLENGERS
HAT, RING = "앱솔랩스 헬름", "리스트레인트 링"
BRAG = "mm:brag:main:hat"
DAY = 86_400


def _worn(slot: str, name: str, star: int = 0, potential=None, **more) -> dict:
    return {
        "item_name": name,
        "item_equipment_slot": slot,
        "item_icon": f"https://open.api.nexon.com/static/{slot}",
        "starforce": str(star),
        "potential_option_grade": potential,
    } | more


def _wear(server, user: int, *worn: dict, world: Realm = Realm.MAIN) -> None:
    ocid = f"o{user}{'c' if world is CHAL else ''}"
    server.nexon.gear[ocid] = {
        "character_class": "히어로",
        "preset_no": 1,
        "item_equipment": list(worn),
        "item_equipment_preset_1": list(worn),
    }


def _forget() -> None:
    """받아 둔 장비가 낡아 다시 받는다."""
    for key in [key for key in data._values if key[0] == "item"]:
        del data._values[key]
    forget_limits()


async def _press(server, user: int, custom_id: str = BRAG, **kwargs) -> Click:
    """본인만 보는 화면에서 누른다. 새로 뜬 봇이 받는다."""
    click = Click(server, user, custom_id, **({"ephemeral": True} | kwargs))
    click.message.components = []
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


def _posts(click: Click) -> list[dict]:
    """채널에 공개로 올라간 글. 첫 답은 늘 본인만 보는 것이다."""
    assert click.log[0][0] == "defer" or click.log[0][1]["ephemeral"] is True
    return [
        kwargs
        for name, kwargs in click.log
        if name == "followup" and not kwargs.get("ephemeral")
    ]


def _said(click: Click) -> str:
    return click.result["embed"].description or ""


@pytest.fixture
def town(server):
    """셋 다 모자를 꼈고 2번만 특수 반지도 꼈다."""
    server.fill(3)
    for user, star in ((1, 18), (2, 22), (3, 17)):
        _wear(server, user, _worn("모자", HAT, star, "유니크"))
    ring = _worn("반지3", RING, special_ring_level=4)
    _wear(server, 2, _worn("모자", HAT, 22, "레전드리"), ring)
    remember_powers(server)
    return server


@pytest.fixture
def cards(monkeypatch):
    """채널에 올릴 카드 (사람, 챌린저스인지)."""
    seen = []

    def render(person, *, challengers):
        seen.append((person, challengers))
        return b"PNG"

    monkeypatch.setattr(brag, "render_brag", render)
    return seen


# ── 버튼이 나오는 곳 ────────────────────────────────────────────────────────


def _info(*users: int, slot="hat", world=Realm.MAIN) -> str:
    return ids.info_id("compare", "power", world, users, slot)


def _button(click: Click) -> discord.ui.Button | None:
    found = [
        b for b in click.result["view"].children if b.custom_id.startswith("mm:brag:")
    ]
    return found[0] if found else None


async def test_the_detail_ends_with_it_and_says_what_will_be_seen(town):
    """누르면 바로 올라가므로, 누르기 전에 어디에 무엇이 보이는지 카드 밑에 적혀 있다."""
    click = await _press(town, 2, _info(1, 2, 3))
    assert labels(click.result) == ["다음 친구", "내 모자 자랑하기"]
    button = _button(click)
    assert (button.custom_id, button.row) == (BRAG, 0)
    assert button.style is discord.ButtonStyle.primary
    assert _said(click) == texts.BRAG_BEFORE
    for word in ("이 채널의 모두", "별명", "캐릭터", "장비"):
        assert word in texts.BRAG_BEFORE


async def test_the_words_before_stay_when_friends_are_missing(town):
    """글은 세 줄까지다. 빠진 친구의 이유가 두 줄이어도 밀려나지 않는다."""
    town.join(4, 1)
    town.nexon.fail |= {"o1": "OPENAPI00009", "o4": "OPENAPI00001"}
    data._values.clear()
    click = await _press(town, 2, _info(1, 2, 3, 4))
    lines = _said(click).split("\n")
    assert len(lines) == 3 and lines[-1] == texts.BRAG_BEFORE
    assert labels(click.result)[-2:] == ["내 모자 자랑하기", texts.RETRY]
    blue = [b.label for b in click.result["view"].children if b.style.value == 1]
    assert blue == ["내 모자 자랑하기"]


async def test_the_name_has_no_number(town):
    click = await _press(town, 2, _info(1, 2, slot="ring3"))
    assert _button(click).label == "내 반지 자랑하기"
    assert _button(click).custom_id == "mm:brag:main:ring3"


async def test_the_luck_card_has_no_world_but_the_button_does(town):
    """강화 운에서 열면 월드가 없다. 챌린저스 캐릭터만 있는 나는 챌린저스다."""
    town.join(4, 1, world=CHAL)
    _wear(town, 4, _worn("모자", HAT, 20), world=CHAL)
    click = await _press(town, 4, ids.info_id("compare", "luck", None, (1, 4), "hat"))
    assert _button(click).custom_id == "mm:brag:chal:hat"


@pytest.mark.parametrize(
    "why", ["그 줄에 없음", "끼지 않음", "내 값 없음", "권한 없음"]
)
async def test_the_detail_without_it(town, why):
    user, more = 3, {}
    if why == "그 줄에 없음":
        town.targets[Realm.MAIN].pop()
        town.join(3, 1, world=CHAL)
    elif why == "끼지 않음":
        _wear(town, 3, _worn("무기", "검"))
    elif why == "내 값 없음":
        town.nexon.fail["o3"] = "OPENAPI00009"
    else:
        more["writes"] = False
    click = await _press(town, user, _info(1, 2), **more)
    assert files(click.result) and _button(click) is None
    assert texts.BRAG_BEFORE not in _said(click)


async def test_last_values_are_not_to_brag_about(town, cards):
    """장애라 마지막 값이면 버튼이 없고, 앞서 나온 버튼을 눌러도 올라가지 않는다."""
    await _press(town, 3, _info(1, 2))
    for store in (data._values, data._failed):
        for key, got in store.items():
            store[key] = got._replace(at=got.at - timedelta(hours=1))
    forget_limits()
    town.nexon.fail |= dict.fromkeys(("o1", "o2", "o3"), "OPENAPI00001")
    click = await _press(town, 3, _info(1, 2))
    assert files(click.result) and _button(click) is None
    click = await _press(town, 3)
    assert _posts(click) == [] and not cards
    assert _said(click) == texts.COMPARE_UNAVAILABLE


def _news(user=2, feat="s22", name=HAT) -> str:
    return ids.gear_id(Realm.MAIN, user, feat, f"o{user}", name)


async def test_the_hero_finds_it_at_the_end_of_the_news(town):
    """한 줄에 다 들어가지 않아 `이전` `다음` 이 없다. 부위는 메뉴로 바꾼다(#404)."""
    for user in (1, 2):
        _wear(
            town, user, _worn("모자", HAT, 22), _worn("무기", "검"), _worn("벨트", "끈")
        )
    news = {"ephemeral": False}
    click = await _press(town, 2, _news(), **news)
    assert labels(click.result, 1) == ["자세히", "비교하기", "내 모자 자랑하기"]
    [menu, *_] = click.result["view"].children
    assert [option.value for option in menu.options if option.default] == ["hat"]
    assert _button(click).style is discord.ButtonStyle.secondary
    assert _said(click).split("\n")[1:] == [texts.BRAG_BEFORE]
    friend = await _press(town, 1, _news(), **news)
    assert _button(friend) is None and texts.BRAG_BEFORE not in _said(friend)


async def test_the_hero_is_told_when_two_reasons_take_the_lines(town, monkeypatch):
    """빠진 친구의 이유가 두 줄이어도 버튼이 있으면 무엇이 보이는지 남는다(#354)."""
    fetch = data._FETCH["item"]
    gone = {"o1": data.Missing.NOT_UPDATED, "o3": data.Missing.NEW_CHARACTER}

    async def missing(deps, ocid):
        return gone.get(ocid) or await fetch(deps, ocid)

    monkeypatch.setitem(data._FETCH, "item", missing)
    data._values.clear()
    click = await _press(town, 2, _news(), ephemeral=False)
    lines = _said(click).split("\n")
    assert _button(click) and len(lines) == 3 and lines[-1] == texts.BRAG_BEFORE


async def test_the_longest_slot_name_fits_in_both_places(town):
    """폭은 `conftest.py` 가 센다. 부위 이름은 `포켓 아이템` 이 가장 길다(#404)."""
    for user in (1, 2, 3):
        _wear(town, user, _worn("포켓 아이템", HAT, 0, "레전드리"), _worn("무기", "검"))
    brag_it = "내 포켓 아이템 자랑하기"
    news = await _press(town, 2, _news(feat="p"), ephemeral=False)
    assert labels(news.result, 1) == ["자세히", "비교하기", brag_it]
    detail = await _press(town, 2, _info(1, 2, 3, slot="pocket"))
    assert labels(detail.result) == ["다음 친구", brag_it]


@pytest.mark.parametrize("why", ["반영 전", "다른 세팅", "다시 시도", "권한 없음"])
async def test_the_hero_without_it(town, why):
    """올라갈 것은 받은 값의 보여 줄 세팅이라, 화면과 다르면 버튼이 없다."""
    more = {}
    if why == "반영 전":
        _wear(town, 2, _worn("모자", HAT, 21))
    elif why == "다른 세팅":
        _wear(town, 2, _worn("모자", "사냥 모자", 10))
        town.nexon.gear["o2"]["item_equipment_preset_2"] = [_worn("모자", HAT, 22)]
    elif why == "다시 시도":
        town.nexon.fail["o1"] = "OPENAPI00001"
    else:
        more["writes"] = False
    click = await _press(town, 2, _news(), ephemeral=False, **more)
    assert files(click.result) and _button(click) is None
    assert len(labels(click.result, 1)) <= 5


# ── 올리기 ──────────────────────────────────────────────────────────────────


async def test_the_card_goes_to_the_channel_and_i_am_told(town, cards):
    click = await _press(town, 2)
    # 보던 화면(`자세히`)을 바꾸는 defer 는 없다
    assert click.steps == ["send", "followup", "edit"]
    [post] = _posts(click)
    title, end = post["content"].split("\n")
    assert title == "**별명2 님이 모자를 자랑해요**"
    assert re.match(r"-# \d{4}년 .+ \d+:\d\d 기준 · ", end) and end.endswith(
        "NEXON Open API"
    )
    assert "embed" not in post
    assert [file.filename for file in post["files"]] == ["brag.webp"]
    [button] = post["view"].children
    assert (button.label, button.custom_id) == ("내 것과 비교", _news(feat="b"))
    assert button.style is discord.ButtonStyle.primary
    assert _said(click) == texts.BRAG_POSTED and not click.result["view"].children
    [(person, challengers)] = cards
    assert (person.owner, challengers) == ("별명2", False)
    assert (person.gear.name, person.gear.star) == (HAT, 22)
    assert person.image and person.gear.icon
    assert town.counted == {"brag": 1}


async def test_nothing_else_of_mine_is_on_the_card(town, monkeypatch):
    """미리 적은 것(별명, 캐릭터, 장비)뿐이다. `(나)` 도 남의 이름도 없다."""
    drawn = drawn_texts(monkeypatch)
    [post] = _posts(await _press(town, 2))
    assert opened(post["files"][0].fp.read()).size == (1560, 640)
    words = {"별명2", HAT, "★ 22", "에디셔널", "레전드리", "-"}
    assert {word for word, *_ in drawn} == words


@pytest.mark.parametrize("user", [1, 2, 3])
async def test_whoever_presses_brags_about_their_own(town, cards, user):
    """남이 연 화면의 버튼이어도 그렇다. 버튼에 유저가 없어 남의 장비를 올릴 길이 없다."""
    click = await _press(town, user, ephemeral=False, opened_by=2)
    [post] = _posts(click)
    assert post["content"].startswith(f"**별명{user} 님이")
    [(person, _)] = cards
    assert person.owner == f"별명{user}"
    assert person.gear.star == {1: 18, 2: 22, 3: 17}[user]


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:brag",
        "mm:brag:main",
        "mm:brag:-:hat",
        "mm:brag:main:pick",
        "mm:brag:main:모자",
        "mm:brag:main:hat:2",
        "mm:brag:chal:hat",  # 내 캐릭터가 없는 월드
    ],
)
async def test_unknown_values_post_nothing(town, cards, custom_id):
    click = await _press(town, 2, custom_id)
    assert _posts(click) == [] and not cards
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


async def test_a_name_can_not_decorate_or_call_everyone(town, cards):
    town.members[2] = "**@everyone** <@1>"
    [post] = _posts(await _press(town, 2))
    title = post["content"].split("\n")[0]
    who = safe_name(town.members[2])
    assert title == f"**{who} 님이 모자를 자랑해요**" and "@everyone" not in title
    mentions = post["allowed_mentions"]
    assert not (mentions.everyone or mentions.users or mentions.roles)


async def test_the_challengers_and_the_ring(town, cards):
    town.join(2, 5, world=CHAL)
    _wear(town, 2, _worn("모자", HAT, 20), world=CHAL)
    [post] = _posts(await _press(town, 2, "mm:brag:chal:hat"))
    assert cards[0][1] is True and cards[0][0].gear.star == 20
    [button] = post["view"].children
    assert button.custom_id == ids.gear_id(CHAL, 2, "b", "o2c", HAT)
    [post] = _posts(await _press(town, 2, "mm:brag:main:ring3", at=30))
    assert "별명2 님이 반지를 자랑해요" in post["content"]
    assert cards[1][0].gear.ring_level == 4


async def test_pictures_that_do_not_come_do_not_hold_it(town, cards, monkeypatch):
    town.nexon.picture_latency = 5
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.05)
    assert _posts(await _press(town, 2))
    assert cards[0][0].image is None and cards[0][0].gear.icon is None


# ── 막는 때 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("thread", "given", "may"), WRITERS.values(), ids=WRITERS.keys()
)
async def test_only_where_i_can_write(town, cards, thread, given, may):
    """버튼을 놓을 때와 누를 때 모두 본다. 권한을 잃은 뒤의 옛 버튼도 올리지 않는다."""

    async def press(custom_id: str) -> Click:
        click = Click(town, 2, custom_id, ephemeral=True)
        click.message.components = []
        click.channel, click.permissions = thread, discord.Permissions(**given)
        await MapleMateBot(deps=town.deps, dev_guild_id=None).on_interaction(click)
        return click

    assert (_button(await press(_info(1, 2))) is not None) is may
    click = await press(BRAG)
    assert len(_posts(click)) == len(cards) == may
    assert _said(click) == (texts.BRAG_POSTED if may else texts.BRAG_CLOSED)
    assert town.counted["brag"] == may


async def test_the_gear_i_took_off_is_not_posted(town, cards):
    await _press(town, 2, _info(1, 2))
    _forget()
    _wear(town, 2, _worn("무기", "검"))
    click = await _press(town, 2)
    assert _posts(click) == [] and not cards
    assert _said(click) == texts.BRAG_NOT_WORN


@pytest.mark.parametrize("why", ["참여 취소", "키 삭제"])
async def test_after_i_left_the_old_button_posts_nothing(town, cards, why):
    town.targets[Realm.MAIN].pop(1)
    if why == "키 삭제":
        town.has_key.discard(2)
    click = await _press(town, 2)
    assert _posts(click) == [] and not cards and not town.counted
    said = {"참여 취소": texts.COMPARE_NOT_JOINED, "키 삭제": texts.COMPARE_NO_KEY}
    assert said[why] in _said(click)


# ── 한도 ────────────────────────────────────────────────────────────────────


async def test_the_fourth_of_a_day_waits_for_tomorrow(town, cards):
    """같은 장비를 거듭 올려도, 다른 부위를 섞어도 한 채널에 하루 세 장이다."""
    assert brag.DAILY == 3 and "세 번" in texts.BRAG_ENOUGH
    for at, slot in enumerate(("hat", "hat", "ring3")):
        click = await _press(town, 2, f"mm:brag:main:{slot}", at=at * 100)
        assert _said(click) == texts.BRAG_POSTED
    click = await _press(town, 2, at=400)
    assert _posts(click) == [] and _said(click) == texts.BRAG_ENOUGH
    assert (
        files(click.result) == []
    )  # 본인에게만 카드를 보여 주지 않는다. 올라간 줄 안다
    assert not click.result["view"].children
    assert town.counted == {"brag": 3} and len(cards) == 3
    # 다른 사람과 다른 채널의 몫은 따로다
    assert _posts(await _press(town, 3, at=500))
    assert _posts(await _press(town, 2, at=600, channel_id=501))
    # 다음 날에는 다시 되고 앞의 날은 잊는다
    assert _posts(await _press(town, 2, at=400 + DAY))
    assert len(brag._posted) == 1


async def test_the_day_begins_when_the_news_begins(town, cards):
    """소식의 하루처럼 08:00 에 새로 센다. 자정에 바뀌지 않는다."""
    # 가짜 시계의 0 초는 1970-01-12 22:46:40 KST 다
    midnight = 73 * 60 + 20
    morning = midnight + DAY_START_HOUR * 3600
    for at in range(3):
        await _press(town, 2, at=at * 100)
    assert _posts(await _press(town, 2, at=midnight + 60)) == []
    assert _posts(await _press(town, 2, at=morning - 60)) == []
    assert _posts(await _press(town, 2, at=morning + 1))


async def test_a_minute_has_its_own_limit(town, cards):
    """`/비교` 카드와 한 몫이다. 넘으면 기다리라고 하고, 하루의 몫은 쓰지 않는다."""
    for channel_id in (501, 502, 503):
        assert _posts(await _press(town, 2, channel_id=channel_id))
    held = await _press(town, 2)
    assert _posts(held) == [] and "잠시 뒤에" in _said(held)
    assert custom_ids(held.result) == {texts.RETRY: "mm:retry:brag:main:hat"}
    for at in (61, 62, 63):  # 그 안내에서 다시 누르면 그 안내가 바뀐다
        click = await _press(town, 2, "mm:retry:brag:main:hat", at=at)
        assert click.steps == ["defer", "followup", "edit"]
        assert _said(click) == texts.BRAG_POSTED


async def test_pressing_twice_at_once_posts_once(town, cards):
    town.nexon.picture_latency = 0.05
    clicks = await asyncio.gather(*(_press(town, 2) for _ in range(5)))
    assert sum(len(_posts(click)) for click in clicks) == 1
    assert [click.steps for click in clicks].count(["defer"]) == 4


async def test_many_screens_at_once_do_not_pass_the_limit(town, cards, monkeypatch):
    """화면 다섯 개에서 함께 누른다. 1분 한도가 없어도 하루 세 장이다."""
    monkeypatch.setattr(brag.limits, "post", lambda interaction: None)
    await _press(town, 2, _info(1, 2))  # 장비는 받아 두었다
    town.nexon.picture_latency = 0.05
    clicks = await asyncio.gather(*(_press(town, 2, message_id=n) for n in range(5)))
    assert sum(len(_posts(click)) for click in clicks) == 3
    assert [_said(click) for click in clicks].count(texts.BRAG_ENOUGH) == 2


async def test_what_did_not_go_out_is_not_counted(town, cards):
    """보내지 못했으면 그날의 몫이 남고, `다시 시도` 로 다시 올린다."""

    async def refuse(**kwargs):
        raise ConnectionError

    for at in range(3):
        click = Click(town, 2, BRAG, ephemeral=True, at=at * 100)
        click.message.components = []
        click.followup.send = refuse
        await MapleMateBot(deps=town.deps, dev_guild_id=None).on_interaction(click)
        assert _said(click) == texts.BROKEN
    retry = custom_ids(click.result)[texts.RETRY]
    assert not town.counted
    for at in range(4, 7):
        assert _posts(await _press(town, 2, retry, at=at * 100))
    assert _posts(await _press(town, 2, retry, at=700)) == []


# ── 올라간 카드의 `내 것과 비교` ────────────────────────────────────────────


@pytest.fixture
def rows(monkeypatch):
    """그린 줄 화면 (부위, 사람들)."""
    seen = []

    def render(slot, people, **marks):
        seen.append((slot, people))
        return b"PNG"

    monkeypatch.setattr(item, "render_items", render)
    return seen


async def _posted(town, slot="hat") -> dict:
    """2번의 자랑 카드를 누르는 인자. 버튼의 답으로 올린 글이라 연 사람이 2번이다."""
    [post] = _posts(await _press(town, 2, f"mm:brag:main:{slot}"))
    [button] = post["view"].children
    return {"custom_id": button.custom_id, "opened_by": 2, "ephemeral": False}


async def test_a_friend_sees_theirs_beside_mine(town, cards, rows):
    card = await _posted(town)
    await _press(town, 3, _info(1, 3))
    before = town.nexon.calls["o2"]
    click = await _press(town, 3, **card, at=1, posted=60 * 24)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"] is True
    [(slot, people)] = rows
    assert slot == "모자"
    assert [(p.owner, p.gear.star) for p in people] == [
        ("별명2", 22),
        ("별명3", 17),
    ]
    assert _said(click) == "별명2 님이 자랑한 모자예요"
    # 받은 값으로 만든 카드라 소식처럼 장비를 새로 받지 않는다. 얼굴의 주소는 이미 있다
    assert town.nexon.calls["o2"] == before


async def test_my_own_card_does_not_change_when_i_press_it(town, cards, rows):
    """연 사람이 나여도 채널의 카드는 그대로고 답은 나만 본다."""
    await _press(town, 1, _info(1, 3))
    card = await _posted(town)
    click = await _press(town, 2, **card, at=1)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True and _posts(click) == []
    assert [p.owner for p in rows[0][1]] == ["별명1", "별명2", "별명3"]
    assert _button(click) is None  # 방금 자랑한 것이다
    # 너무 자주 눌러 기다리라는 안내도 카드를 덮지 않는다
    for _ in range(10):
        click = await _press(town, 2, **card, at=1)
    assert "잠시 뒤에" in _said(click) and click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True


@pytest.mark.parametrize("presser", [2, 3])
async def test_the_card_after_i_changed_my_gear(town, cards, rows, presser):
    card = await _posted(town)
    _forget()
    _wear(town, 2, _worn("모자", "다른 모자", 10))
    click = await _press(town, presser, **card, at=30)
    assert _said(click) == "별명2 님은 지금 이 아이템을 끼고 있지 않아요"
    assert labels(click.result) == ["비교하기"] and not rows
    if presser == 2:
        assert click.result["ephemeral"] is True


@pytest.mark.parametrize("why", ["참여 취소", "키 삭제", "서버를 나감"])
async def test_the_card_after_i_left_shows_nothing_of_mine(town, cards, rows, why):
    """올라간 글은 남지만(처리방침에 적혀 있다) 버튼은 떠난 사람의 이름도 장비도 보여 주지 않는다."""
    card = await _posted(town)
    if why == "서버를 나감":
        del town.members[2]
    else:
        town.targets[Realm.MAIN].pop(1)
        if why == "키 삭제":
            town.has_key.discard(2)
    before = town.nexon.total
    click = await _press(town, 3, **card, at=30)
    assert _said(click) == texts.GEAR_BRAG_LEFT and not rows
    assert labels(click.result) == ["비교하기"] and town.nexon.total == before
    if why != "서버를 나감":  # 떠난 나도 내 카드를 덮지 못한다
        mine = await _press(town, 2, **card, at=60)
        assert mine.result["ephemeral"] is True and _posts(mine) == []


async def test_changing_the_main_character_does_not_mix_gear(town, cards, rows):
    """새 대표가 같은 이름의 모자를 껴도 자랑한 그 모자가 아니다."""
    card = await _posted(town)
    [old] = [t for t in town.targets[Realm.MAIN] if t.discord_user_id == 2]
    town.targets[Realm.MAIN][1] = replace(old, ocid="new")
    town.nexon.gear["new"] = town.nexon.gear["o2"]
    click = await _press(town, 3, **card, at=30)
    assert "끼고 있지 않아요" in _said(click) and not rows


async def test_the_set_that_was_shown_comes_first(town, cards, rows):
    """다른 세팅에 같은 이름의 별이 더 높은 모자가 있어도 자랑한 것을 보여 준다."""
    town.nexon.gear["o2"]["item_equipment_preset_2"] = [_worn("모자", HAT, 25)]
    card = await _posted(town)
    await _press(town, 3, **card, at=1)
    assert rows[0][1][0].gear.star == 22


async def test_an_outage_shows_the_last_value(town, cards, rows):
    card = await _posted(town)
    await _press(town, 3, **card, at=1)
    for key, got in data._values.items():
        data._values[key] = got._replace(at=got.at - timedelta(hours=2))
    town.nexon.fail |= {"o2": "OPENAPI00001", "o3": "OPENAPI00001"}
    click = await _press(town, 3, **card, at=30)
    assert len(rows) == 2 and texts.COMPARE_UNAVAILABLE in _said(click)
    assert texts.GEAR_NOW not in _said(click) and texts.GEAR_SOON not in _said(click)


# ── 카드 ────────────────────────────────────────────────────────────────────

BEST = Gear(
    "아케인셰이드 투핸드소드",
    None,
    22,
    "레전드리",
    "유니크",
    ("보뎀58%", "공42%"),
    ("1추 보뎀20%", "주흔15%"),
)


def _card(
    monkeypatch, gear=BEST, owner="지우", **marks
) -> dict[str, tuple[int, tuple]]:
    """그린 글 → (크기, 색). 높이도 본다."""
    drawn = drawn_texts(monkeypatch)
    card = render_brag(Wearer("돌의정령", owner, None, gear), **marks)
    assert opened(card).size == (1560, 640) and len(card) <= 300_000
    return {word: (size, color) for word, _, _, size, color in drawn}


def test_the_card_has_the_whole_name_and_three_lines(monkeypatch):
    written = _card(monkeypatch)
    assert written["지우"][0] == SIZE_NAME
    assert written["아케인셰이드 투핸드소드"][0] == SIZE_TITLE
    assert written["보뎀58%"][0] == written["공42%"][0] == SIZE_VALUE
    assert {"★ 22", "레전드리", "유니크", "1추 보뎀20% · 주흔15%"} <= written.keys()


def test_the_second_grade_says_it_is_additional(monkeypatch):
    """나란한 두 등급 가운데 어느 쪽이 에디셔널인지 글로 가른다(#354)."""
    boxes = text_boxes(monkeypatch)
    written = _card(monkeypatch, replace(BEST, additional="레전드리"))
    assert written["에디셔널"][1] == MUTED
    at = [(box[0], word) for word, box, _ in boxes if word in ("에디셔널", "레전드리")]
    assert [word for _, word in sorted(at)] == ["레전드리", "에디셔널", "레전드리"]


def test_a_special_ring_and_a_medal(monkeypatch):
    ring = _card(monkeypatch, Gear(RING, None, ring_level=4))
    assert ring.keys() == {"지우", RING, "특수 반지 4레벨"}
    assert _card(monkeypatch, Gear("칠요의 훈장", None)).keys() == {
        "지우",
        "칠요의 훈장",
    }
    plain = _card(monkeypatch, Gear("실버블라썸 링", None, 15))
    assert plain["잠재 없음"][1] == MUTED and "에디셔널" not in plain


def test_a_name_that_can_not_be_drawn_is_the_character(monkeypatch):
    assert "돌의정령" in _card(monkeypatch, owner="🎀🎀")


def test_a_long_name_is_under_the_badge(monkeypatch):
    boxes = text_boxes(monkeypatch)
    _card(monkeypatch, owner="W" * 32, challengers=True)
    [name] = [box for word, box, _ in boxes if word.startswith("WW")]
    [badge] = [box for word, box, _ in boxes if word == "챌린저스"]
    assert badge[3] < name[1]


async def test_it_comes_within_the_budget(town):
    """미리 받아 둔 값이면 넥슨에 묻는 것은 그림 주소 한 번뿐이다."""
    await _press(town, 2, _info(1, 2))
    before = town.nexon.total
    assert _posts(await _press(town, 2))
    assert town.nexon.total - before <= 1
