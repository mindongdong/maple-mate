"""남용 방지 (#142) — 너무 자주 누르기, 채널 도배, 넥슨 호출 한도.

막히는 쪽과 평소 쓰는 쪽을 함께 본다. 시각은 클릭의 `at`(초)이고, 받은 값의 나이는 `clock` 이 정한다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.compare import commands, data, ids, limits
from maple_mate.compare.context import Context, Screen
from maple_mate.compare.item import SLOTS
from maple_mate.registration.realm import Realm

from .compare_helpers import CHANNEL_ID, WRITERS, Click, custom_ids, files, labels

POWER, LEVEL = "mm:compare:power:main", "mm:compare:level:main"
WAIT = "잠시 뒤에 다시 눌러 주세요"


@pytest.fixture
def cheap(monkeypatch):
    """카드를 그리지 않는다. drawn = 그린 수."""
    state = SimpleNamespace(drawn=0)

    async def build(ctx: Context) -> Screen:
        state.drawn += 1
        now = datetime.now(data.KST)
        return Screen(b"png", cast=ctx.players[:3], missing=(), as_of=now)

    for field in commands.FIELDS.values():
        monkeypatch.setattr(field, "build", build)
    return state


@pytest.fixture
def clock(monkeypatch):
    """`data.py` 의 시계. passed 만큼 지난 것으로 본다."""
    state = SimpleNamespace(passed=timedelta())
    real = datetime
    monkeypatch.setattr(
        data, "datetime", SimpleNamespace(now=lambda tz: real.now(tz) + state.passed)
    )
    return state


async def _run(server, user_id: int, **kwargs) -> Click:
    """`/비교`"""
    click = Click(server, user_id, **kwargs)
    await commands.handle_compare(server.deps, click)
    return click


async def _versus(server, user_id: int, other: int, **kwargs) -> Click:
    """우클릭 `나와 비교`"""
    click = Click(server, user_id, **kwargs)
    member = SimpleNamespace(id=other, bot=False, display_name=f"별명{other}")
    await commands.handle_versus(server.deps, click, member)
    return click


async def _press(server, user_id: int, custom_id: str = POWER, **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **{"opened_by": user_id} | kwargs)
    await commands.handle_component(click)
    return click


def _held(click: Click) -> bool:
    """본인에게만 기다리라고 했는지."""
    if WAIT not in (click.result["embed"].description or ""):
        return False
    assert files(click.result) == []
    if click.steps == ["defer", "followup"]:
        assert click.result["ephemeral"] is True
    else:
        assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"]
    return True


def _posted(click: Click) -> bool:
    return click.steps == ["send", "followup", "delete"]


def _only_me(click: Click, note: str = texts.COMPARE_ONLY_ME) -> bool:
    """올리는 대신 불러오는 중 자리에 카드를 보여 줬는지."""
    lines = (click.result["embed"].description or "").split("\n")
    shown = click.steps == ["send", "edit"] and len(files(click.result)) == 1
    return shown and lines[0] == note


# ── 화면을 그리는 모든 행동 ─────────────────────────────────────────────────


async def test_the_eleventh_press_in_twenty_seconds_waits(server, cheap):
    server.fill(3)
    for second in range(10):
        assert not _held(await _press(server, 1, at=second))
    held = await _press(server, 1, LEVEL, at=10)
    assert _held(held) and cheap.drawn == 10
    assert custom_ids(held.result) == {texts.RETRY: ids.retry_id(LEVEL)}
    assert not _held(await _press(server, 2, at=10))
    assert not _held(await _press(server, 1, at=21))


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:rank:power:main:0",
        "mm:pair:level:main:1.2",
        "mm:info:compare:power:main:1.2:hat:0",
        "mm:brag:main:hat",
        "mm:invite",
    ],
)
async def test_every_button_waits_and_retries_itself(server, cheap, custom_id):
    server.fill(3)
    for _ in range(10):
        await _press(server, 1)
    held = await _press(server, 1, custom_id)
    assert _held(held)
    assert custom_ids(held.result) == {texts.RETRY: ids.retry_id(custom_id)}


async def test_the_wait_of_the_detail_is_a_new_message(server, cheap):
    """보던 줄 화면을 안내로 덮지 않는다. `다시 시도` 는 그 안내를 카드로 바꾼다."""
    server.fill(3)
    for _ in range(10):
        await _press(server, 1)
    detail = "mm:info:compare:power:main:2.1.3:hat"
    for opened in ({"opened_by": 1}, {"opened_by": 2}, {"ephemeral": True}):
        held = await _press(server, 1, detail, **opened)
        assert held.steps == ["send", "edit"] and _held(held)
        assert custom_ids(held.result) == {texts.RETRY: ids.retry_id(detail)}
    click = await _press(server, 1, ids.retry_id(detail), ephemeral=True, at=21)
    assert click.steps == ["defer", "edit"] and files(click.result)


async def test_a_walk_through_every_slot_does_not_wait(server):
    """`/비교` 부터 25번으로 24부위를 다 본다. 장비는 전투력과 함께 받아 두어 넥슨을 부르지 않는다."""
    server.fill(4)
    for uid in range(1, 5):
        gear = [
            {"item_name": slot, "item_equipment_slot": slot} for slot in SLOTS.values()
        ]
        server.nexon.worn[f"o{uid}"] = gear
    screen = (await _run(server, 1)).result
    asked, seen, pressed = server.nexon.total, [], custom_ids(screen)["아이템"]
    while pressed.split(":")[-1] not in seen:
        seen.append(pressed.split(":")[-1])
        click = await _press(server, 1, pressed, at=len(seen) / 2)
        assert not _held(click)
        pressed = custom_ids(click.result)["다음"]
    assert seen == list(SLOTS) and len(seen) + 1 == 25
    assert server.nexon.total == asked
    # 한도는 따로 세어, 다 넘긴 뒤에도 분야를 바꿀 수 있다.
    assert not _held(await _press(server, 1, LEVEL, at=13))
    for _ in range(6):
        assert not _held(await _press(server, 1, pressed, at=13))
    held = await _press(server, 1, pressed, at=13)
    assert _held(held)
    assert custom_ids(held.result) == {texts.RETRY: ids.retry_id(pressed)}


async def _in(server, guild_id: int, custom_id: str, at: float) -> Click:
    click = Click(server, 1, custom_id, opened_by=1, at=at)
    click.guild_id = guild_id
    await commands.handle_component(click)
    return click


async def test_one_person_has_one_limit_over_all_servers(server, cheap):
    """세 서버를 오가며 평범하게 눌러도 걸리지 않는다. 한 사람의 몫은 모든 서버를 더해 센다."""
    server.fill(3)
    for turn in range(15):
        assert not _held(await _in(server, turn % 3 + 1, POWER, turn))
    held = await _in(server, 4, POWER, 15)
    assert _held(held) and cheap.drawn == 15
    other = Click(server, 2, POWER, opened_by=2, at=15)
    await commands.handle_component(other)
    assert not _held(other)
    assert not _held(await _in(server, 4, POWER, 21))


async def test_items_have_a_limit_over_all_servers_too(server):
    server.fill(2)
    pressed = "mm:item:compare:power:main:1.2:hat"
    drawn = [await _in(server, turn % 4 + 1, pressed, turn / 4) for turn in range(41)]
    assert [_held(click) for click in drawn] == [False] * 40 + [True]


async def test_a_long_line_of_cards_is_a_wait(server, cheap, monkeypatch):
    server.fill(3)

    async def crowded(ctx: Context) -> Screen:
        raise limits.TooSoon(5.0)

    monkeypatch.setattr(commands.FIELDS["power"], "build", crowded)
    held = await _press(server, 1)
    assert _held(held)
    assert custom_ids(held.result) == {texts.RETRY: ids.retry_id(POWER)}


async def test_commands_wait_too(server, cheap):
    server.fill(3)
    for _ in range(10):
        await _press(server, 1)
    compared, versus = await _run(server, 1), await _versus(server, 1, 2)
    assert _held(compared) and _held(versus)
    first = {texts.RETRY: "mm:retry:compare:power:-"}
    assert custom_ids(compared.result) == first
    pair = ids.retry_id(ids.pair_id("power", None, (1, 2)))
    assert custom_ids(versus.result) == {texts.RETRY: pair}
    assert not _held(await _press(server, 1, pair, at=21))


async def test_a_server_has_a_limit_of_its_own(server, cheap):
    server.fill(7)
    for turn in range(60):
        assert not _held(await _press(server, turn % 6 + 1, at=turn / 2))
    held = await _press(server, 7, at=31)
    assert _held(held) and cheap.drawn == 60
    other = Click(server, 7, POWER, opened_by=7, at=31)
    other.guild_id = 2
    await commands.handle_component(other)
    assert not _held(other)
    assert not _held(await _press(server, 7, at=61))


async def test_one_person_can_not_use_up_the_server(server, cheap):
    """한 사람이 5분 내내 1초마다 눌러도, 5초마다 분야를 바꾸는 친구는 한 번도 기다리지 않는다."""
    server.fill(3)
    held = 0
    for second in range(300):
        held += _held(await _press(server, 1, at=second))
        if second % 5 == 0:
            assert not _held(await _press(server, 2, LEVEL, at=second))
    assert held > 100


def test_two_people_can_not_use_up_the_items_of_the_server(server):
    """둘이 5분 내내 0.5초마다 부위를 넘겨도, 5초마다 넘기는 친구는 한 번도 기다리지 않는다."""

    def waits(uid: int, at: float) -> bool:
        try:
            limits.act(Click(server, uid, "mm:item:compare:power:main:1.2:hat", at=at))
        except limits.TooSoon:
            return True
        return False

    held = 0
    for tick in range(600):
        held += waits(1, tick / 2) + waits(2, tick / 2)
        if tick % 10 == 0:
            assert not waits(3, tick / 2)
    assert held > 100


async def test_twenty_friends_after_one_news_are_not_held(server, cheap):
    """소식 하나에 20명이 몰려 1분 안에 저마다 열고 분야를 두 번 바꾼다."""
    server.fill(20)
    for turn, custom_id in enumerate((LEVEL, POWER, "mm:compare:luck:-")):
        for uid in range(1, 21):
            click = await _press(
                server, uid, custom_id, opened_by=None, at=turn * 15 + uid / 2
            )
            assert not _held(click)


# ── 채널에 올리는 글 ────────────────────────────────────────────────────────


async def test_the_fourth_card_in_a_minute_is_only_for_me(server, cheap):
    server.fill(3)
    assert _posted(await _run(server, 1))
    assert _posted(await _versus(server, 1, 2, at=5))
    assert _posted(await _run(server, 1, at=10))
    fourth = await _run(server, 1, at=15)
    assert _only_me(fourth) and cheap.drawn == 4
    assert labels(fourth.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]
    assert _only_me(await _versus(server, 1, 2, at=16))
    # 채널을 옮겨도 같고, 남과 1분 뒤의 나는 그대로 올린다.
    assert _only_me(await _run(server, 1, at=17, channel_id=CHANNEL_ID + 1))
    assert _posted(await _run(server, 2, at=18))
    assert _posted(await _run(server, 1, at=61))


async def test_the_seventh_card_in_a_channel_is_only_for_me(server, cheap):
    server.fill(4)
    for turn in range(6):
        assert _posted(await _run(server, turn % 3 + 1, at=turn))
    assert _only_me(await _run(server, 4, at=7))
    assert _posted(await _run(server, 4, at=8, channel_id=CHANNEL_ID + 1))
    assert _posted(await _run(server, 4, at=61))


async def test_one_person_can_not_fill_the_channel(server, cheap):
    """한 사람이 10분 내내 `/비교` 를 되풀이해도 채널에는 1분에 3장이고, 친구의 카드는 올라간다."""
    server.fill(3)
    posted = 0
    for second in range(0, 600, 3):
        posted += _posted(await _run(server, 1, at=second))
        if second % 60 == 30:
            assert _posted(await _run(server, 2, at=second))
    assert posted <= 30


@pytest.mark.parametrize(
    ("thread", "given", "may"), WRITERS.values(), ids=WRITERS.keys()
)
async def test_a_card_is_posted_only_where_i_can_write(
    server, cheap, thread, given, may
):
    """쓸 수 없는 채널에서는 나만 본다. 올린 것이 아니라 분당 세 장에 세지 않는다."""
    server.fill(3)
    friend = SimpleNamespace(id=2, bot=False, display_name="별명2")
    for at, run in enumerate(
        (
            lambda click: commands.handle_compare(server.deps, click),
            lambda click: commands.handle_versus(server.deps, click, friend),
        )
    ):
        click = Click(server, 1, at=at)
        click.channel, click.permissions = thread, discord.Permissions(**given)
        await run(click)
        assert _posted(click) is may
        if not may:
            assert _only_me(click, texts.COMPARE_CLOSED)
    assert server.counted["compare_card"] == 2 * may
    for at in range(3 - 2 * may):
        assert _posted(await _run(server, 1, at=10 + at))


async def test_what_is_not_posted_is_not_counted(server, cheap, monkeypatch):
    """실패한 것, 참여하지 않은 사람, 버튼은 채널에 올리지 않으므로 세지 않는다."""
    server.fill(3)

    async def broken(ctx):
        raise RuntimeError("x")

    with monkeypatch.context() as patch:
        patch.setattr(commands.FIELDS["power"], "build", broken)
        for _ in range(4):
            assert not _posted(await _run(server, 1))
    for _ in range(4):
        await _press(server, 1)
        await _run(server, 50)
    for _ in range(2):
        assert _posted(await _run(server, 1))


async def test_the_note_comes_before_the_missing_friends(server):
    server.fill(3)
    server.nexon.fail["o3"] = "OPENAPI00009"
    for _ in range(3):
        assert _posted(await _run(server, 1))
    text = (await _run(server, 1)).result["embed"].description
    note, missing = text.split("\n")
    assert note == texts.COMPARE_ONLY_ME and missing.startswith("별명3 님은")


async def test_invites_in_many_channels_stop_at_three(server):
    server.fill(1)
    for channel_id in (1, 2, 3):
        click = await _press(server, 1, "mm:invite", channel_id=channel_id)
        assert click.result["embed"].description == texts.INVITE_POSTED
    held = await _press(server, 1, "mm:invite", channel_id=4)
    assert _held(held)
    assert custom_ids(held.result) == {texts.RETRY: "mm:invite"}
    # 올리지 않았으니 그 채널의 오늘 한 번은 남아 있다.
    later = await _press(server, 1, "mm:invite", channel_id=4, at=61)
    assert later.result["embed"].description == texts.INVITE_POSTED


# ── 넥슨 호출 ───────────────────────────────────────────────────────────────

KINDS = ("power", "level", "item")


async def _load(server, user_id: int, kind: str, at: float) -> data.Loaded | None:
    """카드를 그리지 않고 값만 모은다. 간격에 걸렸거나 넥슨 장애면 None."""
    click = Click(server, user_id, at=at)
    people = await data.participants(server.deps, server.guild)
    ctx = Context(server.deps, click, people, Realm.MAIN)
    try:
        return await data.load(ctx, kind, 10.0)
    except (limits.TooSoon, data.Unavailable):
        return None


async def test_calls_do_not_grow_with_presses(server, clock):
    """모두가 두 시간 내내 10초마다 눌러도, 40분마다 한 번 누른 것과 부르는 수가 같다."""
    server.fill(4)
    for second in range(0, 7200, 10):
        clock.passed = timedelta(seconds=second)
        for uid in (1, 2, 3, 4):
            for kind in KINDS:
                await _load(server, uid, kind, second)
    # 40분마다: 전투력 13회. 레벨과 아이템이 함께 온다. 길드는 기억한다.
    assert all(server.nexon.calls[f"o{uid}"] == 3 * 13 for uid in (1, 2, 3, 4))


@pytest.mark.parametrize("why", ["갱신 전", "새 캐릭터"])
async def test_a_friend_nexon_does_not_know_yet_is_not_asked_again(
    server, clock, monkeypatch, why
):
    server.fill(4)
    if why == "갱신 전":
        server.nexon.fail["o4"] = "OPENAPI00009"
    else:

        async def no_power(nexon, ocid, today, cache, original=data.fetch_best_power):
            best = await original(nexon, ocid, today, cache=cache)
            return SimpleNamespace(value=None) if ocid == "o4" else best

        monkeypatch.setattr(data, "fetch_best_power", no_power)
        server.nexon.born["o4"] = datetime.now(data.KST).date().isoformat()
    await _load(server, 1, "power", 0)
    asked = server.nexon.calls["o4"]
    for second in range(10, 29 * 60, 10):
        clock.passed = timedelta(seconds=second)
        loaded = await _load(server, second // 10 % 3 + 1, "power", second)
        assert len(loaded.values) == 3 and loaded.missing[0][0] == "별명4"
    assert server.nexon.calls["o4"] == asked
    clock.passed = timedelta(minutes=31)
    await _load(server, 1, "power", 31 * 60)
    assert server.nexon.calls["o4"] == 2 * asked


async def test_an_outage_is_asked_once_in_thirty_seconds(server, clock):
    server.fill(4)
    server.nexon.fail["o4"] = "OPENAPI00001"
    for second in range(0, 300, 2):
        clock.passed = timedelta(seconds=second)
        loaded = await _load(server, second // 2 % 3 + 1, "level", second)
        assert len(loaded.values) == 3
    assert server.nexon.calls["o4"] == 10


async def test_a_friend_who_comes_back_is_shown(server, clock):
    """잠깐 실패한 친구는 30초 뒤에 누르면 다시 나온다."""
    server.fill(3)
    server.nexon.fail["o3"] = "OPENAPI00001"
    assert len((await _load(server, 1, "level", 0)).values) == 2
    server.nexon.fail.clear()
    clock.passed = timedelta(seconds=31)
    assert len((await _load(server, 1, "level", 31)).values) == 3


def test_the_limits_leave_room_for_others():
    """한 사람이 쓸 수 있는 가장 많은 수가 서버나 채널의 절반을 넘지 않는다."""
    for *limited, shared in (limits._ACTIONS, limits._POSTS):
        mine = limited[0]
        assert mine._rate * (shared._per / mine._per) <= shared._rate / 2
