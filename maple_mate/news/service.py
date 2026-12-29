"""서버 소식 저장·조회 (전달-무관, ADR-0031).

참여자·채널 설정·직전 값의 DB 입출력과, 참여자 현재 값 조회를 맡는다. 판정은 `rules`.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..leaderboard.models import UserExpSnapshot
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError
from ..notification.models import ChannelSettings, NoticeState
from ..registration.realm import Realm
from ..registration.service import Target, fetch_each
from ..union.service import union_latest
from .daily import KINDS, Feat
from .models import NewsBest, NewsMember, NewsPairState, NewsPending, NewsState
from .rules import Entry, PairKey, PairState

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]


@dataclass(frozen=True)
class Current:
    """참여 캐릭터의 현재 값(character/basic 최신)."""

    entry: Entry
    image_url: str | None
    nickname: str = ""  # 서버 별명을 카드에 그릴 수 없을 때(이모지뿐) 대신 쓴다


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


async def is_member(
    session_factory: SessionFactory, guild_id: int, user_id: int
) -> bool:
    """참여를 눌렀는지. 키가 무효가 돼도 참여는 남아, 키를 다시 등록하면 돌아온다."""
    async with session_factory() as session:
        return await session.get(NewsMember, (guild_id, user_id)) is not None


async def get_member(
    session_factory: SessionFactory, guild_id: int, user_id: int
) -> NewsMember | None:
    """참여 기록과 강화·파괴 소식을 켰는지. 참여하지 않았으면 None."""
    async with session_factory() as session:
        return await session.get(NewsMember, (guild_id, user_id))


async def set_history_news(
    session_factory: SessionFactory,
    guild_id: int,
    user_id: int,
    **values: bool,
) -> None:
    """강화 소식(`enhance_news`)이나 파괴 소식(`destroy_news`)을 이 서버에서 켜고 끈다. 참여하지 않았으면 그대로다."""
    async with session_factory() as session:
        await session.execute(
            update(NewsMember)
            .where(
                NewsMember.guild_id == guild_id, NewsMember.discord_user_id == user_id
            )
            .values(**values)
        )
        await session.commit()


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
    await _forget_if_silent(session_factory, guild_id)


# ── 채널 설정 ───────────────────────────────────────────────────────────────


async def enabled_channels(
    session_factory: SessionFactory, guild_id: int | None = None
) -> list[tuple[int, int]]:
    """소식을 보낼 (guild_id, channel_id). guild_id 를 주면 그 서버 것만.

    참여자만 보던 채널(`news_private`)은 뺀다 — 자동으로 공개하지 않는다(ADR-0034 결정 15).
    """
    stmt = select(ChannelSettings.guild_id, ChannelSettings.channel_id).where(
        ChannelSettings.news_alert.is_(True), ChannelSettings.news_private.is_(False)
    )
    if guild_id is not None:
        stmt = stmt.where(ChannelSettings.guild_id == guild_id)
    async with session_factory() as session:
        rows = (await session.execute(stmt)).all()
    return [(row.guild_id, row.channel_id) for row in rows]


async def needs_channel(session_factory: SessionFactory, guild_id: int) -> bool:
    """참여자만 보던 소식이 멈춰, 서버 관리 권한자가 채널을 다시 골라야 하는 서버인지."""
    async with session_factory() as session:
        row = await session.execute(
            select(ChannelSettings.channel_id).where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.news_alert.is_(True),
                ChannelSettings.news_private.is_(True),
            )
        )
        return row.first() is not None


async def enable_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int
) -> None:
    """소식을 올릴 채널로 고른다. 서버의 다른 채널은 꺼서 한 곳만 남긴다.

    소식이 멈춰 있던 서버면 비교 기억을 비운다 — 멈춘 동안의 변화가 첫 확인에 쏟아지지 않는다.
    """
    values = {"news_alert": True, "news_private": False}
    async with session_factory() as session:
        running = await session.scalar(
            select(ChannelSettings.channel_id)
            .where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.news_alert.is_(True),
                ChannelSettings.news_private.is_(False),
            )
            .limit(1)
        )
        if running is None:
            for state in (NewsState, NewsPairState, NewsPending):
                await session.execute(delete(state).where(state.guild_id == guild_id))
        await session.execute(
            update(ChannelSettings)
            .where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.channel_id != channel_id,
            )
            .values(news_alert=False)
        )
        await session.execute(
            pg_insert(ChannelSettings)
            .values(guild_id=guild_id, channel_id=channel_id, **values)
            .on_conflict_do_update(
                index_elements=["guild_id", "channel_id"], set_=values
            )
        )
        await session.commit()


async def _forget_if_silent(session_factory: SessionFactory, guild_id: int) -> None:
    """소식을 보내는 채널이 없는 서버면 비교 기억을 지운다 — 확인이 돌지 않아 `prune` 이 지우지 못한다."""
    if not await enabled_channels(session_factory, guild_id):
        for realm in Realm:
            await prune(session_factory, guild_id, realm, ())
        await take_pending(session_factory, guild_id)  # 보낼 곳이 없으니 버린다


async def disable_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int | None = None
) -> bool:
    """소식 끄기. 채널을 비우면 서버 전체다. 켜져 있던 채널(멈춘 것 포함)이면 True."""
    stmt = update(ChannelSettings).where(
        ChannelSettings.guild_id == guild_id, ChannelSettings.news_alert.is_(True)
    )
    if channel_id is not None:
        stmt = stmt.where(ChannelSettings.channel_id == channel_id)
    async with session_factory() as session:
        result = await session.execute(stmt.values(news_alert=False))
        await session.commit()
    await _forget_if_silent(session_factory, guild_id)
    return (result.rowcount or 0) > 0


async def boards(session_factory: SessionFactory) -> list[tuple[int, int]]:
    """채널에 남아 있는 옛 참여 현황판 (channel_id, message_id)."""
    async with session_factory() as session:
        rows = await session.execute(
            select(
                ChannelSettings.channel_id, ChannelSettings.news_board_message_id
            ).where(ChannelSettings.news_board_message_id.is_not(None))
        )
        return [(channel_id, message_id) for channel_id, message_id in rows]


async def forget_board(
    session_factory: SessionFactory, channel_id: int, message_id: int
) -> None:
    async with session_factory() as session:
        await session.execute(
            update(ChannelSettings)
            .where(
                ChannelSettings.channel_id == channel_id,
                ChannelSettings.news_board_message_id == message_id,
            )
            .values(news_board_message_id=None)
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


# ── 일일 소식 (#126) ────────────────────────────────────────────────────────

DAILY_KEY = "news:daily"  # notice_state 의 행. 마지막으로 판정한 날짜


async def last_daily(session_factory: SessionFactory) -> date | None:
    async with session_factory() as session:
        day = await session.scalar(
            select(NoticeState.last_identifier).where(NoticeState.category == DAILY_KEY)
        )
    return date.fromisoformat(day) if day else None


async def load_bests(
    session_factory: SessionFactory, ocids: Iterable[str]
) -> dict[str, dict[str, int]]:
    """ocid → 종류 → 지금까지의 최고값."""
    async with session_factory() as session:
        rows = await session.execute(
            select(NewsBest.ocid, NewsBest.kind, NewsBest.value).where(
                NewsBest.ocid.in_(list(ocids))
            )
        )
        bests: dict[str, dict[str, int]] = {}
        for ocid, kind, value in rows:
            bests.setdefault(ocid, {})[kind] = value
        return bests


async def save_daily(
    session_factory: SessionFactory,
    now: datetime,
    values: Mapping[str, Mapping[str, int]],
    feats: Mapping[int, Sequence[Feat]],
    *,
    keep: Iterable[str],
) -> None:
    """오늘의 판정을 한 트랜잭션으로 저장한다 — 최고값, 서버마다 보낼 줄, 오늘 표시.

    keep 에 없는 캐릭터의 최고값은 지운다(참여 취소, 대표 변경, 키 무효). 돌아오면 첫 확인이다.
    그제까지 보내지 못한 줄은 버린다.
    """
    yesterday = datetime.combine(now.date() - timedelta(days=1), time(), now.tzinfo)
    best = pg_insert(NewsBest)
    best = best.on_conflict_do_update(
        index_elements=["ocid", "kind"],
        set_={
            "value": func.greatest(NewsBest.value, best.excluded.value),
            "updated_at": now,
        },
    )
    mark = {"last_identifier": now.date().isoformat(), "updated_at": now}
    async with session_factory() as session:
        await session.execute(delete(NewsBest).where(NewsBest.ocid.not_in(list(keep))))
        for ocid, by_kind in values.items():
            for kind, value in by_kind.items():
                await session.execute(
                    best.values(ocid=ocid, kind=kind, value=value, updated_at=now)
                )
        await session.execute(
            delete(NewsPending).where(NewsPending.created_at < yesterday)
        )
        for guild_id, lines in feats.items():
            for feat in lines:
                await session.execute(
                    delete(
                        NewsPending
                    ).where(  # 못 보낸 같은 종류의 줄은 새 줄이 대신한다
                        NewsPending.guild_id == guild_id,
                        NewsPending.ocid == feat.ocid,
                        NewsPending.kind == feat.kind,
                    )
                )
                await session.execute(
                    pg_insert(NewsPending).values(
                        guild_id=guild_id,
                        realm=feat.realm.value,
                        ocid=feat.ocid,
                        kind=feat.kind,
                        detail={"value": feat.value},
                        created_at=now,
                    )
                )
        await session.execute(
            pg_insert(NoticeState)
            .values(category=DAILY_KEY, **mark)
            .on_conflict_do_update(index_elements=["category"], set_=mark)
        )
        await session.commit()


async def take_pending(session_factory: SessionFactory, guild_id: int) -> list[Feat]:
    """서버의 보낼 줄을 꺼내면서 지운다. 발송이 실패해도 다시 보내지 않는다."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                delete(NewsPending)
                .where(NewsPending.guild_id == guild_id)
                .returning(
                    NewsPending.realm,
                    NewsPending.ocid,
                    NewsPending.kind,
                    NewsPending.detail,
                )
            )
        ).all()
        await session.commit()
    return [
        Feat(Realm(realm), ocid, kind, detail["value"])
        for realm, ocid, kind, detail in rows
        if kind in KINDS and isinstance(detail.get("value"), int)
    ]


