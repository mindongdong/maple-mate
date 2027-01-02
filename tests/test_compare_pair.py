"""둘이 선 카드 — 참여 2명의 `/비교` 와 우클릭 `나와 비교` (#114)."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT, NAME
from maple_mate.compare import commands, data
from maple_mate.compare.context import Screen
from maple_mate.compare.fields import luck, power
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .card_helpers import texts as drawn_texts
from .compare_helpers import LUCKY, Click, attempt, custom_ids, files, labels
from .test_spec_card import _WALK

MAIN, CHAL = Realm


async def _compare(server, user_id: int, **kwargs) -> Click:
    click = Click(server, user_id, **kwargs)
    await commands.handle_compare(server.deps, click)
    return click


async def _versus(server, user_id: int, other: int, *, bot=False, **kwargs) -> Click:
    """우클릭 `나와 비교`."""
    click = Click(server, user_id, **kwargs)
    member = SimpleNamespace(
        id=other, bot=bot, display_name=server.members.get(other, f"별명{other}")
    )
    await commands.handle_versus(server.deps, click, member)
    return click


async def _press(server, user_id: int, custom_id: str, **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **kwargs)
    await commands.handle_component(click)
    return click


class Drawn:
    """카드에 그린 글과 자리."""

    def __init__(self, monkeypatch) -> None:
        self.seen = drawn_texts(monkeypatch)

    @property
    def words(self) -> set[str]:
        return {value for value, *_ in self.seen}

    @property
    def names(self) -> list[str]:
        """캐릭터 이름을 왼쪽부터."""
        at = {m[0]: x for v, x, *_ in self.seen if (m := re.search(r"캐릭\d+", v))}
        return sorted(at, key=at.get)

    def color(self, word: str) -> set:
        return {color for value, *_, color in self.seen if value == word}


@pytest.fixture
def drawn(monkeypatch) -> Drawn:
    return Drawn(monkeypatch)


# ── 참여 2명의 `/비교` ──────────────────────────────────────────────────────


@pytest.mark.parametrize("me", [1, 2])
async def test_two_participants_stand_side_by_side(server, drawn, me):
    server.fill(2)
    click = await _compare(server, me)
    assert click.steps == ["send", "followup", "delete"]
    # 내가 앞서든 뒤지든 앞선 사람이 오른쪽이고 주황이다.
    assert drawn.names == ["캐릭2", "캐릭1"]
    assert drawn.color("+1억") == {ACCENT[:2]}

    drawn.seen.clear()
    await _press(server, me, "mm:compare:level:main", opened_by=me)
    assert drawn.names == ["캐릭2", "캐릭1"]


async def test_field_buttons_are_the_same_as_with_three(server):
    server.fill(2)
    two = await _compare(server, 1)
    server.join(3, 1, 281.0)
    three = await _compare(server, 1, at=60)
    versus = await _versus(server, 1, 3)
    assert labels(two.result) == labels(three.result) == labels(versus.result)
    ids_of_two, ids_of_three = custom_ids(two.result), custom_ids(three.result)
    del ids_of_two["아이템"], ids_of_three["아이템"]  # 카드에 선 사람이 다르다
    assert ids_of_two == ids_of_three
    assert custom_ids(versus.result) == {
        "전투력": "mm:pair:power:main:1.3",
        "레벨": "mm:pair:level:main:1.3",
        "강화 운": "mm:pair:luck:-:1.3",
        "아이템": "mm:item:pair:power:main:3.1:weapon",
    }
    for click in (three, versus):
        styles = {b.label: b.style for b in click.result["view"].children}
        assert styles.pop("전투력") is discord.ButtonStyle.primary
        assert set(styles.values()) == {discord.ButtonStyle.secondary}


@pytest.mark.parametrize("motion", [True, False])
@pytest.mark.parametrize(
    ("count", "button"),
    [
        (2, "mm:compare:power:main"),
        (3, "mm:compare:power:main"),
        (2, "mm:compare:luck:-"),
        (3, "mm:compare:luck:-"),
        (10, "mm:rank:power:main:0"),
        (10, "mm:rank:level:main:0"),
    ],
)
async def test_people_walk_only_with_motion(server, monkeypatch, count, button, motion):
    """`CARD_MOTION=0` 이면 시상대도 멈춘다."""

    async def walk_frames(*args):
        return _WALK

    monkeypatch.setattr(power, "walk_frames", walk_frames)
    server.fill(count)
    for uid in range(1, count + 1):
        server.strengthen(uid, *LUCKY)
    server.deps.config.card_motion = motion
    click = await _press(server, 1, button)
    [file] = files(click.result)
    assert Image.open(file.fp).n_frames == (4 if motion else 1)


# ── 우클릭 `나와 비교` ──────────────────────────────────────────────────────


async def test_versus_posts_a_card_of_the_two(server, drawn):
    server.fill(8)
    click = await _versus(server, 7, 6)
    assert click.steps == ["send", "followup", "delete"]
    assert click.log[0][1]["ephemeral"] is True
    assert not click.log[1][1].get("ephemeral")
    assert files(click.result)[0].filename == "compare.webp"
    # 둘만 서고, 순위는 서버 전체에서 센다. 1위가 없어도 앞선 쪽이 주황이다.
    assert drawn.names == ["캐릭7", "캐릭6"]
    assert {"서버 7위 · 캐릭7", "서버 6위 · 캐릭6", "별명6"} <= drawn.words
    assert drawn.color("+1억") == {ACCENT[:2]}  # 둘 사이에는 두 사람의 차이를 적는다
    assert not {"승", "패", "나"} & drawn.words
    assert not click.result["embed"].description

    drawn.seen.clear()
    level = await _press(server, 7, "mm:pair:level:main:7.6", opened_by=7)
    assert level.steps == ["defer", "edit"]
    assert drawn.names == ["캐릭7", "캐릭6"]
    assert drawn.color("별명6") == drawn.color("별명7") == {NAME}


@pytest.mark.parametrize(("me", "other"), [(1, 5), (5, 1)])
async def test_the_leader_is_orange_and_stands_on_the_right(server, drawn, me, other):
    server.fill(5)
    await _versus(server, me, other)
    assert drawn.names == ["캐릭5", "캐릭1"]
    assert drawn.color("+4억") == {ACCENT[:2]}


@pytest.mark.parametrize("owner", ["🔥🔥", "𝓕𝓪𝓷𝓬𝔂"])
@pytest.mark.parametrize("field", ["power:main", "luck:-"])
async def test_the_leader_is_called_by_a_name_that_can_be_drawn(
    server, drawn, field, owner
):
    """별명에 그릴 글자가 없으면 가운데 줄도 캐릭터 이름으로 부른다."""
    server.fill(2)
    server.members[1] = owner
    server.strengthen(1, *LUCKY)
    server.strengthen(2, *[attempt(15, 15, result="실패(유지)")] * 30)
    await _press(server, 2, f"mm:pair:{field}:1.2")
    [line] = {word for word in drawn.words if " 님" in word}
    assert line.startswith("캐릭1 님")


async def test_versus_shows_the_same_two_to_everyone(server, drawn):
    server.fill(6)
    level = custom_ids((await _versus(server, 4, 5)).result)["레벨"]
    power = custom_ids((await _versus(server, 4, 5)).result)["전투력"]
    data._values.clear()  # 재시작해도 버튼에 적힌 값만으로 그린다
    for user_id in (4, 5, 2):
        drawn.seen.clear()
        click = await _press(server, user_id, power, opened_by=4, at=60)
        assert click.steps == (["defer", "edit"] if user_id == 4 else ["send", "edit"])
        assert drawn.names == ["캐릭5", "캐릭4"]
        assert custom_ids(click.result)["레벨"] == level


async def test_versus_has_no_ranking_button(server, monkeypatch):
    button = discord.ui.Button(
        label="전체 순위", custom_id="mm:rank:power:main:-", row=1
    )
    monkeypatch.setattr("maple_mate.compare.rank.button", lambda ctx: button)
    server.fill(12)
    assert "전체 순위" in labels((await _compare(server, 1)).result)
    assert "전체 순위" not in labels((await _versus(server, 1, 2)).result)


async def test_versus_worlds(server, drawn, monkeypatch):
    server.fill(3)
    server.members[99] = "참여하지 않은 친구"  # `친구 초대하기` 는 없다
    server.join(1, 5_000, 281.0, CHAL)
    server.join(2, 9_000, 282.0, CHAL)
    # 둘 다 있는 쪽에만 전환 버튼이 있고, 강화 운에서는 숨긴다.
    click = await _versus(server, 1, 2)
    assert custom_ids(click.result)["챌린저스"] == "mm:pair:power:chal:1.2"
    assert labels(click.result, 1) == ["챌린저스"]
    assert labels((await _versus(server, 1, 3)).result, 1) == []
    drawn.seen.clear()
    chal = await _press(server, 1, "mm:pair:power:chal:1.2", opened_by=1, at=60)
    assert "챌린저스" in drawn.words and drawn.names == ["캐릭1", "캐릭2"]
    assert custom_ids(chal.result)["본서버"] == "mm:pair:power:main:1.2"

    async def build(ctx):
        assert ctx.only == (1, 2)
        return Screen(b"png", [], [], datetime.now(KST))

    monkeypatch.setattr(luck, "build", build)
    lucky = await _press(server, 1, "mm:pair:luck:-:1.2", opened_by=1)
    assert labels(lucky.result) == ["전투력", "레벨", "강화 운", "아이템"]


async def test_versus_opens_the_world_we_share(server, drawn):
    server.fill(3)
    server.join(1, 5_000, 281.0, CHAL)
    server.join(9, 9_000, 282.0, CHAL)
    click = await _versus(server, 1, 9)
    assert drawn.names == ["캐릭1", "캐릭9"] and "챌린저스" in drawn.words
    assert labels(click.result) == ["전투력", "레벨", "강화 운", "아이템"]
    # 같은 월드의 캐릭터가 없으면 안내로 끝난다.
    server.members[9] = "**별**"
    click = await _versus(server, 2, 9)
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == (
        r"\*\*별\*\* 님과 같은 월드의 캐릭터가 없어 비교할 수 없어요"
    )


# ── 고를 수 없는 사람 ───────────────────────────────────────────────────────


async def test_a_friend_outside_looks_the_same_whatever_the_reason(server):
    """키 없음, 동의 전, 키 무효, 서버를 떠남이 드러나지 않는다."""
    server.fill(3)
    server.has_key.add(50)  # 키는 있고 참여하지 않음. 60 은 키도 없다
    del server.members[3]  # 참여했지만 서버를 떠남
    seen = []
    for other in (60, 50, 3):
        click = await _versus(server, 1, other)
        assert click.steps == ["send", "edit"]  # 채널에는 아무것도 없다
        assert click.log[0][1]["ephemeral"] is True
        message = click.result
        assert files(message) == []
        seen.append((message["embed"].to_dict(), custom_ids(message)))
    assert seen[0] == seen[1] == seen[2]
    [embed, buttons] = seen[0]
    assert embed["description"] == "아직 참여하지 않은 친구예요"
    assert buttons == {"친구 초대하기": "mm:invite"}
    assert server.nexon.total == 0


async def test_invite_from_the_notice_does_not_name_the_friend(server):
    server.fill(2)
    server.members[50] = "고른친구"
    await _versus(server, 1, 50)
    click = await _press(server, 1, "mm:invite", ephemeral=True)
    [post] = [k for n, k in click.log if n == "followup"]
    assert not post.get("ephemeral")
    assert "별명1" in post["embed"].description
    assert "고른친구" not in str(post["embed"].to_dict())


async def test_bots_and_myself(server):
    server.fill(2)
    for other, bot, text in (
        (70, True, "봇과는 비교할 수 없어요"),
        (1, False, "나와 비교할 친구를 골라 주세요"),
    ):
        click = await _versus(server, 1, other, bot=bot)
        assert click.steps == ["send", "edit"]
        assert click.result["embed"].description == text
        assert labels(click.result) == []


async def test_i_must_participate(server):
    server.fill(2)
    server.has_key.add(50)
    for user_id, text in ((99, texts.COMPARE_NO_KEY), (50, texts.COMPARE_NOT_JOINED)):
        for other in (1, 98):  # 참여한 친구를 골랐는지도 드러나지 않는다
            click = await _versus(server, user_id, other)
            assert click.steps == ["send", "edit"]
            assert click.result["embed"].description == text
        click = await _press(server, user_id, "mm:pair:power:main:1.2", opened_by=1)
        assert click.steps == ["send", "edit"] and files(click.result) == []
        assert click.result["embed"].description == text


# ── 버튼의 값 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:pair:power:main:1",
        "mm:pair:power:main:1.1",
        "mm:pair:power:main:1.2.3",
        "mm:pair:power:main:1.A",
        "mm:pair:power:main:",
        "mm:pair:power:main:1.2:3",
        "mm:pair:union:main:1.2",
        "mm:pair:power:moon:1.2",
    ],
)
async def test_a_broken_button_opens_my_first_screen(server, custom_id):
    server.fill(4)
    click = await _press(server, 4, custom_id, opened_by=4)
    assert click.steps == ["defer", "followup"]
    assert click.result["ephemeral"] is True
    assert custom_ids(click.result)["전투력"] == "mm:compare:power:main"


async def test_the_two_must_still_participate(server):
    server.fill(4)
    button = "mm:pair:power:main:1.2"
    assert files((await _press(server, 1, button, opened_by=1)).result)
    server.targets[MAIN] = [
        t for t in server.targets[MAIN] if t.discord_user_id != 2
    ]  # 참여를 취소했다
    for custom_id in (button, "mm:pair:power:main:1.zz", "mm:pair:level:chal:1.2"):
        for user_id in (1, 3):
            click = await _press(server, user_id, custom_id, opened_by=1)
            assert files(click.result) == []
            assert click.result["embed"].description == texts.PAIR_GONE
            assert "별명2" not in str(click.result["embed"].to_dict())
    # 공개된 카드는 그대로 둔다.
    click = await _press(server, 1, button, opened_by=1)
    assert click.steps == ["defer", "followup"] and click.result["ephemeral"] is True


# ── 값이 없을 때와 간격 ─────────────────────────────────────────────────────


@pytest.mark.parametrize("field", ["power", "level"])
async def test_only_the_two_are_reported_missing(server, drawn, field):
    server.fill(5)
    server.nexon.fail |= dict.fromkeys(("o2", "o4"), "OPENAPI00001")
    click = await _press(server, 1, f"mm:pair:{field}:main:1.2", opened_by=1)
    assert files(click.result)[0].filename == "compare.webp"
    assert drawn.names == ["캐릭1"]
    lines = click.result["embed"].description
    assert lines == "별명2 님 기록은 지금 불러올 수 없어요"


async def test_failure_can_be_retried_with_the_same_friend(server, drawn):
    server.fill(4)
    server.nexon.fail |= dict.fromkeys(("o1", "o2"), "OPENAPI00001")
    click = await _versus(server, 1, 2)
    assert click.steps == ["send", "edit"]
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    [(label, custom_id)] = custom_ids(click.result).items()
    assert (label, custom_id) == (texts.RETRY, "mm:retry:pair:power:-:1.2")
    server.nexon.fail.clear()
    data._failed.clear()
    drawn.seen.clear()
    again = await _press(server, 1, custom_id, ephemeral=True, at=60)
    assert again.steps == ["defer", "edit"] and drawn.names == ["캐릭2", "캐릭1"]


async def test_known_values_cost_nothing(server):
    server.fill(5)
    await _compare(server, 1)
    calls = server.nexon.total
    clicks = await asyncio.gather(*(_versus(server, 1, uid) for uid in (2, 3)))
    assert all(click.steps == ["send", "followup", "delete"] for click in clicks)
    assert server.nexon.total == calls
