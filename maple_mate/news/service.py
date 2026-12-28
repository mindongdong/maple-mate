"""서버 소식 저장·조회 (전달-무관, ADR-0031).

참여자·채널 설정·직전 값의 DB 입출력과, 참여자 현재 값 조회를 맡는다. 판정은 `rules`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..leaderboard.models import ExpSnapshot
from ..nexon.errors import NexonAPIError
from ..notification.models import ChannelSettings
from ..registration.realm import Realm
from ..registration.service import Target, fetch_each
from .models import NewsMember, NewsPairState, NewsState
from .rules import Entry, PairKey, PairState

SessionFactory = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Current:
    """참여 캐릭터의 현재 값(character/basic 최신)."""

    entry: Entry
    image_url: str | None
    nickname: str = ""  # 서버 별명을 카드에 그릴 수 없을 때(이모지뿐) 대신 쓴다


@dataclass(frozen=True)
class NewsChannel:
    """소식을 켠 채널 1개. thread_id 는 참여자 전용일 때만 쓴다."""

    guild_id: int
    channel_id: int
    private: bool
    board_message_id: int | None
    thread_id: int | None


def to_entry(basic: Mapping) -> Entry | None:
    """character/basic 응답 → Entry. 레벨이나 경험치가 비면 None(조회 실패로 다룬다)."""
    level = basic.get("character_level")
    try:
        rate = float(basic.get("character_exp_rate"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None  # 0% 로 보면 다음 확인에서 없던 역전이 생긴다
    if level is None:
        return None
    return Entry(level=int(level), progress=round(int(level) + rate / 100, 4))


# ── 참여자 ──────────────────────────────────────────────────────────────────


async def member_ids(session_factory: SessionFactory, guild_id: int) -> list[int]:
    """참여를 누른 유저(누른 순서)."""
    async with session_factory() as session:
        rows = await session.execute(
            select(NewsMember.discord_user_id)
            .where(NewsMember.guild_id == guild_id)
            .order_by(NewsMember.created_at, NewsMember.discord_user_id)
        )
        return list(rows.scalars())


async def join(session_factory: SessionFactory, guild_id: int, user_id: int) -> None:
    async with session_factory() as session:
        await session.execute(
            pg_insert(NewsMember)
            .values(guild_id=guild_id, discord_user_id=user_id)
            .on_conflict_do_nothing()
        )
        await session.commit()


async def leave(session_factory: SessionFactory, guild_id: int, user_id: int) -> None:
    """참여 취소. 비교 기억은 다음 확인의 `prune` 이 지운다."""
    async with session_factory() as session:
        await session.execute(
            delete(NewsMember).where(
                NewsMember.guild_id == guild_id, NewsMember.discord_user_id == user_id
            )
        )
        await session.commit()


# ── 채널 설정 ───────────────────────────────────────────────────────────────


async def enabled_channels(
    session_factory: SessionFactory, guild_id: int | None = None
) -> list[NewsChannel]:
    """소식을 켠 채널. guild_id 를 주면 그 서버 것만."""
    stmt = select(ChannelSettings).where(ChannelSettings.news_alert.is_(True))
    if guild_id is not None:
        stmt = stmt.where(ChannelSettings.guild_id == guild_id)
    async with session_factory() as session:
        rows = (await session.execute(stmt)).scalars().all()
    return [
        NewsChannel(
            guild_id=r.guild_id,
            channel_id=r.channel_id,
            private=r.news_private,
            board_message_id=r.news_board_message_id,
            thread_id=r.news_thread_id,
        )
        for r in rows
    ]


async def enable_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int, *, private: bool
) -> None:
    """소식 켜기. 이미 있는 스레드 기억은 지우지 않는다(다시 참여자 전용으로 켜면 이어 쓴다)."""
    values = {"news_alert": True, "news_private": private}
    async with session_factory() as session:
        await session.execute(
            pg_insert(ChannelSettings)
            .values(guild_id=guild_id, channel_id=channel_id, **values)
            .on_conflict_do_update(
                index_elements=["guild_id", "channel_id"], set_=values
            )
        )
        await session.commit()


async def disable_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int
) -> None:
    """소식 끄기. 서버의 마지막 채널이면 비교 기억도 지운다(다시 켜면 첫 확인부터)."""
    await update_channel(session_factory, guild_id, channel_id, news_alert=False)
    if not await enabled_channels(session_factory, guild_id):
        for realm in Realm:
            await prune(session_factory, guild_id, realm, ())


async def is_news_thread(
    session_factory: SessionFactory, guild_id: int, channel_id: int
) -> bool:
    """봇이 만든 참여자 전용 스레드인지(소식을 끈 채널의 것도 포함)."""
    async with session_factory() as session:
        row = await session.execute(
            select(ChannelSettings.channel_id).where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.news_thread_id == channel_id,
            )
        )
        return row.first() is not None


async def update_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int, **values
) -> None:
    """채널 설정의 소식 컬럼 일부 갱신(끄기·현황판·스레드 id)."""
    async with session_factory() as session:
        await session.execute(
            update(ChannelSettings)
            .where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.channel_id == channel_id,
            )
            .values(**values)
        )
        await session.commit()


# ── 직전 값 ─────────────────────────────────────────────────────────────────


async def prune(
    session_factory: SessionFactory, guild_id: int, realm: Realm, ocids: Iterable[str]
) -> None:
    """지금 참여 중이 아닌 캐릭터의 기억을 지운다.

    참여 취소·대표 변경·캐릭터 삭제·시즌 종료가 모두 여기로 모인다. 다시 들어오면 첫 확인이 된다.
    """
    keep = list(ocids)
    async with session_factory() as session:
        await session.execute(
            delete(NewsState).where(
                NewsState.guild_id == guild_id,
                NewsState.realm == realm.value,
                NewsState.ocid.not_in(keep),
            )
        )
        await session.execute(
            delete(NewsPairState).where(
                NewsPairState.guild_id == guild_id,
                NewsPairState.realm == realm.value,
                NewsPairState.ocid_a.not_in(keep) | NewsPairState.ocid_b.not_in(keep),
            )
        )
        await session.commit()


async def load_state(
    session_factory: SessionFactory, guild_id: int, realm: Realm
) -> tuple[dict[str, Entry], dict[PairKey, PairState]]:
    async with session_factory() as session:
        states = (
            await session.execute(
                select(NewsState).where(
                    NewsState.guild_id == guild_id, NewsState.realm == realm.value
                )
            )
        ).scalars()
        pairs = (
            await session.execute(
                select(NewsPairState).where(
                    NewsPairState.guild_id == guild_id,
                    NewsPairState.realm == realm.value,
                )
            )
        ).scalars()
        return (
            {s.ocid: Entry(level=s.level, progress=s.progress) for s in states},
            {
                (p.ocid_a, p.ocid_b): PairState(
                    leader=p.leader,
                    anchor=p.anchor,
                    last_sent=p.last_sent,
                    flipped_on=p.flipped_on,
                )
                for p in pairs
            },
        )


async def save_state(
    session_factory: SessionFactory,
    guild_id: int,
    realm: Realm,
    entries: Mapping[str, Entry],
    pairs: Mapping[PairKey, PairState],
) -> None:
    """이번에 조회한 값과 바뀐 쌍 기억을 한 트랜잭션으로 덮어쓴다."""
    base = {"guild_id": guild_id, "realm": realm.value}
    async with session_factory() as session:
        for ocid, entry in entries.items():
            values = {"level": entry.level, "progress": entry.progress}
            await session.execute(
                pg_insert(NewsState)
                .values(**base, ocid=ocid, **values)
                .on_conflict_do_update(
                    index_elements=["guild_id", "realm", "ocid"], set_=values
                )
            )
        for (ocid_a, ocid_b), pair in pairs.items():
            values = {
                "leader": pair.leader,
                "anchor": pair.anchor,
                "last_sent": pair.last_sent,
                "flipped_on": pair.flipped_on,
            }
            await session.execute(
                pg_insert(NewsPairState)
                .values(**base, ocid_a=ocid_a, ocid_b=ocid_b, **values)
                .on_conflict_do_update(
                    index_elements=["guild_id", "realm", "ocid_a", "ocid_b"],
                    set_=values,
                )
            )
        await session.commit()


# ── 넥슨 조회 ───────────────────────────────────────────────────────────────


async def fetch_current(
    deps: Deps, targets: Sequence[Target], cache: dict[str, dict] | None = None
) -> dict[str, Current]:
    """참여 캐릭터의 현재 레벨·경험치·외형. 실패한 캐릭터는 결과에서 빠진다.

    cache 를 넘기면 여러 서버에 등록된 같은 캐릭터를 한 번만 조회한다.
    """
    seen = {} if cache is None else cache

    async def fetch(ocid: str) -> tuple[str, dict]:
        if ocid not in seen:
            seen[ocid] = await deps.nexon.character_basic(ocid, fresh=True)
        return ocid, seen[ocid]

    outcomes = await fetch_each(
        targets=targets,
        nexon=deps.nexon,
        session_factory=deps.session_factory,
        command="소식알림",
        fetch=fetch,
    )
    result: dict[str, Current] = {}
    for outcome in outcomes:
        if not outcome.ok:
            continue
        ocid, basic = outcome.data
        entry = to_entry(basic)
        # ocid 가 바뀐 캐릭터는 다음 확인에서 새 ocid 로 첫 확인을 한다.
        if entry is not None and ocid == outcome.target.ocid:
            result[ocid] = Current(
                entry=entry,
                image_url=basic.get("character_image"),
                nickname=basic.get("character_name") or "",
            )
    return result


async def progress_on(deps: Deps, ocid: str, day: date) -> float | None:
    """그 날 마감 시점의 진행도. 기록이 없거나 실패하면 None."""
    try:
        basic = await deps.nexon.character_basic(ocid, day.isoformat())
    except NexonAPIError:
        return None
    entry = to_entry(basic)
    return entry.progress if entry else None


async def days_led(
    session_factory: SessionFactory,
    guild_id: int,
    loser: str,
    winner: str,
    today: date,
) -> int | None:
    """loser 가 winner 를 앞서 온 기간(일). 경험치 스냅샷(최대 90일)에 뒤집힌 날이 없으면 None."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    ExpSnapshot.snapshot_date,
                    ExpSnapshot.ocid,
                    ExpSnapshot.character_level,
                    ExpSnapshot.exp_rate,
                ).where(
                    ExpSnapshot.guild_id == guild_id,
                    ExpSnapshot.ocid.in_([loser, winner]),
                    ExpSnapshot.snapshot_date >= today - timedelta(days=90),
                )
            )
        ).all()
    by_day: dict[date, dict[str, float]] = {}
    for day, ocid, level, rate in rows:
        by_day.setdefault(day, {})[ocid] = level + (rate or 0) / 100
    winner_led = [
        day
        for day, values in by_day.items()
        if len(values) == 2 and values[winner] > values[loser]
    ]
    return (today - max(winner_led)).days if winner_led else None