# ── 넥슨 조회 ───────────────────────────────────────────────────────────────


async def fetch_current(deps: Deps, targets: Sequence[Target]) -> dict[str, Current]:
    """참여 캐릭터의 현재 레벨·경험치·외형. 실패한 캐릭터는 결과에서 빠진다.

    여러 서버에 있는 캐릭터도 한 번만 조회한다. 실패해도 다시 부르지 않는다.
    """

    async def fetch(ocid: str) -> tuple[str, dict]:
        return ocid, await deps.nexon.character_basic(ocid, fresh=True)

    result: dict[str, Current] = {}
    for target in {t.ocid: t for t in targets}.values():
        try:
            [outcome] = await fetch_each(
                targets=[target],
                nexon=deps.nexon,
                session_factory=deps.session_factory,
                command="소식알림",
                fetch=fetch,
            )
            if not outcome.ok:
                continue
            ocid, basic = outcome.data
            entry = to_entry(basic)
        except Exception:  # 한 캐릭터의 오류가 모든 서버의 소식을 막지 않는다
            log.exception("소식 조회 실패 (user=%s)", target.discord_user_id)
            continue
        # ocid 가 바뀐 캐릭터는 다음 확인에서 새 ocid 로 첫 확인을 한다.
        if entry is not None and ocid == target.ocid:
            result[ocid] = Current(
                entry=entry,
                image_url=basic.get("character_image"),
                nickname=basic.get("character_name") or "",
            )
    return result


