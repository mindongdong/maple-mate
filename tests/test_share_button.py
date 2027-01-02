"""링크로 공유하기 (#371) — 버튼이 나오는 곳, 누구의 무엇이 링크가 되는지, 막는 때. 저장소와 DB 는 가짜다.

저장과 지우기는 `tests/db/test_share_links.py`, 그림은 `tests/test_share_picture.py` 가 본다.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from datetime import timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import data, ids
from maple_mate.news.rules import DAY_START_HOUR
from maple_mate.registration.realm import Realm
from maple_mate.share import commands, picture, service

from .button_rows import LIMIT, row_width
from .compare_helpers import (
    LUCKY,
    Click,
    custom_ids,
    files,
    forget_limits,
    labels,
    remember_powers,
)
from .share_helpers import share as drawn

CHAL = Realm.CHALLENGERS
POWER, LEVEL = "mm:share:c:power:main", "mm:share:c:level:main"
LUCK, HAT = "mm:share:c:luck:-", "mm:share:b:main:hat"
SHARE = "링크로 공유하기"
DAY = 86_400


class Links:
    """가짜 `share.service`. made = 만든 링크의 (그림, 인자)."""

    def __init__(self, server, monkeypatch) -> None:
        self.on: set[int] = set()  # 친구의 링크에 나오기를 켠 사람
        self.open: dict[str, int] = {}  # 코드 → 만든 사람
        self.made: list[tuple[picture.Share, dict]] = []
        self.fails = False
        self.wait = 0.0

        async def shown_in(sf, guild_id):
            return set(self.on)

        async def count_open(sf, user_id):
            return list(self.open.values()).count(user_id)

        async def is_open(sf, code):
            return code in self.open

        async def create(deps, share, **how):
            assert deps is server.deps
            await asyncio.sleep(self.wait)
            if self.fails:
                return None
            self.made.append((share, how))
            code = f"code{len(self.made)}"
            self.open[code] = how["user_id"]
            return code

        async def remove(sf, user_id, codes=None):
            mine = [c for c in codes if self.open.get(c) == user_id]
            for code in mine:
                del self.open[code]
            return len(mine)

        for fake in (shown_in, count_open, is_open, create, remove):
            monkeypatch.setattr(service, fake.__name__, fake)


@pytest.fixture
def links(server, monkeypatch) -> Links:
    server.deps.config.share_links = "1"
    commands._count.clear()
    commands._recent.clear()
    return Links(server, monkeypatch)


@pytest.fixture
def quick(monkeypatch) -> list[tuple]:
    """그림을 그리지 않는다. (ctx, 이름이 나올 사람)이 남는다."""
    asked = []

    async def of_compare(ctx, loaded, shown):
        asked.append((ctx, set(shown)))
        people = (ctx.me, *shown)
        hidden = len(people) < len(loaded.values)
        pairs = tuple((user, f"o{user}") for user in people)
        return drawn(*shown, hidden=hidden, characters=pairs)

    monkeypatch.setattr(picture, "of_compare", of_compare)
    return asked


async def _press(server, user: int, custom_id: str, **kwargs) -> Click:
    """채널의 카드에서 누른다. 새로 뜬 봇이 받는다."""
    click = Click(server, user, custom_id, **({"opened_by": 1} | kwargs))
    click.message.components = []
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


async def _card(server, user: int = 1, field: str = "power", world="main") -> dict:
    return (await _press(server, user, f"mm:compare:{field}:{world}")).result


def _said(click: Click) -> str:
    embed = click.result["embed"]
    return "\n".join(filter(None, [embed.title, embed.description]))


def _wear(server, *users: int) -> None:
    for user in users:
        worn = {"item_name": "앱솔랩스 헬름", "item_equipment_slot": "모자"}
        worn |= {"item_icon": "https://open.api.nexon.com/static/hat"}
        worn |= {"starforce": "22", "potential_option_grade": "유니크"}
        server.nexon.gear[f"o{user}"] = {
            "character_class": "히어로",
            "preset_no": 1,
            "item_equipment": [worn],
            "item_equipment_preset_1": [worn],
        }
    remember_powers(server)


# ── 버튼이 나오는 곳 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [2, 3, 9, 10, 20])
@pytest.mark.parametrize("chal", [False, True], ids=["본서버만", "챌린저스도"])
async def test_the_second_row_ends_with_it(server, links, count, chal):
    """초대할 친구가 있어도 둘째 줄이 휴대폰에서 잘리지 않는다. 폭은 conftest 도 센다."""
    server.fill(count)
    server.members[99] = "아직 안 들어온 친구"
    if chal:
        for user in (1, 2):
            server.join(user, 5, world=CHAL)
    other = ["챌린저스"] if chal else []
    last = ["전체 순위"] if count >= 10 else []
    invite = ["친구 초대하기"] if count < 10 else []
    power = await _card(server)
    assert labels(power, 1) == [*last, *other, *invite, SHARE]
    assert custom_ids(power)[SHARE] == POWER
    # 레벨 카드에는 `경험치 그래프` 가 있어 나머지가 빠진다
    level = await _card(server, field="level")
    assert labels(level, 1) == ["경험치 그래프", *other, SHARE]
    assert custom_ids(level)[SHARE] == LEVEL
    for card in (power, level):
        button = card["view"].children[-1]
        assert button.style is discord.ButtonStyle.secondary
        assert row_width(labels(card, 1)) <= LIMIT


async def test_the_luck_card_has_no_world(server, links):
    server.fill(2)
    for user in (1, 2):
        server.strengthen(user, *LUCKY)
    card = await _card(server, field="luck", world="-")
    assert labels(card, 1)[-1] == SHARE and custom_ids(card)[SHARE] == LUCK


async def test_while_links_are_off_the_cards_are_as_before(server, links):
    server.fill(3)
    server.members[99] = "아직 안 들어온 친구"
    for switch in ("0", "close"):
        server.deps.config.share_links = switch
        assert SHARE not in labels(await _card(server))
        level = await _card(server, field="level")
        assert labels(level, 1) == ["경험치 그래프", "친구 초대하기"]


async def test_cards_without_it(server, links):
    """한 명 카드, 나와 비교, 전체 순위, 내가 없는 월드, 마지막 값인 카드."""
    server.join(1, 100)
    assert SHARE not in labels(await _card(server))
    server.join(2, 90)
    forget_limits()
    pair = await _press(server, 1, ids.pair_id("power", Realm.MAIN, (1, 2)))
    assert files(pair.result) and SHARE not in labels(pair.result)
    for user in range(3, 12):
        server.join(user, user)
    forget_limits()
    rank = await _press(server, 1, "mm:rank:power:main:0")
    assert files(rank.result) and SHARE not in labels(rank.result)
    for user in (2, 3):
        server.join(user, 5, world=CHAL)
    forget_limits()
    chal = await _card(server, world="chal")
    assert files(chal) and SHARE not in labels(chal)
    _get_old(server)
    stale = await _card(server)
    assert files(stale) and SHARE not in labels(stale)


def _get_old(server) -> None:
    """받아 둔 값이 낡았고 넥슨이 답하지 않는다."""
    for store in (data._values, data._failed):
        for key, got in store.items():
            store[key] = got._replace(at=got.at - timedelta(hours=1))
    forget_limits()
    everyone = [t.ocid for targets in server.targets.values() for t in targets]
    server.nexon.fail |= dict.fromkeys(everyone, "OPENAPI00001")


async def test_the_detail_has_it_alone_on_the_second_row(server, links):
    """채널에 글을 쓸 수 없어도 나온다. 링크를 만드는 것만으로는 채널에 아무것도 올라가지 않는다."""
    server.fill(2)
    _wear(server, 1, 2)
    info = ids.info_id("top", "power", Realm.MAIN, (1, 2), "hat")
    shown = (await _press(server, 1, info, ephemeral=True)).result
    assert labels(shown, 0) == ["내 모자 자랑하기"] and labels(shown, 1) == [SHARE]
    assert custom_ids(shown)[SHARE] == HAT
    reader = (await _press(server, 1, info, ephemeral=True, writes=False)).result
    assert labels(reader) == [SHARE]
    server.nexon.gear["o1"]["item_equipment"] = []
    server.nexon.gear["o1"]["item_equipment_preset_1"] = []
    data._values.clear()
    forget_limits()
    bare = (await _press(server, 1, info, ephemeral=True)).result
    assert SHARE not in labels(bare)


async def test_after_bragging_it_is_the_next_step(server, links):
    server.fill(1)
    _wear(server, 1)
    told = await _press(server, 1, "mm:brag:main:hat", ephemeral=True)
    assert _said(told) == texts.BRAG_POSTED
    assert custom_ids(told.result) == {SHARE: HAT}
    [post] = [kw for name, kw in told.log if name == "followup"]
    assert SHARE not in labels(post)  # 채널에 올라간 카드에는 없다


# ── 누르면 ──────────────────────────────────────────────────────────────────


async def test_the_answer_is_the_address_and_the_picture(server, links):
    """본문에는 주소뿐이라 휴대폰에서 메시지를 복사하면 주소만 남는다."""
    server.fill(3)
    links.on = {2}
    click = await _press(server, 1, POWER)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"] is True
    answer = click.result
    url = "https://maplemate.site/s/code1"
    assert answer["content"] == url
    [share] = [share for share, _ in links.made]
    [file] = files(answer)
    assert file.filename == "share.png" and file.fp.read() == share.card
    embed = answer["embed"]
    assert embed.image.url == "attachment://share.png"
    assert embed.title == "공유 링크를 만들었어요"
    assert embed.description.split("\n") == [
        "링크를 아는 사람은 누구나 볼 수 있어요. 30일 뒤에 사라져요",
        "이름이 나온 친구가 끄면 그 전에 닫혀요."
        " 공유 링크에 나오기가 꺼져 있는 친구는 가렸어요",
        "나중에는 아무나 우클릭하고 앱의 메이트 설정에서 지울 수 있어요",
    ]
    assert embed.footer.text.endswith("NEXON Open API")
    send, remove = answer["view"].children
    assert (send.label, send.url) == ("보내기", f"{url}#send")
    assert (remove.label, remove.custom_id) == ("링크 지우기", "mm:unshare:code1")
    assert server.counted["share_compare"] == 1


@pytest.mark.parametrize(
    ("on", "line"),
    [({2, 3}, texts.SHARE_MADE_SHOWN), (set(), texts.SHARE_MADE_HIDDEN)],
)
async def test_only_what_is_true_is_said(server, links, quick, on, line):
    """가린 친구는 끈 사람이거나 아직 안내를 받지 못한 사람이다. 둘 다에게 맞는 말만 한다."""
    server.fill(3)
    links.on = on
    said = _said(await _press(server, 1, POWER)).split("\n")
    assert said[2] == line and len(said) == 4


@pytest.mark.parametrize(
    ("custom_id", "field", "realm"),
    [
        (POWER, "power", Realm.MAIN),
        (LEVEL, "level", Realm.MAIN),
        ("mm:share:c:level:chal", "level", CHAL),
        (LUCK, "luck", Realm.MAIN),
    ],
)
async def test_whoever_presses_gets_their_own_link(
    server, links, quick, custom_id, field, realm
):
    """남이 연 카드여도 그렇다. 채널의 카드는 바뀌지 않는다."""
    server.fill(3)
    for user in (1, 2, 3):
        server.strengthen(user, *LUCKY)
        server.join(user, user, world=CHAL)
    links.on = {1, 2, 3, 77}  # 77 은 이 서버를 떠난 사람
    click = await _press(server, 2, custom_id, opened_by=1)
    assert click.steps == ["send", "edit"]
    [(_, how)] = links.made
    as_of = how.pop("as_of")
    assert as_of.tzinfo and how == {
        "guild_id": 1,
        "user_id": 2,
        "field": field,
        "realm": realm,
        "slot": None,
    }
    [(ctx, shown)] = quick
    assert ctx.me == 2 and shown == {1, 3}


async def test_a_brag_is_about_my_item_only(server, links):
    server.fill(2)
    _wear(server, 1, 2)
    click = await _press(server, 2, HAT, ephemeral=True, writes=False)
    [(share, how)] = links.made
    assert (how["user_id"], how["field"], how["slot"]) == (2, "brag", "hat")
    assert share.friends == () and share.characters == ((2, "o2"),)
    said = _said(click).split("\n")
    assert said[1:] == [texts.SHARE_MADE, texts.SHARE_MADE_WHERE]  # 친구 이야기가 없다
    assert server.counted == {"share_brag": 1}


async def test_who_turned_it_off_since_is_hidden(server, links, quick):
    """값과 이름이 나올 사람은 버튼이 달린 옛 카드가 아니라 누른 때의 것이다."""
    server.fill(3)
    links.on = {2, 3}
    card = await _card(server)
    links.on = {3}
    server.targets[Realm.MAIN].pop(1)
    await _press(server, 1, custom_ids(card)[SHARE])
    [(ctx, shown)] = quick
    assert shown == {3} and {p.discord_user_id for p in ctx.players} == {1, 3}


# ── 같은 것을 다시 ──────────────────────────────────────────────────────────


async def test_pressing_again_gives_the_same_link(server, links, quick):
    server.fill(3)
    links.on = {2}
    first = await _press(server, 1, POWER)
    again = await _press(server, 1, POWER, at=299, message_id=78)
    assert again.result["content"] == first.result["content"]
    assert files(again.result)[0].fp.read() == b"card"
    assert len(links.made) == 1 and server.counted["share_compare"] == 1
    # 다른 분야, 다른 사람, 5분 뒤에는 새로 만든다
    await _press(server, 1, LEVEL, at=299)
    await _press(server, 2, POWER, at=299)
    await _press(server, 1, POWER, at=300)
    assert len(links.made) == 4


async def test_a_change_since_makes_a_new_one(server, links, quick):
    """지웠거나 닫혔거나, 보이는 친구가 바뀌었으면 앞의 링크를 주지 않는다."""
    server.fill(3)
    await _press(server, 1, POWER)
    links.open.clear()
    await _press(server, 1, POWER, at=10)
    links.on = {2}
    await _press(server, 1, POWER, at=20)
    assert len(links.made) == 3


async def test_pressing_two_cards_at_once_makes_one(server, links, quick):
    server.fill(3)
    links.wait = 0.05
    both = await asyncio.gather(
        *(_press(server, 1, POWER, message_id=n) for n in (1, 2))
    )
    assert len(links.made) == 1
    assert {c.result["content"] for c in both} == {"https://maplemate.site/s/code1"}


# ── 막는 때 ─────────────────────────────────────────────────────────────────


async def _blocked(server, links, custom_id: str, said: str, **kwargs) -> Click:
    made = len(links.made)
    click = await _press(server, 1, custom_id, **kwargs)
    assert said in _said(click)
    assert len(links.made) == made and files(click.result) == []
    assert "content" not in click.result
    return click


async def test_who_has_not_joined_is_asked_to(server, links):
    server.fill(3)
    server.targets[Realm.MAIN].pop(0)
    await _blocked(server, links, POWER, texts.COMPARE_NOT_JOINED)
    server.has_key.discard(1)
    click = await _blocked(server, links, POWER, texts.COMPARE_NO_KEY)
    assert labels(click.result) == ["시작하기"]


async def test_without_my_result_there_is_nothing_to_share(server, links):
    server.fill(3)
    server.join(2, 5, world=CHAL)
    server.join(3, 5, world=CHAL)
    server.nexon.worn["o1"] = [{"item_name": "검", "item_equipment_slot": "무기"}]
    for custom_id in ("mm:share:c:power:chal", "mm:share:b:chal:hat", HAT):
        await _blocked(server, links, custom_id, texts.SHARE_NOTHING)
        forget_limits()


async def test_without_a_friend_there_is_nothing_to_share(server, links):
    """카드가 올라온 뒤에 친구가 모두 그만뒀다."""
    server.fill(1)
    await _blocked(server, links, POWER, texts.SHARE_NOTHING)


async def test_when_my_value_is_missing_the_reason_is_the_same_as_the_card(
    server, links
):
    server.fill(3)
    server.nexon.fail["o1"] = "OPENAPI00009"
    card = await _press(server, 1, "mm:compare:power:main")
    forget_limits()
    data._failed.clear()
    click = await _blocked(server, links, POWER, _said(card))
    assert custom_ids(click.result)[texts.RETRY] == "mm:retry:share:c:power:main"


async def test_when_my_item_is_missing_the_reason_is_the_same_as_bragging(
    server, links
):
    """친구의 장비만 받았고 내 것은 장애가 아닌 까닭으로 못 받았다."""
    server.fill(2)
    _wear(server, 1, 2)
    server.nexon.fail["o2"] = "OPENAPI00009"
    said = []
    for custom_id in ("mm:brag:main:hat", HAT):
        for store in (data._values, data._failed):
            store.clear()
        forget_limits()
        click = await _press(server, 2, custom_id, ephemeral=True)
        said.append(_said(click))
    assert said[0] == said[1] and "별명2 님" in said[1]
    assert links.made == [] and "content" not in click.result
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:share:b:main:hat"}


async def test_who_turned_luck_off_hears_it(server, links):
    server.fill(3)
    server.luck_off = {1}
    click = await _blocked(server, links, LUCK, texts.LUCK_OFF)
    assert "내 설정" in labels(click.result)


async def test_last_values_do_not_become_a_link(server, links):
    """장애라 마지막 값이면 만들지 않는다. 다시 시도로 이어서 만든다."""
    server.fill(3)
    await _card(server)
    _get_old(server)
    click = await _blocked(server, links, POWER, texts.COMPARE_UNAVAILABLE)
    again = custom_ids(click.result)[texts.RETRY]
    server.nexon.fail.clear()
    data._failed.clear()
    forget_limits()
    done = await _press(server, 1, again, ephemeral=True)
    assert done.steps == ["defer", "edit"] and done.result["content"]


async def test_ten_a_day(server, links, quick):
    """하루는 소식처럼 08:00 에 바뀐다. 지워도 그날의 수는 줄지 않는다."""
    server.fill(3)
    assert str(commands.DAILY) in texts.SHARE_ENOUGH
    for n in range(commands.DAILY):
        await _press(server, 1, POWER, at=n * 400)
        links.open.clear()
    await _blocked(server, links, LEVEL, texts.SHARE_ENOUGH, at=4000)
    await _press(server, 2, LEVEL, at=4000)  # 다른 사람의 몫은 따로다
    assert len(links.made) == commands.DAILY + 1
    created = Click(server, 1, POWER).created_at
    until_eight = (DAY_START_HOUR - 9 - created.hour) % 24 * 3600
    until_eight -= created.minute * 60 + created.second
    await _blocked(server, links, LEVEL, texts.SHARE_ENOUGH, at=until_eight - 1)
    await _press(server, 1, LEVEL, at=until_eight)
    assert len(links.made) == commands.DAILY + 2


async def test_twenty_at_once(server, links, quick):
    server.fill(3)
    links.open = {f"old{n}": 1 for n in range(commands.OPENED)}
    click = await _blocked(server, links, POWER, texts.SHARE_FULL)
    assert custom_ids(click.result) == {"내 설정": "mm:me:home"}
    del links.open["old0"]
    await _press(server, 1, POWER, at=30)
    assert len(links.made) == 1


async def test_a_failed_link_is_not_counted(server, links, quick):
    server.fill(3)
    links.fails = True
    for n in range(commands.DAILY + 1):
        click = await _blocked(server, links, POWER, texts.SHARE_UNABLE, at=n * 30)
    assert custom_ids(click.result) == {texts.RETRY: "mm:retry:share:c:power:main"}
    assert "share_compare" not in server.counted
    links.fails = False
    assert (await _press(server, 1, POWER, at=1000)).result["content"]


@pytest.mark.parametrize("switch", ["0", "close"])
async def test_an_old_button_makes_nothing_while_links_are_off(server, links, switch):
    server.fill(3)
    server.deps.config.share_links = switch
    for custom_id in (POWER, HAT):
        click = await _blocked(server, links, custom_id, texts.SHARE_UNABLE)
        assert not click.result["view"].children


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:share",
        "mm:share:c:power",
        "mm:share:c:item:main",
        "mm:share:b:-:hat",
        "mm:share:b:main:모자",
        "mm:share:x:power:main",
    ],
)
async def test_unknown_values_make_nothing(server, links, custom_id):
    server.fill(3)
    click = await _press(server, 1, custom_id)
    assert links.made == [] and "content" not in click.result


# ── 지우기 ──────────────────────────────────────────────────────────────────


class Remove(Click):
    """답에 달린 `링크 지우기`. 그 메시지가 바뀐다."""

    def __init__(self, server, user: int, code: str = "code1") -> None:
        super().__init__(server, user, f"mm:unshare:{code}", ephemeral=True)
        self.message.components = []
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.log),
            edit_message=self._record("change"),
            send_message=self._record("send"),
        )


async def _remove(server, user: int) -> Remove:
    click = Remove(server, user)
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


@pytest.mark.parametrize("switch", ["1", "0"])
async def test_removing_replaces_the_answer(server, links, switch):
    """참여를 그만뒀거나 공유 링크를 꺼 둔 동안에도 지울 수 있다."""
    links.open = {"code1": 1}
    server.deps.config.share_links = switch
    click = await _remove(server, 1)
    assert click.steps == ["change"] and links.open == {}
    answer = click.result
    assert answer["content"] is None and answer["attachments"] == []
    assert answer["view"] is None and _said(click) == "링크를 지웠어요"
    assert server.counted == {"share_closed": 1}
    assert _said(await _remove(server, 1)) == "이미 닫힌 링크예요"


async def test_only_the_maker_can_remove(server, links):
    links.open = {"code1": 1}
    click = await _remove(server, 2)
    assert links.open == {"code1": 1} and _said(click) == "이미 닫힌 링크예요"
    assert server.counted == {}


async def test_the_code_is_not_in_the_log(server, links, monkeypatch, caplog):
    async def broken(*args):
        raise RuntimeError

    monkeypatch.setattr(service, "remove", broken)
    with caplog.at_level(logging.DEBUG):
        click = await _remove(server, 1)
    assert caplog.records and "code1" not in caplog.text
    assert custom_ids(click.result) == {texts.RETRY: "mm:me:share"}


async def test_the_picture_kept_for_five_minutes_goes_away(server, links, quick):
    server.fill(3)
    await _press(server, 1, POWER)
    await _press(server, 2, POWER, at=301)
    assert [key[1] for key in commands._recent] == [2]
    [made] = commands._recent.values()
    assert replace(made.share, card=b"") and made.code == "code2"
