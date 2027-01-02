"""`매주 같은 때` — 시작할 때 다음 주의 일정을 같은 사람들로 한 번만 만든다 (#415). 실제 Postgres, 가짜 디스코드."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from maple_mate.bot import texts
from maple_mate.plan import post, rules, service
from maple_mate.plan.rules import BOSSES, Draft, What
from maple_mate.registration import service as registration

from ..guild_helpers import refusal
from ..plan_helpers import GUILD, NO_ACCESS, UNKNOWN_CHANNEL
from .helpers import bot as with_db
from .helpers import fetch
from .test_accounts import CIPHER
from .test_plan_job import Clock as _Clock
from .test_plan_job import fresh  # noqa: F401
from .test_plan_press import FRIEND, ME, STRANGER, THIRD, _start, no_picture

pytestmark = pytest.mark.db

SEREN, RACE = What(BOSSES["seren"], "hard"), What(title="길드 플래그 레이스")
WEEK = timedelta(days=7)


class Clock(_Clock):
    async def weekly(self, *people, what=SEREN, days=2) -> tuple[int, int]:
        """people 의 첫 사람이 올린 매주 일정의 (일정, 카드) 번호."""
        channel, start = self.server.channel, _start(days)
        made = await post.publish(
            self.bot, channel, what, start, people[0], weekly=True
        )
        plan = made.saved.plan
        for user in people[1:]:
            join = f"mm:plan:join:{plan.id}"
            await self.press(user, join, card=plan.message_id)
        return plan.id, plan.message_id

    async def keep(self, **after) -> int:
        """나만 보는 매주 일정."""
        made = await service.create(
            self.sf, RACE, _start(2), ME, datetime.now(UTC), weekly=True
        )
        await self.starts_in(made.saved.plan.id, **after)
        return made.saved.plan.id

    async def plans(self) -> list[service.Saved]:
        async with self.sf() as session:
            ids = await session.scalars(sa.text("SELECT id FROM plan ORDER BY id"))
        return [await service.load(self.sf, plan_id) for plan_id in ids.all()]

    async def older(self, **ago) -> None:
        """일정을 만든 지 ago 만큼 지난 것처럼."""
        async with self.sf() as session:
            await session.execute(
                sa.text(
                    "UPDATE plan SET created_at = created_at - CAST(:ago AS interval)"
                ),
                {"ago": timedelta(**ago)},
            )
            await session.commit()


@pytest.fixture(autouse=True)
def words_only(monkeypatch):
    monkeypatch.setattr(post.picture, "draw", no_picture)


@pytest.fixture
def run(user_db):
    return lambda work: with_db(user_db, lambda sf: work(Clock(sf)))


# ── 다음 주 ─────────────────────────────────────────────────────────────────


def test_the_next_week_is_made_at_the_start(run):
    async def go(world):
        plan_id, card = await world.weekly(ME, FRIEND, THIRD)
        await world.press(FRIEND, f"mm:plan:leave:{plan_id}", card=card)
        await world.starts_in(plan_id, minutes=1)
        await world.tick()
        assert len(world.server.cards) == 2  # 카드와 30분 전 알림
        await world.starts_in(plan_id, seconds=-1)
        await world.tick(2)
        world.restart()
        await world.tick(2)
        return world, card, await world.plans()

    world, card, (old, new) = run(go)
    assert new.plan.start_at - old.plan.start_at == WEEK
    assert new.people == (ME, THIRD)  # 빠진 사람은 넘어가지 않고 차례도 그대로다
    assert (old.plan.weekly, new.plan.weekly) == (False, True)
    assert (new.what, new.plan.capacity, new.plan.creator_id) == (SEREN, 6, ME)
    assert (new.plan.moves, new.plan.reminded_at) == (0, None)
    sent = world.server.sent[-1]
    assert sent["id"] == new.plan.message_id and len(world.server.sent) == 3
    assert sent["mentions"] == {"parse": []}  # 조용히 올린다
    day = "월화수목금토일"[rules.split(new.plan.start_at)[0].weekday()]
    assert f"· 매주 {day}요일 ·" in sent["content"]
    assert "시작했어요" in world.server.text(card)


def test_only_what_was_made_every_week_goes_on(run):
    async def go(world):
        plan_id, _ = await world.make(ME)
        await world.starts_in(plan_id, seconds=-1)
        await world.tick(2)
        return len(await world.plans())

    assert run(go) == 1


def test_only_for_me(run):
    """채널에는 아무것도 올라가지 않는다."""

    async def go(world):
        await world.keep(seconds=-1)
        await world.tick(2)
        return await world.plans(), world.server.sent

    (old, new), sent = run(go)
    assert sent == [] and new.alone and new.people == (ME,) and new.plan.weekly
    assert new.plan.start_at - old.plan.start_at == WEEK


def test_two_bots_and_a_restart_make_one(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND)
        await world.keep(seconds=-1)
        await world.starts_in(plan_id, seconds=-1)
        other = Clock(world.sf)
        other.server = world.server
        other.bot.get_partial_messageable = world.server.partial
        await asyncio.gather(world.tick(), other.tick())
        now = datetime.now(UTC)
        again = [service.renew(world.sf, plan_id, now) for _ in range(4)]
        assert await asyncio.gather(*again) == [None] * 4
        return len(await world.plans()), len(world.server.sent)

    assert run(go) == (4, 2)


def test_a_bot_that_was_off_for_weeks(run):
    """지난 주들은 만들지 않고 다가오는 것 하나만. 지운 것보다 먼저 만든다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME)
        await world.starts_in(plan_id, days=-16)
        await world.tick()
        return await world.plans()

    [new] = run(go)
    left = new.plan.start_at - datetime.now(UTC)
    assert timedelta(days=4) < left < timedelta(days=5) and new.plan.weekly


