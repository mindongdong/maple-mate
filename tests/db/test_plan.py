"""일정의 저장을 실제 Postgres 에서 — 만들기, 들어가기, 바꾸기, 지우기와 겹쳐 누르기 (#413)."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa

from maple_mate.guilds import service as guilds
from maple_mate.plan import rules, service
from maple_mate.plan.rules import BOSSES, What
from maple_mate.plan.service import State
from maple_mate.registration import service as registration

from .helpers import alembic, bot, fetch, insert, on_db
from .test_account_migration import ok
from .test_accounts import CIPHER, add_characters, add_profile, join
from .test_luck_switch import COLUMNS

pytestmark = pytest.mark.db

BEFORE, HERE = "e1c6a3f7b248", "a6f4d2c9e715"
GUILD, OTHER_GUILD, CHANNEL = 1, 2, 500
ME, FRIEND, THIRD = 101, 102, 103
NOW = datetime(2027, 1, 2, 6, 0, tzinfo=UTC)  # 토요일 오후 3시
START = NOW + timedelta(days=1)
SEREN, LIMBO = What(BOSSES["seren"], "hard"), What(BOSSES["limbo"], "hard")
GUILD_RACE = What(title="길드 플래그 레이스")


class World:
    def __init__(self, sf) -> None:
        self.sf = sf

    async def make(self, *people: int, what=SEREN, start=START, message=900, **where):
        """people 의 첫 사람이 만들고 나머지가 들어온 일정. message = 올린 글(None 이면 올리는 중)."""
        where = {"guild_id": GUILD, "channel_id": CHANNEL} | where
        made = await service.create(self.sf, what, start, people[0], NOW, **where)
        assert isinstance(made, service.Made) and made.new
        plan_id = made.saved.plan.id
        if message:
            assert await service.posted(self.sf, plan_id, message)
        for user in people[1:]:
            assert await self.join(plan_id, user) is State.DONE
        return plan_id

    async def join(self, plan_id, user, now=NOW, guild=GUILD, message=900):
        return await service.join(
            self.sf, plan_id, user, now, guild_id=guild, message_id=message
        )

    async def leave(self, plan_id, user, now=NOW, guild=GUILD, message=900):
        return await service.leave(
            self.sf, plan_id, user, now, guild_id=guild, message_id=message
        )

    async def move(self, plan_id, start, user=ME, now=NOW, manager=False, guild=GUILD):
        return await service.move(
            self.sf, plan_id, start, user, now, manager=manager, guild_id=guild
        )

    async def cancel(self, plan_id, user=ME, now=NOW, manager=False, guild=GUILD):
        return await service.cancel(
            self.sf, plan_id, user, now, manager=manager, guild_id=guild
        )

    async def people(self, plan_id) -> tuple[int, ...] | None:
        saved = await service.load(self.sf, plan_id)
        return saved and saved.people


@pytest.fixture
def run(user_db):
    def go[T](work: Callable[[World], Awaitable[T]]) -> T:
        return bot(user_db, lambda sf: work(World(sf)))

    return go


# ── 마이그레이션 ────────────────────────────────────────────────────────────


def test_the_revision_adds_two_tables_and_takes_only_them_back(user_db):
    def move(*args: str) -> None:
        ok(alembic(user_db, *args))

    def rest() -> tuple:
        tables = "news_member", "user_profile", "user_character", "share_link"
        return tuple(
            fetch(user_db, f"SELECT t::text FROM {t} t ORDER BY 1") for t in tables
        )

    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}")
    join(user_db, (GUILD, ME), (OTHER_GUILD, ME), (GUILD, FRIEND))
    insert(user_db, "share_link", [{"code": "c", "expires_at": NOW}])
    insert(
        user_db, "plan", [{"id": 1, "kind": "other", "title": "가", "start_at": NOW}]
    )
    insert(user_db, "plan_member", [{"plan_id": 1, "discord_user_id": ME}])
    move("downgrade", HERE)  # 그 뒤의 리비전은 보지 않는다
    after, kept = set(fetch(user_db, COLUMNS)), rest()
    move("downgrade", BEFORE)
    before = set(fetch(user_db, COLUMNS))
    assert {table for table, *_ in after - before} == {"plan", "plan_member"}
    assert before < after and rest() == kept
    move("upgrade", HERE)
    assert set(fetch(user_db, COLUMNS)) == after and rest() == kept
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]
    move("upgrade", "head")
    move("check")


# ── 만들기 ──────────────────────────────────────────────────────────────────


def test_the_maker_is_in_and_the_plan_reads_back(run, user_db):
    async def go(world):
        boss = await world.make(ME)
        other = await world.make(ME, what=GUILD_RACE)
        alone = await world.make(ME, guild_id=None, channel_id=None, message=None)
        return [await service.load(world.sf, i) for i in (boss, other, alone)]

    boss, other, alone = run(go)
    assert boss.what == SEREN and boss.plan.capacity == 6 and boss.people == (ME,)
    assert other.what == GUILD_RACE and other.plan.capacity is None
    assert alone.plan.guild_id is None and alone.people == (ME,)
    assert boss.plan.start_at == START and boss.plan.message_id == 900
    titles = "SELECT boss, difficulty, title FROM plan ORDER BY id LIMIT 2"
    assert fetch(user_db, titles) == [
        ("seren", "hard", None),
        (None, None, "길드 플래그 레이스"),
    ]


def test_pressing_twice_makes_one(run, user_db):
    async def go(world):
        where = {"guild_id": GUILD, "channel_id": CHANNEL}
        presses = [
            service.create(world.sf, SEREN, START, ME, NOW, **where) for _ in range(5)
        ]
        made = await asyncio.gather(*presses)
        alone = [
            await service.create(world.sf, SEREN, START, ME, NOW) for _ in range(2)
        ]
        return made, alone

    made, alone = run(go)
    assert sorted(m.new for m in made) == [False] * 4 + [True]
    assert len({m.saved.plan.id for m in made}) == 1
    assert [m.new for m in alone] == [True, False]
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(2,)]


@pytest.mark.parametrize(
    "other",
    [
        {"what": LIMBO},
        {"what": What(BOSSES["seren"], "normal")},
        {"what": GUILD_RACE},
        {"start": START + timedelta(minutes=30)},
        {"channel_id": 501},
        {"guild_id": OTHER_GUILD},
        {"user": FRIEND},
    ],
)
def test_a_different_plan_is_not_the_same_press(run, other):
    async def go(world):
        await world.make(ME)
        return await world.make(other.pop("user", ME), **other)

    assert run(go)


def _times(count: int, first: int = 0) -> list[datetime]:
    return [START + timedelta(minutes=30 * n) for n in range(first, first + count)]


def test_the_limits_count_only_what_is_ahead(run):
    async def go(world):
        said = []

        async def more(user, guild, start=START + timedelta(days=5), now=NOW):
            where = {"guild_id": guild, "channel_id": CHANNEL} if guild else {}
            made = await service.create(world.sf, SEREN, start, user, now, **where)
            said.append(made if isinstance(made, service.Refused) else "만듦")

        for start in _times(3):
            await world.make(ME, start=start)
        await more(ME, GUILD)  # 한 서버에 셋
        await more(ME, OTHER_GUILD)
        for start in _times(5, 10):
            await world.make(ME, start=start, guild_id=None, channel_id=None)
        await more(ME, None)
        await more(ME, None, START + timedelta(days=6))  # 모두 열
        for user in range(200, 207):
            await world.make(user)
        await more(FRIEND, GUILD)  # 이 서버에 열
        await more(FRIEND, OTHER_GUILD)
        later = START + timedelta(minutes=1)  # 여덟 개가 시작한 뒤
        await more(FRIEND, GUILD, now=later)
        return said

    assert run(go) == [
        *(service.Refused.MINE_HERE, "만듦", "만듦", service.Refused.MINE),
        *(service.Refused.GUILD, "만듦", "만듦"),
    ]


def test_two_people_at_the_last_slot_of_the_server(run, user_db):
    async def go(world):
        for user in range(200, 209):
            await world.make(user)
        where = {"guild_id": GUILD, "channel_id": CHANNEL}
        return await asyncio.gather(
            *(
                service.create(world.sf, SEREN, START, u, NOW, **where)
                for u in (ME, FRIEND)
            )
        )

    made = run(go)
    assert [m for m in made if isinstance(m, service.Refused)] == [
        service.Refused.GUILD
    ]
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(10,)]


def test_a_plan_made_just_before_does_not_call(run):
    """알림 때(시작 30분 전)에 만든 지 30분이 안 됐으면 부르지 않는다."""

    async def go(world):
        said = {}
        for minutes in (30, 59, 60, 90):
            plan_id = await world.make(
                ME + minutes, start=NOW + timedelta(minutes=minutes)
            )
            saved = await service.load(world.sf, plan_id)
            said[minutes] = saved.plan.reminded_at is None
        return said

    assert run(go) == {30: False, 59: False, 60: True, 90: True}


# ── 들어가고 나가기 ─────────────────────────────────────────────────────────


def test_joining_keeps_the_order_and_leaving_hands_over(run):
    async def go(world):
        plan_id = await world.make(ME, FRIEND, THIRD)
        said = [await world.join(plan_id, FRIEND)]
        said.append((await service.load(world.sf, plan_id)).host)
        state, left = await world.leave(plan_id, ME)
        said += [state, left.people, left.host]
        said.append((await world.leave(plan_id, ME))[0])
        said.append(await world.join(plan_id, ME))
        said.append(
            (await service.load(world.sf, plan_id)).host
        )  # 만든 사람이 돌아왔다
        said.append(await world.people(plan_id))
        return said

    assert run(go) == [
        *(State.SAME, ME, State.DONE, (FRIEND, THIRD), FRIEND),
        *(State.SAME, State.DONE, ME, (FRIEND, THIRD, ME)),
    ]


def test_the_last_one_out_takes_the_plan(run, user_db):
    async def go(world):
        plan_id = await world.make(ME)
        return await world.leave(plan_id, ME)

    state, gone = run(go)
    assert state is State.EMPTY and gone.what == SEREN and gone.plan.message_id == 900
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_the_seats_are_the_boss_or_twenty_five(run):
    async def go(world):
        limbo = await world.make(ME, FRIEND, THIRD, what=LIMBO)
        race = await world.make(*range(200, 200 + rules.MOST), what=GUILD_RACE)
        said = [await world.join(limbo, 104), await world.join(race, ME)]
        await world.leave(limbo, FRIEND)
        return [*said, await world.join(limbo, 104)]

    assert run(go) == [State.FULL, State.FULL, State.DONE]


def test_two_people_at_the_last_seat(run):
    async def go(world):
        plan_id = await world.make(ME, FRIEND, what=LIMBO)
        said = await asyncio.gather(*(world.join(plan_id, u) for u in range(200, 206)))
        return said, await world.people(plan_id)

    said, people = run(go)
    assert said.count(State.DONE) == 1 and said.count(State.FULL) == 5
    assert len(people) == 3


def test_a_card_that_is_not_ours_is_gone(run):
    """다른 서버, 다른 글, 없는 일정의 번호로는 아무것도 되지 않는다."""

    async def go(world):
        plan_id = await world.make(ME)
        alone = await world.make(ME, guild_id=None, channel_id=None, message=None)
        later = START + timedelta(hours=1)
        said = [
            await world.join(plan_id, FRIEND, guild=OTHER_GUILD),
            await world.join(plan_id, FRIEND, message=901),
            await world.join(alone, FRIEND),
            await world.join(10**15, FRIEND),
            (await world.leave(plan_id, ME, guild=OTHER_GUILD))[0],
            (await world.leave(plan_id, ME, message=901))[0],
            await world.join(plan_id, FRIEND, message=901, now=later),
            (await world.move(plan_id, later, guild=OTHER_GUILD, manager=True))[0],
            (await world.cancel(plan_id, guild=OTHER_GUILD, manager=True))[0],
            (await world.cancel(alone, manager=True))[0],
        ]
        return said, await world.people(plan_id), await world.people(alone)

    said, *people = run(go)
    assert set(said) == {State.GONE} and people == [(ME,), (ME,)]


def test_a_press_finds_the_card_that_was_being_posted(run):
    """올린 글의 번호를 적기 전에 누르거나, 적지 못하고 꺼졌어도 누른 글이 그 카드다."""

    async def go(world):
        plan_id = await world.make(ME, message=None)
        assert await world.join(plan_id, FRIEND, message=900) is State.DONE
        return (await service.load(world.sf, plan_id)).plan.message_id

    assert run(go) == 900


def test_a_forged_press_does_not_take_over_another_card(run):
    """올리는 중인 일정은 글의 번호를 아직 모른다. 그 번호를 지어내 남의 카드에서 눌러도 그 카드를 갖지 못한다."""

    async def go(world):
        await world.make(ME, message=900)
        posting = await world.make(FRIEND, message=None)
        said = [
            await world.join(posting, THIRD, message=900),
            (await world.leave(posting, FRIEND, message=900))[0],
        ]
        saved = await service.load(world.sf, posting)
        said += [saved.plan.message_id, saved.people]
        return [*said, await world.join(posting, THIRD, message=901)]

    gone = State.GONE
    assert run(go) == [gone, gone, None, (FRIEND,), State.DONE]


def test_nothing_changes_after_the_start(run):
    async def go(world):
        plan_id = await world.make(ME, FRIEND)
        late = START + timedelta(days=1)
        return [
            await world.join(plan_id, THIRD, now=START),
            (await world.leave(plan_id, ME, now=START))[0],
            (await world.move(plan_id, late, now=START))[0],
            (await world.cancel(plan_id, now=START))[0],
            await world.people(plan_id),
        ]

    assert run(go) == [State.STARTED] * 4 + [(ME, FRIEND)]


# ── 바꾸기와 취소 ───────────────────────────────────────────────────────────


def test_only_the_host_or_a_manager_changes_it(run):
    async def go(world):
        plan_id = await world.make(ME, FRIEND, THIRD)
        at = [START + timedelta(hours=n) for n in range(5)]
        said = [
            (await world.move(plan_id, at[1], user=FRIEND))[0],
            (await world.cancel(plan_id, user=FRIEND))[0],
            (await world.move(plan_id, at[1]))[0],
            (await world.move(plan_id, at[1]))[0],  # 같은 시각은 세지 않는다
            (await world.move(plan_id, at[2], user=999, manager=True))[0],
        ]
        await world.leave(plan_id, ME)
        said += [
            (await world.move(plan_id, at[3]))[0],
            (await world.move(plan_id, at[3], user=FRIEND))[0],
            (await world.move(plan_id, at[4], user=FRIEND))[0],  # 네 번째
            (await service.load(world.sf, plan_id)).plan.start_at == at[3],
            (await world.cancel(plan_id, user=FRIEND))[0],
            await world.people(plan_id),
        ]
        return said

    denied, done = State.DENIED, State.DONE
    assert run(go) == [
        *(denied, denied, done, State.SAME, done),
        *(denied, done, State.ENOUGH, True, done, None),
    ]


def test_a_new_time_calls_again_unless_it_is_close(run):
    async def go(world):
        plan_id = await world.make(ME, start=NOW + timedelta(minutes=40))
        said = []
        for minutes in (120, 50):
            _, saved = await world.move(plan_id, NOW + timedelta(minutes=minutes))
            said.append(saved.plan.reminded_at)
        return said

    assert run(go) == [None, NOW]


def test_cancelling_while_someone_comes_in(run, user_db):
    async def go(world):
        said = []
        for user in range(200, 208):
            plan_id = await world.make(user, what=GUILD_RACE)
            joined, (state, [gone]) = await asyncio.gather(
                world.join(plan_id, FRIEND), world.cancel(plan_id, user=user)
            )
            assert state is State.DONE
            said.append((joined, FRIEND in gone.people))
        return said

    for joined, called in run(go):
        # 들어온 사람은 취소를 듣고, 늦은 사람은 없어졌다는 답을 받는다
        assert (joined, called) in {(State.DONE, True), (State.GONE, False)}
    assert fetch(user_db, "SELECT count(*) FROM plan_member") == [(0,)]


# ── 잡이 읽는 것 ────────────────────────────────────────────────────────────


def test_one_call_half_an_hour_before(run):
    async def go(world):
        plan_id = await world.make(ME, FRIEND)
        await world.make(
            ME, guild_id=None, channel_id=None, message=None
        )  # 나만 보는 일정
        half = START - timedelta(minutes=30)
        said = [
            await service.to_remind(world.sf, half - timedelta(seconds=1)),
            await service.to_remind(world.sf, START),  # 지난 알림
            await service.claim(world.sf, plan_id, START),
            await service.to_remind(world.sf, half) == [(plan_id, GUILD)],
        ]
        claims = await asyncio.gather(
            *(service.claim(world.sf, plan_id, half) for _ in range(4))
        )
        said += [sorted(c.people if c else () for c in claims)]
        return [*said, await service.to_remind(world.sf, half)]

    assert run(go) == [[], [], None, True, [(), (), (), (ME, FRIEND)], []]


def test_calling_and_cancelling_at_once(run):
    """둘 중 하나가 먼저다. 취소된 일정은 부르지 않는다."""

    async def go(world):
        plan_id = await world.make(ME, FRIEND)
        await world.cancel(plan_id)
        return await service.claim(world.sf, plan_id, START - timedelta(minutes=5))

    assert run(go) is None


def test_moving_at_the_start(run):
    async def go(world):
        plan_id = await world.make(ME)
        begun = [await service.begun(world.sf, START - timedelta(seconds=1))]
        await world.move(plan_id, START + timedelta(hours=1))
        begun.append(await service.begun(world.sf, START))
        begun.append(await service.begun(world.sf, START + timedelta(hours=1)))
        return begun, plan_id

    (early, moved, started), plan_id = run(go)
    assert early == moved == [] and started == [(plan_id, GUILD)]


def test_a_day_after_the_start_it_is_deleted(run, user_db):
    async def go(world):
        await world.make(ME, FRIEND)
        await world.make(ME, guild_id=None, channel_id=None, message=None)
        kept = await world.make(ME, start=START + timedelta(hours=1))
        day = timedelta(hours=24)
        first = await service.sweep(world.sf, START + day - timedelta(seconds=1))
        return first, await service.sweep(world.sf, START + day), kept

    first, second, kept = run(go)
    assert (first, second) == (0, 2)
    assert fetch(user_db, "SELECT id FROM plan") == [(kept,)]
    assert fetch(user_db, "SELECT plan_id, discord_user_id FROM plan_member") == [
        (kept, ME)
    ]


def test_a_card_that_never_went_up_is_deleted(run, user_db):
    """올리다 꺼진 일정. 나만 보는 일정은 올린 글이 없는 것이 맞다."""

    async def go(world):
        now = datetime.now(UTC)
        soon = now + timedelta(days=1)
        nowhere = {"guild_id": None, "channel_id": None, "message": None}
        await world.make(ME, start=soon, message=None)
        kept = await world.make(ME, start=soon, **nowhere)
        assert await service.sweep(world.sf, now) == 0
        assert await service.sweep(world.sf, now + service.UNPOSTED * 2) == 1
        return kept

    kept = run(go)
    assert fetch(user_db, "SELECT id FROM plan") == [(kept,)]


def test_what_is_coming_for_me(run):
    """어느 서버의 것이든, 나만 보는 것도. 남의 것과 지난 것은 아니다."""

    async def go(world):
        late = await world.make(FRIEND, ME, start=START + timedelta(hours=3))
        first = await world.make(ME, guild_id=None, channel_id=None, message=None)
        there = {"start": START + timedelta(hours=1), "guild_id": OTHER_GUILD}
        other = await world.make(ME, **there)
        await world.make(FRIEND)
        mine = await service.upcoming(world.sf, ME, NOW)
        after = await service.upcoming(world.sf, ME, START)
        return (
            [s.plan.id for s in mine],
            [s.plan.id for s in after],
            (first, late, other),
        )

    mine, after, (first, late, other) = run(go)
    assert mine == [first, other, late] and after == [other, late]


# ── 떠난 사람과 서버 ────────────────────────────────────────────────────────


def test_deleting_my_data_takes_me_out_everywhere(run, user_db):
    async def go(world):
        told = []
        service.on_touched = lambda touched: _tell(told, touched)
        mine = await world.make(ME, FRIEND)
        alone = await world.make(ME, start=START + timedelta(hours=1))
        private = await world.make(ME, guild_id=None, channel_id=None, message=None)
        theirs = await world.make(FRIEND, ME, start=START + timedelta(hours=2))
        left = await world.make(ME, FRIEND, start=START + timedelta(hours=3))
        await world.leave(left, ME)  # 만들고 빠졌다
        await registration.delete_user(world.sf, CIPHER, ME)
        await asyncio.sleep(0)
        return told, (mine, alone, private, theirs, left)

    try:
        told, (mine, alone, private, theirs, left) = run(go)
    finally:
        service.on_touched = None
    [touched] = told
    assert touched.changed == [mine, theirs, left]
    assert [gone.plan.id for gone in touched.gone] == [alone, private]
    rows = fetch(user_db, "SELECT id, creator_id FROM plan ORDER BY id")
    assert rows == [(mine, None), (theirs, FRIEND), (left, None)]
    assert {
        u for (u,) in fetch(user_db, "SELECT discord_user_id FROM plan_member")
    } == {FRIEND}


async def _tell(told: list, touched) -> None:
    told.append(touched)


def test_someone_without_a_key_has_something_to_delete(run):
    async def go(world):
        said = [await registration.has_saved_data(world.sf, u) for u in (ME, FRIEND)]
        plan_id = await world.make(ME, FRIEND)
        said += [await registration.has_saved_data(world.sf, u) for u in (ME, FRIEND)]
        await world.leave(plan_id, ME)  # 만든 사람으로는 남아 있다
        return [*said, await registration.has_saved_data(world.sf, ME)]

    assert run(go) == [False, False, True, True, True]


def test_leaving_the_server_takes_me_out_of_its_plans_only(run, user_db):
    async def go(world):
        here = await world.make(ME, FRIEND)
        alone = await world.make(ME, start=START + timedelta(hours=1))
        private = await world.make(ME, guild_id=None, channel_id=None, message=None)
        there = await world.make(ME, guild_id=OTHER_GUILD)
        nothing = await service.leave_guild(world.sf, GUILD, THIRD)
        touched = await service.leave_guild(world.sf, GUILD, ME)
        return touched, nothing, (here, alone, private, there)

    touched, nothing, (here, alone, private, there) = run(go)
    assert not nothing and touched
    assert touched.changed == [here]
    assert [gone.plan.id for gone in touched.gone] == [alone]
    rows = fetch(user_db, "SELECT id, creator_id FROM plan ORDER BY id")
    assert rows == [(here, None), (private, ME), (there, ME)]


def test_the_server_leaving_takes_its_plans(run, user_db):
    async def go(world):
        await world.make(ME, FRIEND)
        kept = await world.make(ME, guild_id=OTHER_GUILD)
        await guilds.forget(world.sf, 1, GUILD, signalled=True, still_gone=lambda: True)
        return kept

    kept = run(go)
    assert fetch(user_db, "SELECT id FROM plan") == [(kept,)]
    assert fetch(user_db, "SELECT plan_id FROM plan_member") == [(kept,)]


def test_a_title_does_not_reach_the_error_text(run, user_db):
    """저장하다 난 오류는 로그에 그대로 찍힌다."""
    on_db(user_db, lambda c: c.execute(sa.text("ALTER TABLE plan DROP COLUMN title")))

    async def go(world):
        with pytest.raises(Exception) as caught:
            await world.make(ME, what=What(title="비밀 제목"))
        return repr(caught.value) + str(caught.value) + str(caught.value.__cause__)

    assert "비밀" not in run(go)
