"""일정의 저장 (#413). 디스코드를 모른다. 시각은 부르는 쪽이 넘긴다(now).

버튼의 값은 믿지 않는다. 서버에 올린 일정은 `_held` 가 그 서버의 것인지 먼저 보고, 행을 잠근 채로 자리와 시각을 확인한다.
제목은 로그에 남기지 않는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import Enum, auto

from sqlalchemy import (
    BigInteger,
    ColumnElement,
    and_,
    delete,
    func,
    literal,
    or_,
    select,
)
from sqlalchemy import update as sql_update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from .models import Plan, PlanMember
from .rules import BOSSES, MOST, What

SessionFactory = async_sessionmaker[AsyncSession]

AHEAD = timedelta(minutes=30)  # 시작 얼마 전에 부르는지
KEEP = timedelta(hours=24)  # 시작하고 얼마 뒤에 지우는지
WEEK = timedelta(days=7)
KEEP_WEEKLY = WEEK * 4  # 서버가 안 보여 잇지 못한 매주 일정을 남겨 두는 동안. 임시값
AGAIN = timedelta(minutes=1)  # 매주 일정의 카드를 못 올렸으면 얼마 뒤에 다시 올리는지
UNPOSTED = timedelta(
    minutes=10
)  # 이만큼 지나도 올린 글이 없으면 올리다 그만둔 일정이다
# 모두 `_counted` 만 센다. 임시값
PER_GUILD, PER_MAKER, PER_MAKER_HERE = 10, 10, 3
MOVES = 3


class State(Enum):
    """누른 결과."""

    DONE = auto()
    SAME = auto()  # 이미 그렇다. 바뀐 것이 없다
    FULL = auto()
    STARTED = auto()
    GONE = auto()  # 취소됐거나 이 서버, 이 글의 일정이 아니다
    EMPTY = auto()  # 마지막 사람이 빠져 지웠다
    DENIED = auto()
    ENOUGH = auto()  # 시각을 더 바꿀 수 없다


class Refused(Enum):
    """만들지 않은 까닭."""

    GUILD = auto()
    MINE = auto()
    MINE_HERE = auto()


@dataclass(frozen=True)
class Saved:
    """저장된 일정과 들어온 사람(들어온 순서). 지운 일정이면 지우기 직전의 것이다."""

    plan: Plan = field(repr=False)  # 제목이 로그에 나가지 않게
    people: tuple[int, ...]

    @property
    def what(self) -> What:
        if self.plan.kind == "boss":
            return What(BOSSES[self.plan.boss], self.plan.difficulty)
        return What(title=self.plan.title)

    @property
    def host(self) -> int | None:
        """바꾸고 취소할 수 있는 사람. 만든 사람이 빠졌으면 가장 먼저 들어온 사람이다."""
        creator = self.plan.creator_id
        return creator if creator in self.people else next(iter(self.people), None)

    @property
    def alone(self) -> bool:
        """채널에 올리지 않고 나만 보는 일정인지(#414)."""
        return self.plan.guild_id is None

    @property
    def moves_left(self) -> int | None:
        """시각을 더 바꿀 수 있는 수. 나만 보는 일정은 부를 사람이 없어 세지 않는다(None)."""
        return None if self.alone else max(MOVES - self.plan.moves, 0)


@dataclass(frozen=True)
class Made:
    saved: Saved
    new: bool  # 거짓이면 같은 것을 이미 만들었다. 두 번 눌렀다


@dataclass(frozen=True)
class Touched:
    """사람이 떠나 달라진 일정. 채널의 카드를 고쳐야 한다."""

    changed: list[int]
    gone: list[Saved]  # 아무도 남지 않아 지웠다

    def __bool__(self) -> bool:
        return bool(self.changed or self.gone)


# 떠난 사람이 있을 때 카드를 고치는 일. 봇이 켜질 때 `post.touched` 를 넣는다
on_touched: Callable[[Touched], Awaitable[None]] | None = None
_telling: set[asyncio.Task[None]] = set()


# ── 읽기 ────────────────────────────────────────────────────────────────────


async def _people(session: AsyncSession, plan_id: int) -> tuple[int, ...]:
    rows = await session.scalars(
        select(PlanMember.discord_user_id)
        .where(PlanMember.plan_id == plan_id)
        .order_by(PlanMember.joined_at, PlanMember.discord_user_id)
    )
    return tuple(rows)


async def load(sf: SessionFactory, plan_id: int) -> Saved | None:
    async with sf() as session:
        plan = await session.get(Plan, plan_id)
        return plan and Saved(plan, await _people(session, plan_id))


async def upcoming(
    sf: SessionFactory, user_id: int, now: datetime, limit: int | None = None
) -> list[Saved]:
    """이 사람이 들어간 아직 시작하지 않은 일정. 가까운 것부터, 어느 서버의 것이든, 나만 보는 것도."""
    async with sf() as session:
        plans = await session.scalars(
            select(Plan)
            .join(PlanMember, PlanMember.plan_id == Plan.id)
            .where(PlanMember.discord_user_id == user_id, Plan.start_at > now)
            .order_by(Plan.start_at, Plan.id)
            .limit(limit)
        )
        return [Saved(plan, await _people(session, plan.id)) for plan in plans.all()]


async def recent_places(
    sf: SessionFactory, guild_ids: Sequence[int]
) -> list[tuple[int, int, int | None]]:
    """이 서버들에 올라간 일정의 (서버, 채널, 만든 사람). 최근 것부터이고, 지운 일정의 것은 모른다."""
    async with sf() as session:
        rows = await session.execute(
            select(Plan.guild_id, Plan.channel_id, Plan.creator_id)
            .where(Plan.guild_id.in_(guild_ids), Plan.message_id.is_not(None))
            .order_by(Plan.created_at.desc(), Plan.id.desc())
        )
        return [tuple(row) for row in rows]


async def made_alone(sf: SessionFactory, user_id: int) -> bool:
    """이 사람이 마지막으로 만든 일정이 나만 보는 것인지.

    매주 일정은 봇이 다음 주의 것을 만들어도 들어온 때가 그대로라, 그때를 만든 때로 본다.
    """
    made = func.least(Plan.created_at, PlanMember.joined_at)
    async with sf() as session:
        places = await session.scalars(
            select(Plan.guild_id)
            .join(PlanMember, PlanMember.plan_id == Plan.id)
            .where(Plan.creator_id == user_id, PlanMember.discord_user_id == user_id)
            .order_by(made.desc(), Plan.id.desc())
            .limit(1)
        )
        return places.all() == [None]


# ── 만들기 ──────────────────────────────────────────────────────────────────


async def _alone(session: AsyncSession, *ids: int | None) -> None:
    """같은 서버나 사람의 일을 하나씩 한다. 서버, 사람의 차례로 부른다. 사람의 잠금은 키 삭제도 잡는다."""
    for one in ids:
        if one is not None:
            lock = func.pg_advisory_xact_lock(literal(one, BigInteger))
            await session.execute(select(lock))


def _counted(now: datetime) -> ColumnElement[bool]:
    """상한에 드는 일정. 시작한 매주 일정은 다음 주 것을 만들 때까지 자리를 맡아 둔다."""
    return or_(Plan.start_at > now, Plan.weekly)


def _called(start: datetime, now: datetime) -> datetime | None:
    """새로 잡은 시각의 `reminded_at`. 알림 때까지 30분이 안 남았으면 이미 부른 것으로 친다."""
    return now if start - now < AHEAD * 2 else None


async def create(
    sf: SessionFactory,
    what: What,
    start: datetime,
    user_id: int,
    now: datetime,
    *,
    guild_id: int | None = None,
    channel_id: int | None = None,
    weekly: bool = False,
) -> Made | Refused:
    """일정을 적고 만든 사람을 넣는다. guild_id 가 없으면 나만 보는 일정이다.

    같은 사람이 같은 곳에 같은 일정을 또 만들면 있던 것을 준다. 서버에 올리는 일정은 글을 올린 뒤 `posted` 를,
    올리지 못하면 `drop` 을 부른다.
    """
    new = Plan(
        kind="boss" if what.boss else "other",
        boss=what.boss and what.boss.key,
        difficulty=what.level,
        title=what.title,
        start_at=start,
        guild_id=guild_id,
        channel_id=channel_id,
        creator_id=user_id,
        capacity=what.capacity,
        weekly=weekly,
        reminded_at=_called(start, now),
    )
    same = ("boss", "difficulty", "title", "start_at", "guild_id", "channel_id")
    same += ("weekly",)
    async with sf() as session:
        await _alone(session, guild_id, user_id)
        mine = (
            await session.scalars(
                select(Plan).where(Plan.creator_id == user_id, _counted(now))
            )
        ).all()
        for plan in mine:
            if all(getattr(plan, name) == getattr(new, name) for name in same):
                return Made(Saved(plan, await _people(session, plan.id)), False)
        if len(mine) >= PER_MAKER:
            return Refused.MINE
        if guild_id is not None:
            if sum(plan.guild_id == guild_id for plan in mine) >= PER_MAKER_HERE:
                return Refused.MINE_HERE
            here = Plan.guild_id == guild_id, _counted(now)
            count = select(func.count()).select_from(Plan).where(*here)
            if await session.scalar(count) >= PER_GUILD:
                return Refused.GUILD
        session.add(new)
        await session.flush()
        session.add(PlanMember(plan_id=new.id, discord_user_id=user_id))
        await session.commit()
        return Made(Saved(new, (user_id,)), True)


async def posted(sf: SessionFactory, plan_id: int, message_id: int) -> bool:
    """올린 글을 적는다. 올리는 사이에 일정이 없어졌으면 False."""
    async with sf() as session:
        result = await session.execute(
            sql_update(Plan).where(Plan.id == plan_id).values(message_id=message_id)
        )
        await session.commit()
        return bool(result.rowcount)


async def drop(sf: SessionFactory, plan_id: int) -> None:
    """알리지 않고 지운다 — 올리지 못했거나, 채널의 카드를 누가 지웠다."""
    async with sf() as session:
        await session.execute(delete(Plan).where(Plan.id == plan_id))
        await session.commit()


# ── 버튼 ────────────────────────────────────────────────────────────────────


async def _held(
    session: AsyncSession,
    plan_id: int,
    guild_id: int | None,
    now: datetime,
    message_id: int | None = None,
) -> tuple[State, Plan | None]:
    """행을 잠그고 읽는다. 바꿀 수 있으면 (DONE, 일정), 아니면 (까닭, None).

    message_id = 누른 글. 주면 그 일정의 카드여야 한다 — 아니면 남의 카드를 다른 일정으로 덮는다.
    올린 글을 아직 적지 못했으면 다른 일정의 카드만 아니면 된다.
    """
    plan = await session.get(Plan, plan_id, with_for_update=True)
    if plan is None or plan.guild_id != guild_id:
        return State.GONE, None
    if message_id and plan.message_id != message_id:
        taken = select(Plan.id).where(Plan.message_id == message_id)
        if plan.message_id is not None or await session.scalar(taken.limit(1)):
            return State.GONE, None
    return (State.STARTED, None) if plan.start_at <= now else (State.DONE, plan)


async def join(
    sf: SessionFactory,
    plan_id: int,
    user_id: int,
    now: datetime,
    *,
    guild_id: int,
    message_id: int,
) -> State:
    async with sf() as session:
        await _alone(session, user_id)
        state, plan = await _held(session, plan_id, guild_id, now, message_id)
        if plan is None:
            return state
        plan.message_id = message_id  # 올린 글을 아직 적지 못했을 수 있다
        people = await _people(session, plan_id)
        if user_id in people:
            state = State.SAME
        elif len(people) >= (plan.capacity or MOST):
            state = State.FULL
        else:
            session.add(PlanMember(plan_id=plan_id, discord_user_id=user_id))
        await session.commit()
        return state


async def leave(
    sf: SessionFactory,
    plan_id: int,
    user_id: int,
    now: datetime,
    *,
    guild_id: int,
    message_id: int,
) -> tuple[State, Saved | None]:
    """마지막 사람이었으면 일정도 지운다(EMPTY)."""
    async with sf() as session:
        state, plan = await _held(session, plan_id, guild_id, now, message_id)
        if plan is None:
            return state, None
        people = await _people(session, plan_id)
        if user_id not in people:
            return State.SAME, Saved(plan, people)
        left = tuple(user for user in people if user != user_id)
        if left:
            await session.execute(
                delete(PlanMember).where(
                    PlanMember.plan_id == plan_id,
                    PlanMember.discord_user_id == user_id,
                )
            )
        else:
            state = State.EMPTY
            await session.execute(delete(Plan).where(Plan.id == plan_id))
        await session.commit()
        return state, Saved(plan, left)


async def move(
    sf: SessionFactory,
    plan_id: int,
    start: datetime,
    user_id: int,
    now: datetime,
    *,
    guild_id: int | None,
    manager: bool,
) -> tuple[State, Saved | None]:
    """시각을 바꾼다. manager = 누른 사람이 서버 관리 권한자인지."""
    async with sf() as session:
        state, plan = await _held(session, plan_id, guild_id, now)
        if plan is None:
            return state, None
        saved = Saved(plan, await _people(session, plan_id))
        if not (manager or saved.host == user_id):
            return State.DENIED, None
        if plan.start_at == start:
            return State.SAME, saved
        if saved.moves_left == 0:
            return State.ENOUGH, saved
        plan.start_at, plan.moves = start, plan.moves + 1
        plan.reminded_at = _called(start, now)
        await session.commit()
        return State.DONE, saved


async def cancel(
    sf: SessionFactory,
    plan_id: int,
    user_id: int,
    now: datetime,
    *,
    guild_id: int | None,
    manager: bool,
) -> tuple[State, list[Saved]]:
    """지운다. now = 누른 때. 돌려주는 것은 지운 일정과, 시작이 겹쳐 봇이 그사이 만든 다음 주의 일정이다."""
    async with sf() as session:
        state, plan = await _held(session, plan_id, guild_id, now)
        if plan is None:
            return state, []
        saved = Saved(plan, await _people(session, plan_id))
        if not (manager or saved.host == user_id):
            return State.DENIED, []
        gone = [saved]
        if following := await _next(session, plan):
            gone.append(Saved(following, await _people(session, following.id)))
        ids = [one.plan.id for one in gone]
        await session.execute(delete(Plan).where(Plan.id.in_(ids)))
        await session.commit()
        return State.DONE, gone


async def _next(session: AsyncSession, plan: Plan) -> Plan | None:
    """`renew` 가 이 일정에서 만든 다음 주의 것. 사람마다 들어온 때를 그대로 옮겨 적어 그것으로 안다.

    잠그고 읽는다. 지우기 전에 올린 글이 적히면(`posted`) 그 카드를 취소로 고칠 사람이 없다.
    """
    old, new = aliased(PlanMember), aliased(PlanMember)
    same = old.discord_user_id == new.discord_user_id, old.joined_at == new.joined_at
    made = select(new.plan_id).join(old, and_(*same)).where(old.plan_id == plan.id)
    return await session.scalar(
        select(Plan)
        .where(Plan.id > plan.id, Plan.id.in_(made))
        .limit(1)
        .with_for_update()
    )


# ── 잡 (`broadcast.py`) ─────────────────────────────────────────────────────

_ON_CARD = Plan.guild_id.is_not(None), Plan.message_id.is_not(None)


def _due(now: datetime) -> tuple[ColumnElement[bool], ...]:
    """지금 불러야 하는 일정. 시작이 지난 것은 부르지 않는다."""
    soon = Plan.start_at > now, Plan.start_at <= now + AHEAD
    return *_ON_CARD, *soon, Plan.reminded_at.is_(None)


async def _ids(
    sf: SessionFactory, *which: ColumnElement[bool]
) -> list[tuple[int, int | None]]:
    async with sf() as session:
        rows = await session.execute(
            select(Plan.id, Plan.guild_id)
            .where(*which)
            .order_by(Plan.start_at, Plan.id)
        )
        return [(plan_id, guild_id) for plan_id, guild_id in rows]


async def to_remind(sf: SessionFactory, now: datetime) -> list[tuple[int, int]]:
    """(일정, 서버)들. 부르기 직전에 하나씩 `claim` 으로 맡는다."""
    return await _ids(sf, *_due(now))


async def claim(sf: SessionFactory, plan_id: int, now: datetime) -> Saved | None:
    """알림을 맡는다. 부르기 전에 적어 두 번 부르지 않는다. 그사이 취소됐거나 미뤄졌으면 None."""
    async with sf() as session:
        plan = await session.scalar(
            sql_update(Plan)
            .where(Plan.id == plan_id, *_due(now))
            .values(reminded_at=now)
            .returning(Plan)
        )
        saved = plan and Saved(plan, await _people(session, plan_id))
        await session.commit()
        return saved


async def begun(sf: SessionFactory, now: datetime) -> list[tuple[int, int]]:
    """시작했고 아직 지우지 않은 (일정, 서버)들."""
    return await _ids(sf, *_ON_CARD, Plan.start_at <= now)


async def on_cards(sf: SessionFactory, now: datetime) -> list[tuple[int, int]]:
    """채널에 올라가 있고 아직 시작하지 않았거나 다음 주로 이어질 (일정, 서버)들."""
    return await _ids(sf, *_ON_CARD, _counted(now))


async def to_renew(sf: SessionFactory, now: datetime) -> list[tuple[int, int | None]]:
    """시작했고 다음 주 것을 아직 만들지 않은 매주 일정. 나만 보는 일정은 서버가 없다."""
    return await _ids(sf, Plan.weekly, Plan.start_at <= now)


async def renew(sf: SessionFactory, plan_id: int, now: datetime) -> Saved | None:
    """다음 주 같은 때의 일정을 같은 사람들로 만든다. 이미 만들었거나 취소됐으면 None.

    앞의 것의 `weekly` 를 함께 꺼 몇 번을 불러도 하나만 생긴다. 꺼져 있던 동안 지나간 주는 건너뛴다.
    자리는 앞의 것이 맡아 두었다(`_counted`). 채널에 올리는 것은 부른 쪽이 한다.
    """
    async with sf() as session:
        plan = await session.get(Plan, plan_id)
        if plan is None:
            return None
        # 키를 삭제하는 사람의 행이 새로 생기지 않게 모두의 일을 기다린 뒤 다시 읽는다
        people = {*await _people(session, plan_id), plan.creator_id} - {None}
        await _alone(session, plan.guild_id, *sorted(people))
        plan = await session.get(
            Plan, plan_id, with_for_update=True, populate_existing=True
        )
        if plan is None or not plan.weekly or plan.start_at > now:
            return None
        plan.weekly, start = False, plan.start_at + WEEK
        while start <= now:
            start += WEEK
        kept = ("kind", "boss", "difficulty", "title", "capacity")
        kept += ("guild_id", "channel_id", "creator_id")
        new = Plan(
            **{name: getattr(plan, name) for name in kept},
            weekly=True,
            start_at=start,
            reminded_at=_called(start, now),
        )
        session.add(new)
        await session.flush()
        members = await session.scalars(
            select(PlanMember).where(PlanMember.plan_id == plan_id)
        )
        for one in members.all():  # 들어온 차례를 그대로 둔다
            user, at = one.discord_user_id, one.joined_at
            session.add(PlanMember(plan_id=new.id, discord_user_id=user, joined_at=at))
        await session.commit()
        return Saved(new, await _people(session, new.id))


async def to_post(sf: SessionFactory, now: datetime) -> list[tuple[int, int]]:
    """채널에 올리지 못한 매주 일정. 지금 올리고 있는 것은 두게 `AGAIN` 이 지난 것만이다."""
    unposted = Plan.guild_id.is_not(None), Plan.message_id.is_(None)
    return await _ids(sf, Plan.weekly, *unposted, Plan.created_at <= now - AGAIN)


async def sweep(sf: SessionFactory, now: datetime) -> int:
    """시작하고 24시간이 지난 일정과, 올리다 그만둔 일정을 지운다. 지운 수.

    매주 일정은 다음 주 것을 만들 때까지 `KEEP_WEEKLY` 동안 두고, 올리지 못했으면 다시 올린다(`to_post`).
    """
    over = (Plan.start_at <= now - KEEP) & ~Plan.weekly
    over |= Plan.start_at <= now - KEEP_WEEKLY
    stuck = Plan.guild_id.is_not(None) & Plan.message_id.is_(None) & ~Plan.weekly
    stuck &= Plan.created_at <= now - UNPOSTED
    async with sf() as session:
        result = await session.execute(delete(Plan).where(or_(over, stuck)))
        await session.commit()
        return result.rowcount or 0


# ── 떠난 사람 ───────────────────────────────────────────────────────────────


def made_by(user_id: int) -> ColumnElement[bool]:
    return Plan.creator_id == user_id


async def forget(
    session: AsyncSession, user_id: int, guild_id: int | None = None
) -> Touched:
    """이 사람을 모든 일정(guild_id 를 주면 그 서버의 일정)에서 뺀다. 아무도 남지 않으면 일정을 지운다.

    커밋은 부른 쪽이 하고, 그 뒤에 `tell` 을 부른다.
    """
    mine = select(PlanMember.plan_id).where(PlanMember.discord_user_id == user_id)
    which = [or_(made_by(user_id), Plan.id.in_(mine))]
    if guild_id is not None:
        which.append(Plan.guild_id == guild_id)
    plans = await session.scalars(
        select(Plan).where(*which).order_by(Plan.id).with_for_update()
    )
    touched = Touched([], [])
    for plan in plans.all():
        left = tuple(u for u in await _people(session, plan.id) if u != user_id)
        if not left:
            touched.gone.append(Saved(plan, ()))
            await session.execute(delete(Plan).where(Plan.id == plan.id))
            continue
        touched.changed.append(plan.id)
        await session.execute(
            delete(PlanMember).where(
                PlanMember.plan_id == plan.id, PlanMember.discord_user_id == user_id
            )
        )
        if plan.creator_id == user_id:
            plan.creator_id = None
    return touched


async def leave_guild(sf: SessionFactory, guild_id: int, user_id: int) -> Touched:
    """서버를 나간 사람을 그 서버의 일정에서 뺀다."""
    async with sf() as session:
        await _alone(session, user_id)
        touched = await forget(session, user_id, guild_id)
        await session.commit()
    return touched


def tell(touched: Touched) -> None:
    """채널의 카드를 뒤에서 고친다. 기다리지 않는다."""
    if on_touched is not None and touched:
        task = asyncio.create_task(on_touched(touched))
        _telling.add(task)
        task.add_done_callback(_telling.discard)