def test_moving_carries_over(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        day = f"{_start(3):%Y%m%d}"
        await world.press(ME, f"mm:plan:move:{plan_id}:{day}:1320")
        moved = (await service.load(world.sf, plan_id)).plan.start_at
        new = await service.renew(world.sf, plan_id, moved)
        return new.plan.start_at - moved, rules.split(new.plan.start_at)[1]

    assert run(go) == (WEEK, 1320)


# ── 멈추기 ──────────────────────────────────────────────────────────────────


def test_cancelling_stops_it(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND)
        await world.starts_in(plan_id, seconds=-1)
        await world.tick()
        _, new = await world.plans()
        await world.press(ME, f"mm:plan:drop:{new.plan.id}")
        await world.tick(2)
        return [saved.plan.id for saved in await world.plans()] == [plan_id]

    assert run(go)


def test_everyone_leaving_stops_it(run):
    async def go(world):
        plan_id, card = await world.weekly(ME)
        await world.press(ME, f"mm:plan:leave:{plan_id}", card=card)
        await world.tick()
        return await world.plans()

    assert run(go) == []


def test_a_deleted_card_stops_it(run):
    """카드를 지우는 것도 취소다."""

    async def go(world):
        plan_id, card = await world.weekly(ME)
        del world.server.cards[card]
        await world.starts_in(plan_id, seconds=-1)
        await world.tick(2)
        return await world.plans(), len(world.server.sent)

    assert run(go) == ([], 1)


@pytest.mark.parametrize("error", [NO_ACCESS, UNKNOWN_CHANNEL])
def test_a_channel_it_can_no_longer_write_to_stops_it(run, error):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        await world.starts_in(plan_id, seconds=-1)
        world.server.fails["send"] = error
        await world.tick()
        world.server.fails.clear()
        await world.older(minutes=5)
        await world.tick(2)
        return [s.plan.id for s in await world.plans()] == [plan_id], world.server

    stopped, server = run(go)
    assert stopped and len(server.sent) == 1


@pytest.mark.parametrize("first", ["취소", "잇기", "함께"])
def test_a_cancel_at_the_very_start_wins(run, first):
    """시작 직전에 누른 취소가 잇는 잡과 겹쳐도 다음 주의 일정이 남지 않는다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND)
        pressed = datetime.now(UTC)
        await world.starts_in(plan_id, milliseconds=1)
        await asyncio.sleep(0.01)
        cancel = world.press(ME, f"mm:plan:drop:{plan_id}", at=pressed)
        works = [cancel, world.tick()]
        if first == "함께":
            seen, _ = await asyncio.gather(*works)
        else:
            works = works if first == "취소" else works[::-1]
            seen = [await work for work in works][0 if first == "취소" else 1]
        await world.tick(2)
        cards = [
            shown["content"]
            for shown in world.server.cards.values()
            if shown["content"].startswith("**")
        ]
        return seen.said, await world.plans(), cards, world.calls()

    said, plans, cards, calls = run(go)
    assert said == texts.PLAN_CANCEL_DONE and plans == []
    assert all("취소됐어요" in text for text in cards)
    assert len(cards) == (2 if first == "잇기" else len(cards))
    assert [rang for _, rang in calls] == [[FRIEND]]  # 한 번만 부른다


def test_a_cancel_while_the_next_card_goes_up(run):
    """다음 주 카드를 올리는 사이에 취소했으면 올라간 카드도 취소로 바뀐다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME)
        pressed = datetime.now(UTC)
        await world.starts_in(plan_id, milliseconds=1)
        await asyncio.sleep(0.01)
        send = world.server.send

        async def slow(**message):
            await world.press(ME, f"mm:plan:drop:{plan_id}", at=pressed)
            return await send(**message)

        world.server.channel.send = world.server.send = slow
        await world.tick()
        return await world.plans(), world.server.text(world.server.sent[-1]["id"])

    plans, text = run(go)
    assert plans == [] and "취소됐어요" in text


