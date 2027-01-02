"""일정을 만들고 누르는 길을 봇 전체와 실제 Postgres 로 따라간다. 디스코드는 가짜다 (#413)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
import sqlalchemy as sa

from maple_mate.bot import texts
from maple_mate.compare import limits
from maple_mate.nexon.client import KST
from maple_mate.plan import commands, picture, post, rules, service
from maple_mate.plan.rules import BOSSES, Draft, What

from ..guild_helpers import refusal
from ..plan_helpers import CHANNEL, GUILD, NO_ACCESS, Click, Server, make_bot
from .helpers import bot as with_db
from .helpers import fetch
from .test_accounts import add_characters, add_profile, join

pytestmark = pytest.mark.db

ME, FRIEND, THIRD, STRANGER = 101, 102, 103, 104
SEREN = What(BOSSES["seren"], "hard")


class World:
    def __init__(self, sf) -> None:
        self.sf = sf
        self.server = Server(ME, FRIEND, THIRD, STRANGER)
        self.bot = make_bot(sf, self.server)

    async def press(self, user, custom_id, *values, **how) -> Click:
        click = Click(self.bot, self.server, user, custom_id, *values, **how)
        await self.bot.on_interaction(click)
        return click

    async def command(self, user, **how) -> Click:
        self.bot.tree.clear_commands(guild=None)
        commands.setup(self.bot)
        click = Click(self.bot, self.server, user, **how)
        await self.bot.tree.get_command("일정").callback(click)
        return click

    async def make(self, *people, what=SEREN, days=2) -> tuple[int, int]:
        """people 의 첫 사람이 올리고 나머지가 누른 (일정, 카드) 번호."""
        made = await post.publish(
            self.bot, self.server.channel, what, _start(days), people[0]
        )
        card = made.saved.plan.message_id
        for user in people[1:]:
            await self.press(user, f"mm:plan:join:{made.saved.plan.id}", card=card)
        return made.saved.plan.id, card


def _start(days: int) -> datetime:
    return rules.start_at(datetime.now(KST).date() + timedelta(days=days), 1290)


def forget_presses() -> None:
    """앞 테스트가 누른 수를 잊는다."""
    kept = (commands._PRESSES, commands._WELCOMES, *limits._POSTS)
    for cooldown in kept:
        cooldown._buckets.clear()
    limits._busy.clear()
    post.stale.clear()


async def no_picture(*args) -> None:
    """글로 된 카드를 본다. 그림은 `test_plan_picture.py` 가 본다."""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    forget_presses()
    monkeypatch.setattr(picture, "draw", no_picture)


@pytest.fixture
def run(user_db):
    def go[T](work: Callable[[World], Awaitable[T]]) -> T:
        return with_db(user_db, lambda sf: work(World(sf)))

    return go


def _tomorrow() -> str:
    return f"{datetime.now(KST).date() + timedelta(days=1):%Y%m%d}"


# ── 만들기 ──────────────────────────────────────────────────────────────────


def test_from_the_command_to_the_card(run, user_db):
    async def go(world):
        seen = await world.command(ME)
        seen = await world.press(ME, seen.items["what"].custom_id, "seren")
        assert [i for i in seen.items] == ["what", "level", "close"]
        seen = await world.press(ME, seen.items["level"].custom_id, "hard")
        assert seen.items["make"].disabled and texts.PLAN_PICK_WHEN in seen.said
        seen = await world.press(ME, seen.items["day"].custom_id, _tomorrow())
        assert seen.items["make"].disabled
        seen = await world.press(ME, seen.items["time"].custom_id, "1290")
        assert not seen.items["make"].disabled
        assert seen.buttons == ["매주 같은 때", "만들기", "처음으로"]
        make = seen.items["make"].custom_id
        done = await world.press(ME, make)
        assert done.said == "하드 세렌 약속을 이 채널에 올렸어요"
        assert done.buttons == ["일정 카드 보기", "처음으로"]
        again = await world.press(ME, make)  # 화면이 바뀌기 전에 한 번 더
        assert again.said == done.said
        return world.server

    server = run(go)
    [sent] = server.sent
    head, at, who, foot = sent["content"].split("\n")
    assert head == "**하드 세렌 약속 · 1/6명**" and who == f"별명{ME}"
    assert at.count("<t:") == 2
    assert foot == f"-# 별명{ME} 님이 올린 일정 · 시작 30분 전에 이 채널에서 불러요"
    assert sent["mentions"] == {"parse": []}
    assert server.labels(900) == ["같이 가기", "빠지기", "일정 관리", "일정 추가"]
    day, minute = rules.split(fetch(user_db, "SELECT start_at FROM plan")[0][0])
    assert (f"{day:%Y%m%d}", minute) == (_tomorrow(), 1290)
    counted = fetch(user_db, "SELECT item, count FROM usage_metric")
    assert counted == [("plan_new", 1)]


def test_a_title_is_cleaned_and_shown_before_it_goes_up(run, user_db):
    async def go(world):
        asked = await world.press(ME, "mm:plan:what", "other")
        assert asked.modal.custom_id == "mm:plan:title"
        typed = "**@everyone** [길드]\n플래그 레이스\u202e 🎉"
        seen = await world.press(ME, "mm:plan:title", typed=typed)
        assert "**everyone 길드 플래그 레이스**" in seen.said
        seen = await world.press(ME, seen.items["day"].custom_id, _tomorrow())
        seen = await world.press(ME, seen.items["time"].custom_id, "1200")
        await world.press(ME, seen.items["make"].custom_id)
        return world.server.sent[0]["content"]

    assert run(go).startswith("**everyone 길드 플래그 레이스 · 1명**\n<t:")
    assert fetch(user_db, "SELECT title FROM plan") == [
        ("everyone 길드 플래그 레이스",)
    ]


@pytest.mark.parametrize("typed", ["", "🎉🎉", "\u200b\u3164", "@#*_<>"])
def test_a_title_with_nothing_left_is_asked_again(run, typed):
    async def go(world):
        seen = await world.press(ME, "mm:plan:title", typed=typed)
        return seen.said, "what" in seen.items

    said, first = run(go)
    assert texts.PLAN_TITLE_AGAIN in said and first


def _code(what=SEREN, day=None, minute=1290) -> str:
    return Draft(what, day or datetime.now(KST).date() + timedelta(days=1), minute).code


@pytest.mark.parametrize(
    "code",
    [
        *("", "b.seren.hard", "b.seren.god:20270105:1290:-", "x:y:z:w"),
        *("o.@everyone:20270105:1290:-", "b.seren.hard:20270105:1291:-"),
        "b.seren.hard:99999999:1290:-",
        "b.seren.hard:20200105:1290:-",  # 지난 날
        "b.seren.hard:20990105:1290:-",  # 14일 밖
        "b.seren.hard:-:-:-",
    ],
)
@pytest.mark.parametrize("step", ["make", "day", "time"])
def test_a_forged_value_makes_nothing(run, user_db, step, code):
    async def go(world):
        seen = await world.press(ME, f"mm:plan:{step}:{code}", "x")
        assert seen.screens and world.server.sent == []
        assert "make" not in seen.items or seen.items["make"].disabled

    run(go)
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_the_channel_is_where_it_was_pressed(run, user_db):
    """버튼에 다른 채널을 담아 보내도 쓰지 않는다."""

    async def go(world):
        code = _code().removesuffix(":-")
        await world.press(ME, f"mm:plan:make:{code}:999")

    run(go)
    assert fetch(user_db, "SELECT guild_id, channel_id FROM plan") == [(GUILD, CHANNEL)]


def test_where_it_cannot_go_up(run, user_db):
    async def go(world):
        make = f"mm:plan:make:{_code()}"
        quiet = discord.Permissions(view_channel=True)
        said = [
            (await world.command(ME, may_write=False)).said,
            (await world.press(ME, make, may_write=False)).said,
            (await world.press(ME, make, mate=quiet)).said,
            # 고르기 전에 알린다
            (await world.command(ME, mate=quiet)).said,
            (await world.press(ME, "mm:plan:new", mate=quiet)).said,
        ]
        world.server.fails["send"] = NO_ACCESS
        said.append((await world.press(ME, make)).said)
        world.server.fails["send"] = refusal(500)
        said.append((await world.press(ME, make)).said)
        return said

    mine, mate = texts.PLAN_CANNOT_WRITE, texts.PLAN_CLOSED
    assert run(go) == [mine, mine, *[mate] * 4, texts.BROKEN]
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_my_plan_opens_where_mate_cannot_write(run):
    """메이트가 글을 못 쓰게 된 채널에서도 내 일정은 고치거나 지울 수 있다."""

    async def go(world):
        await world.press(ME, f"mm:plan:make:{_code()}")
        quiet = discord.Permissions(view_channel=True)
        return await world.command(ME, mate=quiet)

    seen = run(go)
    assert "pick" in seen.items and texts.PLAN_CLOSED in seen.said


def test_the_limits_are_told(run):
    async def go(world):
        days = [datetime.now(KST).date() + timedelta(days=n) for n in range(1, 5)]
        said = []
        for day in days:
            for cooldown in limits._POSTS:
                cooldown._buckets.clear()
            seen = await world.press(ME, f"mm:plan:make:{_code(day=day)}")
            said.append(seen.said)
        return said

    assert run(go)[-1] == "한 서버에는 다가오는 일정을 3개까지 올릴 수 있어요"


def test_posting_too_fast_keeps_the_screen(run):
    """채널에 올리는 다른 카드와 함께 센다."""

    async def go(world):
        days = [datetime.now(KST).date() + timedelta(days=n) for n in range(1, 5)]
        for day in days:
            seen = await world.press(ME, f"mm:plan:make:{_code(day=day)}")
        return seen

    seen = run(go)
    assert "잠시 뒤에" in seen.said and not seen.items["make"].disabled


def test_nothing_private_reaches_the_log(run, caplog):
    """제목은 custom_id 에 담겨 다닌다. 실패해도 단계의 이름만 남긴다."""
    caplog.set_level(logging.DEBUG)
    title = What(title="비밀 제목")

    async def go(world):
        world.server.fails["send"] = RuntimeError("boom")
        seen = await world.press(ME, f"mm:plan:make:{_code(title)}")
        assert seen.said == texts.BROKEN
        world.server.fails.clear()
        plan_id, card = await world.make(ME, FRIEND, what=title)
        world.server.fails |= {"edit": refusal(500), "send": refusal(500)}
        await world.press(THIRD, f"mm:plan:join:{plan_id}", card=card)
        await world.press(ME, f"mm:plan:drop:{plan_id}")

    run(go)
    assert "make" in caplog.text and "비밀" not in caplog.text


# ── 채널의 카드 ─────────────────────────────────────────────────────────────


def test_coming_and_going_changes_the_card(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME)
        join_id, leave_id = f"mm:plan:join:{plan_id}", f"mm:plan:leave:{plan_id}"
        said = []
        for user, pressed in (
            *((FRIEND, join_id), (FRIEND, join_id), (THIRD, join_id)),
            *((ME, leave_id), (ME, leave_id)),
        ):
            seen = await world.press(user, pressed, card=card)
            lines = world.server.text(card).split("\n")
            said.append((lines[0].split(" · ")[1], lines[2], len(seen.screens)))
        assert len(world.server.sent) == 1  # 새 글은 없다
        return said

    me, friend, third = (f"별명{u}" for u in (ME, FRIEND, THIRD))
    assert run(go) == [
        (
            "2/6명**",
            f"{me} · {friend}",
            1,
        ),  # 메이트를 시작하지 않은 사람에게 한 번 권한다
        ("2/6명**", f"{me} · {friend}", 0),
        ("3/6명**", f"{me} · {friend} · {third}", 1),
        ("2/6명**", f"{friend} · {third}", 0),
        ("2/6명**", f"{friend} · {third}", 0),
    ]
    counted = fetch(user_db, "SELECT count FROM usage_metric WHERE item = 'plan_join'")
    assert counted == [(2,)]


def test_a_card_is_not_covered_by_a_plan_being_posted(run):
    """올리는 중인 일정의 번호를 지어내 남의 카드에서 누른다."""

    async def go(world):
        _, card = await world.make(ME)
        before = world.server.text(card)
        where = {"guild_id": GUILD, "channel_id": world.server.channel.id}
        made = await service.create(
            world.sf, What(title="다른 일정"), _start(3), THIRD, _start(0), **where
        )
        said = []
        for step in ("join", "leave"):
            pressed = f"mm:plan:{step}:{made.saved.plan.id}"
            said.append((await world.press(FRIEND, pressed, card=card)).said)
        return said, world.server.text(card) == before

    assert run(go) == ([texts.PLAN_GONE] * 2, True)


def test_a_participant_is_not_asked_to_start(run, user_db):
    add_profile(user_db, FRIEND)
    add_characters(user_db, FRIEND, "a")
    join(user_db, (GUILD, FRIEND))

    async def go(world):
        plan_id, card = await world.make(ME)
        friend = await world.press(FRIEND, f"mm:plan:join:{plan_id}", card=card)
        third = await world.press(THIRD, f"mm:plan:join:{plan_id}", card=card)
        return friend.screens, third.said, third.buttons

    assert run(go) == ([], texts.PLAN_JOINED, ["시작하기"])


def test_a_full_boat(run):
    limbo = What(BOSSES["limbo"], "hard")

    async def go(world):
        plan_id, card = await world.make(ME, FRIEND, THIRD, what=limbo)
        seen = await world.press(STRANGER, f"mm:plan:join:{plan_id}", card=card)
        return seen.said, world.server.text(card).split("\n")[0]

    assert run(go) == (texts.PLAN_FULL, "**하드 림보 약속 · 3/3명**")


def test_two_at_the_last_seat_and_the_card_is_right(run):
    limbo = What(BOSSES["limbo"], "hard")

    async def go(world):
        plan_id, card = await world.make(ME, FRIEND, what=limbo)
        seen = await asyncio.gather(
            *(
                world.press(u, f"mm:plan:join:{plan_id}", card=card)
                for u in (THIRD, STRANGER)
            )
        )
        people = (await service.load(world.sf, plan_id)).people
        names = world.server.text(card).split("\n")[2]
        assert names == " · ".join(f"별명{u}" for u in people)
        return sorted(click.said for click in seen)

    assert run(go) == sorted([texts.PLAN_FULL, texts.PLAN_JOINED])


def test_the_last_one_out_cancels_quietly(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME)
        await world.press(ME, f"mm:plan:leave:{plan_id}", card=card)
        return world.server, card

    server, card = run(go)
    head, at, foot = server.text(card).split("\n")
    assert head == "**하드 세렌 약속이 취소됐어요**" and ":R>" not in at
    assert foot == f"-# 별명{ME} 님이 올린 일정"
    assert server.labels(card) == ["일정 추가"] and len(server.sent) == 1
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_what_is_not_this_card_changes_nothing(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        other_id, other = await world.make(FRIEND)
        before = dict(world.server.cards[card])
        said = []
        for value in (other_id, 0, 10**17, "", "x", "-1", "9" * 30, f"{plan_id} ", "١"):
            for step, user in (("join", THIRD), ("leave", FRIEND)):
                seen = await world.press(user, f"mm:plan:{step}:{value}", card=card)
                said.append(seen.said)
            commands._PRESSES._buckets.clear()
        assert world.server.cards[card] == before
        assert (await service.load(world.sf, other_id)).people == (FRIEND,)
        return set(said)

    assert run(go) == {texts.PLAN_GONE}


def test_pressing_one_card_too_often(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        said = []
        for n in range(7):
            kind = "join" if n % 2 == 0 else "leave"
            seen = await world.press(FRIEND, f"mm:plan:{kind}:{plan_id}", card=card)
            said.append("잠시 뒤에" in seen.said)
        other = await world.press(THIRD, f"mm:plan:join:{plan_id}", card=card)
        return said, "잠시 뒤에" in other.said

    assert run(go) == ([False] * 6 + [True], False)


def test_a_card_someone_deleted_is_a_cancelled_plan(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        del world.server.cards[card]
        other = f"mm:plan:move:{plan_id}:{_tomorrow()}:1290"
        seen = await world.press(ME, other)
        return seen.said, len(world.server.sent)

    assert run(go) == (texts.PLAN_GONE, 1)  # 부르지 않는다
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_when_the_card_cannot_be_edited_the_press_still_counts(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        world.server.fails["edit"] = refusal(503)
        seen = await world.press(FRIEND, f"mm:plan:join:{plan_id}", card=card)
        said = [s["embed"].description for s in seen.screens]
        return said[0], (await service.load(world.sf, plan_id)).people, post.stale

    said, people, stale = run(go)
    assert said == texts.PLAN_SAVED_SLOW and people == (ME, FRIEND) and stale


# ── 일정 관리 ───────────────────────────────────────────────────────────────


def _said(server: Server) -> tuple[str, list[int]]:
    """마지막에 올린 글과 거기에서 울린 사람들."""
    sent = server.sent[-1]
    return sent["content"], sent["mentions"].get("users", [])


def test_moving_calls_the_others(run):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND, THIRD)
        seen = await world.press(ME, f"mm:plan:manage:{plan_id}", card=card)
        assert seen.items["move"].disabled and "3번 더" in seen.said
        seen = await world.press(ME, seen.items["mday"].custom_id, _tomorrow())
        seen = await world.press(ME, seen.items["mtime"].custom_id, "1290")
        seen = await world.press(ME, seen.items["move"].custom_id)
        start = (await service.load(world.sf, plan_id)).plan.start_at
        return seen.said, start, world.server, card

    said, start, server, card = run(go)
    at = f"<t:{int(start.timestamp())}:F>"
    assert said == texts.PLAN_MOVE_DONE and at in server.text(card)
    text, rang = _said(server)
    assert text == (
        f"<@{FRIEND}> <@{THIRD}> 하드 세렌 약속이 새 시각으로 바뀌었어요 · {at}"
    )
    assert rang == [FRIEND, THIRD]
    assert server.sent[-1]["mentions"] == {"parse": [], "users": [FRIEND, THIRD]}
    assert server.labels(server.sent[-1]["id"]) == ["일정 카드 보기", "일정 추가"]


def test_cancelling_asks_then_calls_the_others(run, user_db):
    async def go(world):
        race = What(title="길드 플래그 레이스")
        plan_id, card = await world.make(ME, FRIEND, what=race)
        seen = await world.press(ME, f"mm:plan:manage:{plan_id}", card=card)
        seen = await world.press(ME, seen.items["cancel"].custom_id)
        assert seen.said.startswith("길드 플래그 레이스를 취소할까요?")
        assert len(world.server.sent) == 1
        seen = await world.press(ME, seen.items["drop"].custom_id)
        again = await world.press(ME, f"mm:plan:drop:{plan_id}")
        return seen.said, again.said, world.server, card

    said, again, server, card = run(go)
    assert (said, again) == (texts.PLAN_CANCEL_DONE, texts.PLAN_GONE)
    assert server.text(card).startswith("**길드 플래그 레이스가 취소됐어요**")
    assert len(server.sent) == 2
    assert _said(server) == (f"<@{FRIEND}> 길드 플래그 레이스가 취소됐어요", [FRIEND])
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_cancelling_alone_calls_nobody(run):
    async def go(world):
        plan_id, _ = await world.make(ME)
        await world.press(ME, f"mm:plan:drop:{plan_id}")
        return len(world.server.sent)

    assert run(go) == 1


@pytest.mark.parametrize("step", ["manage", "cancel", "drop", "move", "mday", "mtime"])
def test_someone_else_cannot_change_it(run, user_db, step):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        value = f":{_tomorrow()}:1290" if step[0] == "m" and step != "manage" else ""
        seen = await world.press(FRIEND, f"mm:plan:{step}:{plan_id}{value}", "1200")
        assert seen.said == texts.PLAN_HOST_ONLY and set(seen.buttons) <= {"닫기"}
        manager = f"mm:plan:{step}:{plan_id}{value}"
        seen = await world.press(STRANGER, manager, "1200", manager=True)
        assert seen.said != texts.PLAN_HOST_ONLY
        return len(world.server.sent)

    assert run(go) == (2 if step in ("drop", "move") else 1)


def test_a_manager_from_outside_calls_everyone(run):
    async def go(world):
        plan_id, _ = await world.make(ME, FRIEND)
        await world.press(STRANGER, f"mm:plan:drop:{plan_id}", manager=True)
        return _said(world.server)[1]

    assert run(go) == [ME, FRIEND]


@pytest.mark.parametrize("value", ["", ":", ":20270105:1290", "1:20270105:9999"])
def test_a_forged_move_changes_nothing(run, value):
    async def go(world):
        await world.make(ME)
        return (await world.press(ME, f"mm:plan:move:{value}")).said

    assert run(go) == texts.PLAN_GONE


def test_a_started_plan_cannot_be_touched(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        async with world.sf() as session:
            await session.execute(
                sa.text("UPDATE plan SET start_at = now() - interval '1 minute'")
            )
            await session.commit()
        said = []
        for step in ("join", "leave"):
            seen = await world.press(THIRD, f"mm:plan:{step}:{plan_id}", card=card)
            said.append(seen.said)
        for step in ("manage", "drop"):
            said.append((await world.press(ME, f"mm:plan:{step}:{plan_id}")).said)
        return set(said), world.server.text(card)

    said, text = run(go)
    assert said == {texts.PLAN_ALREADY_STARTED}
    assert text.startswith("**하드 세렌 약속이 시작했어요**")  # 누른 김에 고친다


# ── 떠난 사람 ───────────────────────────────────────────────────────────────


def test_leaving_the_server_changes_the_cards(run, user_db):
    async def go(world):
        both, card = await world.make(ME, FRIEND)
        alone, other = await world.make(ME, days=3)
        del world.server.members[ME]
        gone = SimpleNamespace(guild_id=GUILD, user=SimpleNamespace(id=ME))
        await world.bot.on_raw_member_remove(gone)
        return world.server.text(card), world.server.text(other)

    changed, gone = run(go)
    assert f"별명{ME}" not in changed + gone
    assert (
        changed.startswith("**하드 세렌 약속 · 1/6명**") and f"별명{FRIEND}" in changed
    )
    assert gone.startswith("**하드 세렌 약속이 취소됐어요**")
    assert fetch(user_db, "SELECT creator_id FROM plan") == [(None,)]


def test_someone_who_left_while_the_bot_was_off(run, user_db):
    async def go(world):
        _, card = await world.make(ME, FRIEND)
        del world.server.members[FRIEND]
        await post.sync(world.bot)
        return world.server.text(card)

    assert "1/6명" in run(go)
    assert fetch(user_db, "SELECT discord_user_id FROM plan_member") == [(ME,)]


@pytest.mark.parametrize("answer", [refusal(503), refusal(404, 10004), refusal(403)])
def test_an_outage_removes_nobody(run, user_db, answer):
    async def go(world):
        await world.make(ME, FRIEND)
        del world.server.members[FRIEND]

        async def fetch_member(user):
            raise answer

        world.server.guild.fetch_member = fetch_member
        await post.sync(world.bot)

    run(go)
    assert fetch(user_db, "SELECT count(*) FROM plan_member") == [(2,)]
