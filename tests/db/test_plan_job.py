"""일정의 1분 잡 — 30분 전 알림, 시작 처리, 지우기를 실제 Postgres 에서. 디스코드는 가짜다 (#413)."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

import maple_mate
from maple_mate.plan import broadcast, post, service

from ..guild_helpers import refusal
from ..plan_helpers import NO_ACCESS
from .helpers import bot as with_db
from .helpers import fetch
from .test_plan_press import FRIEND, ME, THIRD, World, _tomorrow, forget_presses

pytestmark = pytest.mark.db


class Clock(World):
    """일정의 시각을 옮겨 시간이 지난 것처럼 한다."""

    async def starts_in(self, plan_id: int, **after) -> None:
        start = datetime.now(UTC) + timedelta(**after)
        async with self.sf() as session:
            await session.execute(
                sa.text("UPDATE plan SET start_at = :at WHERE id = :id"),
                {"at": start, "id": plan_id},
            )
            await session.commit()

    async def tick(self, times: int = 1) -> None:
        for _ in range(times):
            await broadcast.run_plan_job(self.bot, self.bot.deps)

    def restart(self) -> None:
        broadcast._begun.clear()
        post.stale.clear()

    def calls(self) -> list[tuple[str, list[int]]]:
        """카드를 뺀, 부른 글과 울린 사람들."""
        return [
            (s["content"], s["mentions"]["users"])
            for s in self.server.sent
            if "users" in s["mentions"]
        ]


@pytest.fixture(autouse=True)
def fresh():
    broadcast._begun.clear()
    forget_presses()


@pytest.fixture
def run(user_db):
    def go[T](work: Callable[[Clock], Awaitable[T]]) -> T:
        return with_db(user_db, lambda sf: work(Clock(sf)))

    return go


# ── 30분 전 ─────────────────────────────────────────────────────────────────


def test_half_an_hour_before_it_calls_once(run):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        await world.starts_in(plan_id, minutes=31)
        await world.tick()
        assert world.calls() == []
        await world.starts_in(plan_id, minutes=29, seconds=59)
        await world.tick(2)
        world.restart()
        await world.tick(2)
        start = (await service.load(world.sf, plan_id)).plan.start_at
        return world, card, int(start.timestamp())

    world, card, at = run(go)
    text = f"<@{ME}> <@{FRIEND}> 하드 세렌 약속이 <t:{at}:R> 시작해요"
    assert world.calls() == [(text, [ME, FRIEND])]
    sent = world.server.sent[-1]
    assert sent["mentions"] == {"parse": [], "users": [ME, FRIEND]}
    assert world.server.labels(sent["id"]) == ["일정 카드 보기", "일정 추가"]
    assert "30분 전에" not in world.server.text(card)  # 불렀으니 약속을 지운다


def test_two_bots_during_a_deploy_call_once(run):
    async def go(world):
        plan_id, _ = await world.make(ME)
        await world.starts_in(plan_id, minutes=20)
        other = Clock(world.sf)
        other.server = world.server
        other.bot.get_partial_messageable = world.server.partial
        await asyncio.gather(world.tick(), other.tick())
        return len(world.calls())

    assert run(go) == 1


def test_a_bot_that_was_off(run):
    """시작 전이면 그때 부르고, 지났으면 부르지 않고 카드만 고친다."""

    async def go(world):
        soon, _ = await world.make(ME)
        late, card = await world.make(FRIEND, THIRD)
        await world.starts_in(soon, minutes=3)
        await world.starts_in(late, minutes=-3)
        await world.tick()
        return [rang for _, rang in world.calls()], world.server.text(card)

    calls, text = run(go)
    assert calls == [[ME]] and text.startswith("**하드 세렌 약속이 시작했어요**")


@pytest.mark.parametrize("step", ["drop", "move"])
def test_calling_while_the_host_presses(run, step):
    """알림을 맡은 뒤의 취소는 알림 뒤에 가고, 앞의 취소는 알림을 없앤다."""

    async def go(world):
        said = []
        for first in (True, False):
            plan_id, _ = await world.make(ME, FRIEND, days=3 if first else 4)
            await world.starts_in(plan_id, minutes=10)
            world.server.sent.clear()
            value = f":{_tomorrow()}:1290" if step == "move" else ""
            press = world.press(ME, f"mm:plan:{step}:{plan_id}{value}")
            jobs = [world.tick(), press] if first else [press, world.tick()]
            await asyncio.gather(*jobs)
            said.append([text for text, _ in world.calls()])
        return said

    word = "취소됐어요" if step == "drop" else "새 시각으로"
    for texts in run(go):
        assert word in texts[-1]  # 마지막에 듣는 말이 맞는 말이다
        assert len(texts) <= 2 and sum("시작해요" in text for text in texts) <= 1


def test_moved_away_it_calls_again_later(run):
    async def go(world):
        plan_id, _ = await world.make(ME)
        await world.starts_in(plan_id, minutes=10)
        await world.tick()
        await world.press(ME, f"mm:plan:move:{plan_id}:{_tomorrow()}:1290")
        await world.starts_in(plan_id, minutes=10)
        await world.tick()
        return len(world.calls())

    assert run(go) == 2


def test_nobody_is_called_when_the_card_is_gone(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME)
        await world.starts_in(plan_id, minutes=10)
        del world.server.cards[card]
        await world.tick()
        return world.calls()

    assert run(go) == []
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_a_channel_it_cannot_write_to_is_passed_over(run, user_db):
    async def go(world):
        plan_id, _ = await world.make(ME)
        other, _ = await world.make(FRIEND)
        for one in (plan_id, other):
            await world.starts_in(one, minutes=10)
        world.server.fails |= {"send": NO_ACCESS, "edit": NO_ACCESS}
        await world.tick()
        world.server.fails.clear()
        await world.tick()
        return world.calls(), world.server.edits

    calls, edits = run(go)
    assert (
        calls == [] and edits == 0
    )  # 늦은 알림은 보내지 않고, 매분 다시 두드리지도 않는다
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(2,)]


def test_while_discord_is_away_it_waits(run):
    async def go(world):
        plan_id, _ = await world.make(ME)
        await world.starts_in(plan_id, minutes=10)
        world.bot.is_ready = lambda: False
        await world.tick()
        world.bot.is_ready = lambda: True
        world.server.guild.unavailable = True
        await world.tick()
        assert world.calls() == []
        world.server.guild.unavailable = False
        await world.tick()
        return len(world.calls())

    assert run(go) == 1


# ── 시작과 지우기 ───────────────────────────────────────────────────────────


def test_at_the_start_the_card_changes_once(run):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        await world.starts_in(plan_id, seconds=-1)
        before = world.server.edits
        await world.tick(3)
        return world, card, world.server.edits - before

    world, card, edits = run(go)
    assert edits == 1 and world.calls() == []
    assert world.server.text(card).startswith("**하드 세렌 약속이 시작했어요**")
    assert world.server.labels(card) == ["일정 추가"]


def test_a_start_that_failed_is_done_the_next_minute(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        await world.starts_in(plan_id, seconds=-1)
        world.server.fails["edit"] = refusal(503)
        await world.tick()
        world.server.fails.clear()
        await world.tick()
        return world.server.text(card)

    assert "시작했어요" in run(go)


def test_starting_while_the_host_moves_it(run):
    """옮긴 것이 먼저면 시작하지 않고, 시작이 먼저면 옮기지 못한다."""

    async def go(world):
        for first in (True, False):
            plan_id, card = await world.make(ME, days=3 if first else 4)
            await world.starts_in(plan_id, seconds=0.05)
            move = world.press(ME, f"mm:plan:move:{plan_id}:{_tomorrow()}:1290")
            jobs = [world.tick(), move] if first else [move, world.tick()]
            await asyncio.gather(*jobs)
            await asyncio.sleep(0.06)
            await world.tick()
            saved = await service.load(world.sf, plan_id)
            started = saved.plan.start_at <= datetime.now(UTC)
            assert ("시작했어요" in world.server.text(card)) is started

    run(go)


def test_a_day_later_the_record_goes_and_the_card_stays(run, user_db):
    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        await world.starts_in(plan_id, hours=-24)
        await world.tick()
        return world.server.text(card)

    assert "시작했어요" in run(go)  # 하루 넘게 꺼져 있었어도 고치고 지운다
    assert fetch(user_db, "SELECT count(*) FROM plan_member") == [(0,)]


def test_paused_plans_are_still_deleted(run, user_db, turn_off):
    """운영자가 꺼 둔 동안에는 부르지도 카드를 고치지도 잇지도 않는다. 지난 것은 지운다(#156)."""

    async def go(world):
        soon, _ = await world.make(ME)
        weekly, _ = await world.make(FRIEND, days=3)
        over, _ = await world.make(THIRD, days=4)
        await world.starts_in(soon, minutes=10)
        await world.starts_in(weekly, hours=-25)
        await world.starts_in(over, hours=-25)
        async with world.sf() as session:
            sql = sa.text("UPDATE plan SET weekly = true WHERE id = :id")
            await session.execute(sql, {"id": weekly})
            await session.commit()
        turn_off("plan")
        before = world.server.edits
        await world.tick()
        assert (world.calls(), world.server.edits) == ([], before)
        kept = {id for id in (soon, weekly, over) if await service.load(world.sf, id)}
        assert kept == {soon, weekly}

        turn_off()
        await world.tick()
        return [rang for _, rang in world.calls()]

    assert run(go) == [[ME]]
    assert fetch(user_db, "SELECT count(*) FROM plan WHERE weekly") == [(1,)]


def test_a_card_left_behind_by_a_press_is_mended(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        world.server.fails["edit"] = refusal(503)
        await world.press(FRIEND, f"mm:plan:join:{plan_id}", card=card)
        world.server.fails.clear()
        await world.tick()
        return world.server.text(card)

    assert "2/6명" in run(go)


def test_one_broken_plan_does_not_stop_the_others(run, monkeypatch):
    async def go(world):
        ids = [(await world.make(user))[0] for user in (ME, FRIEND)]
        for plan_id in ids:
            await world.starts_in(plan_id, minutes=10)
        claim = service.claim

        async def broken(sf, plan_id, now):
            if plan_id == ids[0]:
                raise RuntimeError("boom")
            return await claim(sf, plan_id, now)

        monkeypatch.setattr(service, "claim", broken)
        await world.tick()
        return [rang for _, rang in world.calls()]

    assert run(go) == [[FRIEND]]


# ── 멘션 ────────────────────────────────────────────────────────────────────


def test_only_one_function_lets_a_mention_ring():
    """`AllowedMentions` 에 누군가를 넣는 곳은 `post.call` 하나다. 나머지는 모두 막는 것이다."""
    found = []
    for path in Path(maple_mate.__file__).parent.rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        found += [
            (path.name, given)
            for given in re.findall(r"AllowedMentions(\(|\.\w+)", source)
            if given != ".none"
        ]
    assert found == [("post.py", "(")]