def test_a_cancel_that_read_the_next_week_before_its_card_was_noted(run, monkeypatch):
    """취소가 다음 주 일정을 읽고 지우는 사이에 올린 글을 적으려 해도, 올라간 카드는 취소로 바뀐다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME)
        pressed = datetime.now(UTC)
        await world.starts_in(plan_id, milliseconds=1)
        await asyncio.sleep(0.01)
        send, people, read = world.server.send, service._people, asyncio.Event()
        cancels = []

        async def slow_people(session, which):
            found = await people(session, which)
            if which != plan_id and not read.is_set():
                read.set()
                await asyncio.sleep(0.5)
            return found

        async def slow_send(**message):
            monkeypatch.setattr(service, "_people", slow_people)
            press = world.press(ME, f"mm:plan:drop:{plan_id}", at=pressed)
            cancels.append(asyncio.create_task(press))
            await read.wait()
            return await send(**message)

        world.server.channel.send = world.server.send = slow_send
        await world.tick()
        await asyncio.gather(*cancels)
        return await world.plans(), world.server.text(world.server.sent[-1]["id"])

    plans, text = run(go)
    assert plans == [] and "취소됐어요" in text


def test_after_the_start_only_the_next_week_can_be_cancelled(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        await world.starts_in(plan_id, seconds=-1)
        await world.tick()
        seen = await world.press(ME, f"mm:plan:drop:{plan_id}")
        return seen.said, len(await world.plans())

    assert run(go) == (texts.PLAN_ALREADY_STARTED, 2)


def test_cancelling_one_leaves_another_like_it(run):
    """한 번뿐인 것을 시작 직전에 취소해도, 따로 만든 다음 주의 매주 일정은 그대로다."""

    async def go(world):
        other, _ = await world.weekly(ME, FRIEND, days=9)
        plan_id, _ = await world.make(ME, FRIEND)
        later, _ = await world.weekly(ME, FRIEND, what=RACE, days=9)
        pressed = datetime.now(UTC)
        await world.starts_in(plan_id, milliseconds=1)
        await asyncio.sleep(0.01)
        seen = await world.press(ME, f"mm:plan:drop:{plan_id}", at=pressed)
        left = [saved.plan.id for saved in await world.plans()]
        return seen.said, left == [other, later]

    assert run(go) == (texts.PLAN_CANCEL_DONE, True)


# ── 디스코드가 아플 때 ──────────────────────────────────────────────────────


def test_a_card_that_did_not_go_up_goes_up_later(run):
    """디스코드 장애로 못 올렸으면 매분 다시 해 본다. 10분이 지나도 지우지 않는다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND)
        await world.starts_in(plan_id, seconds=-1)
        world.server.fails["send"] = refusal(503)
        await world.tick()
        await world.older(minutes=30)
        await world.tick()
        assert len(await world.plans()) == 2
        world.server.fails.clear()
        await world.tick(2)
        return await world.plans(), world.server.sent

    (_, new), sent = run(go)
    assert len(sent) == 2 and sent[-1]["id"] == new.plan.message_id


