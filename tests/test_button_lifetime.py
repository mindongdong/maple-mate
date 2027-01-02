"""버튼의 수명, 공개 범위, 누른 사람 기준 (#120, ADR-0034 결정 9·10). 디스코드·넥슨·DB 는 가짜다.

버튼이 달린 화면마다 같은 것을 본다. 옛 버튼은 test_old_buttons 가 본다.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import data, limits
from maple_mate.compare.ids import gear_key
from maple_mate.history.luck import Summary
from maple_mate.onboarding import start
from maple_mate.registration.realm import Realm

from .card_helpers import texts as drawn_texts
from .compare_helpers import GUILD_ID, Click, custom_ids, files, forget_limits
from .test_onboarding_start import ME, Start
from .test_onboarding_start import account as account

ITEM = "mm:item:compare:power:main:2.1.3:weapon"
GEAR = f"mm:gear:main:2:s22:{gear_key('o2', '모자')}"  # 소식의 `내 것과 비교`
BRAGGED = f"mm:gear:main:2:b:{gear_key('o2', '모자')}"  # 자랑 카드의 같은 버튼
SCREENS = [
    "mm:compare:power:main",
    "mm:compare:level:main",
    "mm:compare:luck:-",
    "mm:rank:power:main:0",
    "mm:rank:level:main:1",
    "mm:rank:luck:-:2",
    "mm:pair:power:main:1.2",
    "mm:pair:level:main:1.2",
    "mm:pair:luck:-:1.2",
    ITEM,
    "mm:retry:compare:power:main",
]


@pytest.fixture(autouse=True)
def luck(monkeypatch):
    async def summarize(deps, target, now):
        return Summary(target.discord_user_id * 5, 37, 18)

    monkeypatch.setattr(data, "summarize", summarize)


def _restart() -> None:
    """봇이 다시 떴다. 메모리에 둔 것은 모두 사라진다."""
    data._values.clear()
    data._failed.clear()
    forget_limits()
    limits._busy.clear()
    start._OPEN_COOLDOWN._buckets.clear()
    start._SUBMIT_COOLDOWN._buckets.clear()


async def _press(server, click):
    """뷰를 만든 적이 없는 새 봇이 클릭을 받는다."""
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


def _fill(server, custom_id: str) -> None:
    server.fill(11 if ":rank:" in custom_id else 5)  # 전체 순위는 10명부터다


def _next(message: dict) -> str:
    """그 화면에 달린 비교의 버튼 하나."""
    return next(i for i in custom_ids(message).values() if i.startswith("mm:"))


# ── 수명 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", SCREENS)
@pytest.mark.parametrize(
    "mine", [{"opened_by": 1}, {"ephemeral": True}], ids=["공개", "본인만"]
)
async def test_my_screen_changes_even_after_a_restart(server, custom_id, mine):
    _fill(server, custom_id)
    first = await _press(server, Click(server, 1, custom_id, **mine))
    month = 30 * 86_400
    _restart()
    second = await _press(server, Click(server, 1, custom_id, at=month, **mine))
    for click in (first, second):
        assert click.steps == ["defer", "edit"] and files(click.result)
    _restart()
    again = Click(server, 1, _next(second.result), at=2 * month, **mine)
    assert (await _press(server, again)).steps == ["defer", "edit"]


@pytest.mark.parametrize("step", [start.OPEN_ID, start.JOIN_ID, start.LATER_ID])
async def test_my_start_goes_on_after_a_restart(server, account, step):
    server.fill(2)
    server.has_key.add(ME)
    _restart()
    click = await _press(server, Start(server, custom_id=step))
    screen, told = click.steps[: len(click.steps) - len(click.after)], click.after
    assert screen[0] == "change" and set(screen[1:]) <= {"edit"}
    assert len(told) == (step == "mm:start:join")  # 참여한 뒤의 안내(#281)


async def test_the_news_opens_the_same_gear_after_a_restart(server, monkeypatch):
    """누가 언제 눌러도 소식은 그대로고 본인에게만 새로 보인다. 주인공이 눌러도 같다."""
    server.fill(5)
    drawn = drawn_texts(monkeypatch)
    for user, at in ((5, 0), (2, 30 * 86_400)):
        _restart()
        drawn.clear()
        click = await _press(server, Click(server, user, GEAR, at=at))
        assert click.steps == ["send", "edit"]
        assert click.log[0][1]["ephemeral"] is True and files(click.result)
        assert {"모자", "별명2"} <= {word for word, *_ in drawn}
        assert click.result["embed"].description.startswith("별명2 님이 22성에")
    # 대표를 바꾸면 새 캐릭터의 같은 이름의 모자를 그 아이템이라고 하지 않는다
    [hero] = [t for t in server.targets[Realm.MAIN] if t.discord_user_id == 2]
    server.targets[Realm.MAIN].remove(hero)
    server.targets[Realm.MAIN].append(replace(hero, ocid="new"))
    click = await _press(server, Click(server, 5, GEAR, at=60 * 86_400))
    who = texts.GEAR_NOT_WORN.format(who="별명2 님")
    assert click.result["embed"].description == who and not files(click.result)


# ── 공개 범위 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", [*SCREENS, GEAR, BRAGGED])
@pytest.mark.parametrize("opened_by", [1, None], ids=["남의 화면", "소식"])
async def test_a_message_of_others_stays(server, custom_id, opened_by):
    _fill(server, custom_id)
    click = await _press(server, Click(server, 5, custom_id, opened_by=opened_by))
    # edit 은 방금 보낸 본인만 보는 메시지를 채운다. 누른 메시지를 바꾸는 defer 는 없다.
    assert click.steps == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True and files(click.result)


@pytest.mark.parametrize("custom_id", [*SCREENS, GEAR])
async def test_a_failure_is_told_only_to_the_one_who_pressed(server, custom_id):
    server.fill(5)
    server.nexon.fail = {f"o{uid}": "OPENAPI00001" for uid in range(1, 6)}
    if ":luck:" in custom_id:  # 강화 운은 개인 키로 받는다
        server.has_key -= set(range(1, 6)) - {5}
    others = await _press(server, Click(server, 5, custom_id, opened_by=1))
    assert others.steps == ["send", "edit"]
    assert others.log[0][1]["ephemeral"] is True


# ── 누른 사람 기준 ──────────────────────────────────────────────────────────


async def test_the_two_on_a_card_stay_the_same_for_anyone(server, monkeypatch):
    server.fill(5)
    drawn = drawn_texts(monkeypatch)
    pair = "mm:pair:power:main:1.2"
    click = await _press(server, Click(server, 5, pair, opened_by=1))
    names = {word for word, *_ in drawn}
    assert {"별명1", "별명2"} <= names and "별명5" not in names
    assert click.steps == ["send", "edit"]


async def test_the_two_are_checked_every_time(server):
    server.fill(3)
    for world in server.targets.values():
        world[:] = [t for t in world if t.discord_user_id != 2]  # 참여를 취소했다
    click = await _press(server, Click(server, 1, "mm:pair:power:main:1.2"))
    assert click.result["embed"].description == texts.PAIR_GONE
    assert files(click.result) == [] and server.nexon.total == 0


@pytest.mark.parametrize("custom_id", [*SCREENS, GEAR, "mm:invite"])
async def test_an_outsider_sees_only_the_way_in(server, custom_id):
    server.fill(5)
    click = await _press(server, Click(server, 50, custom_id, opened_by=1))
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert custom_ids(click.result) == {"시작하기": start.OPEN_ID}
    assert click.steps == ["send", "edit"] and server.nexon.total == 0


async def test_joining_from_a_message_of_others_is_mine(server, account):
    server.has_key.add(ME)
    click = Start(server, custom_id=start.JOIN_ID, opened_by=1, ephemeral=False)
    await _press(server, click)
    assert account.joined == [(GUILD_ID, ME)]
    assert click.steps[0] == "send" and click.log[0][1]["ephemeral"] is True