async def fetch_unions(deps: Deps, targets: Sequence[Target]) -> dict[str, int]:
    """캐릭터의 유니온 레벨. 실패했거나 기록이 없는 캐릭터는 결과에서 빠진다."""
    now = datetime.now(KST)

    async def fetch(ocid: str) -> int:
        return int((await union_latest(deps.nexon, ocid, now))["union_level"])

    result: dict[str, int] = {}
    for target in targets:
        try:
            [outcome] = await fetch_each(
                targets=[target],
                nexon=deps.nexon,
                session_factory=deps.session_factory,
                command="일일소식",
                fetch=fetch,
            )
        except (KeyError, TypeError, ValueError):  # 유니온이 없는 캐릭터는 빈 값이 온다
            continue
        except Exception:  # 한 캐릭터의 오류가 모든 서버의 소식을 막지 않는다
            log.exception("유니온 조회 실패 (user=%s)", target.discord_user_id)
            continue
        if outcome.ok:
            result[target.ocid] = outcome.data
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
    loser: str,
    winner: str,
    today: date,
) -> int | None:
    """loser 가 winner 를 앞서 온 기간(일). 경험치 스냅샷(최대 90일)에 뒤집힌 날이 없으면 None."""
    async with session_factory() as session:
        rows = (
            await session.execute(
                select(
                    UserExpSnapshot.snapshot_date,
                    UserExpSnapshot.ocid,
                    UserExpSnapshot.character_level,
                    UserExpSnapshot.exp_rate,
                ).where(
                    UserExpSnapshot.ocid.in_([loser, winner]),
                    UserExpSnapshot.snapshot_date >= today - timedelta(days=90),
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