def test_a_card_just_being_posted_is_left_alone(run):
    """사람이 지금 올리고 있는 매주 일정에 잡이 카드를 또 올리지 않는다."""

    async def go(world):
        where = {"guild_id": GUILD, "channel_id": world.server.channel.id}
        now = datetime.now(UTC)
        await service.create(world.sf, RACE, _start(2), ME, now, weekly=True, **where)
        await world.tick()
        return world.server.sent

    assert run(go) == []


def test_the_same_card_is_sent_with_the_same_mark(run):
    """답을 못 들은 사이에 올라갔으면 디스코드가 그 글을 돌려준다(`nonce`)."""

    async def go(world):
        plan_id, _ = await world.weekly(ME)
        await world.starts_in(plan_id, seconds=-1)
        await world.tick()
        return [s["nonce"] for s in world.server.sent], await world.plans()

    marks, plans = run(go)
    assert marks == [f"plan-{saved.plan.id}" for saved in plans]
    assert len(f"plan-{2**63 - 1}") <= 25


def test_while_the_server_is_away_it_waits(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        await world.starts_in(plan_id, seconds=-1)
        world.server.guild.unavailable = True
        await world.tick()
        assert len(await world.plans()) == 1
        world.server.guild.unavailable = False
        await world.tick()
        return len(await world.plans())

    assert run(go) == 2


def test_a_server_away_for_days_goes_on(run):
    """하루 넘게 서버가 안 보여도 매주 일정은 지우지 않고, 돌아오면 잇는다."""

    async def go(world):
        weekly, _ = await world.weekly(ME, FRIEND)
        once, _ = await world.make(ME)
        for plan_id in (weekly, once):
            await world.starts_in(plan_id, days=-6)
        world.server.guild.unavailable = True
        await world.tick(2)
        kept = [saved.plan.id for saved in await world.plans()]
        world.server.guild.unavailable = False
        await world.tick(2)
        return kept == [weekly], await world.plans()

    kept, [new] = run(go)
    assert kept and new.plan.weekly and new.people == (ME, FRIEND)
    assert new.plan.start_at > datetime.now(UTC)


def test_a_weekly_plan_does_not_stay_forever(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        world.server.guild.unavailable = True
        left = []
        for ago in (service.KEEP_WEEKLY - timedelta(minutes=1), service.KEEP_WEEKLY):
            await world.starts_in(plan_id, seconds=-ago.total_seconds())
            await world.tick()
            left.append(len(await world.plans()))
        return left

    assert run(go) == [1, 0]


# ── 상한과 사람 ─────────────────────────────────────────────────────────────


def test_its_place_is_kept_for_the_next_week(run):
    """시작하고 다음 주 것을 만들기 전에 남이 자리를 가져가지 못한다. 그래서 만들 때 상한에 걸리지 않는다."""

    async def go(world):
        where = {"guild_id": GUILD, "channel_id": world.server.channel.id}
        now = datetime.now(UTC)
        ids = [(await world.weekly(ME, days=n))[0] for n in range(1, 4)]
        for user in range(200, 207):
            made = await service.create(world.sf, RACE, _start(2), user, now, **where)
            await service.posted(world.sf, made.saved.plan.id, 10_000 + user)
        await world.starts_in(ids[0], seconds=-1)
        now = datetime.now(UTC)

        async def try_it(user):
            return await service.create(world.sf, SEREN, _start(5), user, now, **where)

        said = [await try_it(FRIEND), await try_it(ME)]
        await world.tick()
        return [*said, await try_it(FRIEND), len(await world.plans())]

    full, mine = service.Refused.GUILD, service.Refused.MINE_HERE
    assert run(go) == [full, mine, full, 11]


def test_someone_who_deletes_their_data_is_not_carried_over(run, user_db):
    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND)
        await world.starts_in(plan_id, seconds=-1)
        now = datetime.now(UTC)
        await asyncio.gather(
            registration.delete_user(world.sf, CIPHER, ME),
            service.renew(world.sf, plan_id, now),
        )
        return await world.plans()

    for saved in run(go):
        assert saved.people == (FRIEND,) and saved.plan.creator_id is None
    assert (ME,) not in fetch(user_db, "SELECT discord_user_id FROM plan_member")


def test_someone_who_left_while_the_bot_was_off(run):
    """시작이 지난 매주 일정에서도 뺀다. 나간 사람이 다음 주로 넘어가지 않는다."""

    async def go(world):
        plan_id, _ = await world.weekly(ME, FRIEND, STRANGER)
        await world.starts_in(plan_id, hours=-2)
        del world.server.members[FRIEND]
        await post.sync(world.bot)
        await world.tick()
        return (await world.plans())[-1].people

    assert run(go) == (ME, STRANGER)


# ── 만드는 버튼 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("name", ["day", "time"])
def test_the_switch_stays_while_i_pick(run, name):
    async def go(world):
        code = Draft(SEREN, _start(1).date(), 1290).code
        seen = await world.press(ME, f"mm:plan:weekly:{code}")
        assert seen.buttons[0] == "매주 같은 때 켜짐" and world.server.sent == []
        value = {"day": f"{_start(2):%Y%m%d}", "time": "1320"}[name]
        seen = await world.press(ME, seen.items[name].custom_id, value)
        assert seen.buttons[0] == "매주 같은 때 켜짐"
        await world.press(ME, seen.items["make"].custom_id)
        [made] = await world.plans()
        off = await world.press(ME, seen.items["weekly"].custom_id)
        return made.plan.weekly, off.buttons[0]

    assert run(go) == (True, "매주 같은 때")


def test_a_monthly_boss_made_by_a_forged_button(run):
    async def go(world):
        what = What(BOSSES["black-mage"], "hard")
        code = Draft(what, _start(1).date(), 1290, weekly=True).code
        seen = await world.press(ME, f"mm:plan:weekly:{code}")
        assert "weekly" not in seen.items
        await world.press(ME, f"mm:plan:make:{code}")
        return [saved.plan.weekly for saved in await world.plans()]

    assert run(go) == [False]


def test_every_week_and_once_are_two_plans(run):
    """한 번뿐인 것을 올린 뒤 매주로 또 만들면 앞의 것을 주지 않는다."""

    async def go(world):
        draft = Draft(SEREN, _start(1).date(), 1290)
        said = []
        for weekly in (False, True, True):
            code = Draft(SEREN, draft.day, draft.minute, weekly=weekly).code
            said.append((await world.press(ME, f"mm:plan:make:{code}")).said)
        return said, [saved.plan.weekly for saved in await world.plans()]

    said, weekly = run(go)
    assert weekly == [False, True] and len(set(said)) == 1


def test_cancelling_says_that_it_stops(run):
    async def go(world):
        plan_id, _ = await world.weekly(ME)
        return (await world.press(ME, f"mm:plan:cancel:{plan_id}")).said

    assert texts.PLAN_WEEKLY_STOPS in run(go)
