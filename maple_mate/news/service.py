"""서버 소식 저장·조회 (전달-무관, ADR-0031).

참여자·채널 설정·직전 값의 DB 입출력과, 참여자 현재 값 조회를 맡는다. 판정은 `rules`.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta
from enum import IntEnum

from sqlalchemy import Delete, and_, case, delete, func, select, update
from sqlalchemy.dialects.postgresql import Insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..dependencies import Deps
from ..history.potential_service import fetch_potential_records
from ..history.service import (
    HistoryTarget,
    fetch_starforce_records,
    get_users_history_targets,
)
from ..leaderboard.models import UserExpSnapshot
from ..leaderboard.service import progress
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError
from ..notification.models import ChannelSettings, NoticeState
from ..registration.key_state import watch
from ..registration.models import UserCharacter, UserProfile
from ..registration.participants import participants
from ..registration.realm import Realm
from ..registration.service import (
    NOT_LEFT,
    Target,
    fetch_each,
    get_my_character_targets,
)
from ..share import service as share
from ..share.models import ShareLink
from ..union.service import union_latest
from . import enhance, game_achievements, rolls
from .daily import GAME, HOUR, JUDGED, KINDS, LISTED, Feat
from .models import (
    FIRST_PAIR_KEY,
    GRAPH_KEY,
    NEWS_OFF_KEY,
    GuildWelcome,
    NewsBest,
    NewsCardDay,
    NewsEnhanceMark,
    NewsGameAchievement,
    NewsMember,
    NewsPairState,
    NewsPending,
    NewsState,
)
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
    return Entry(level=int(level), progress=progress(int(level), rate))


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
    """참여 기록과 그 스위치들. 참여하지 않았으면 None."""
    async with session_factory() as session:
        return await session.get(NewsMember, (guild_id, user_id))


# 소식 스위치 → 끄면 버리는 일일 소식의 줄
_LINES_OF = {
    "enhance_news": (enhance.FeatKind.STAR.value, enhance.FeatKind.LEGEND.value),
    "destroy_news": (enhance.FeatKind.DESTROY.value,),
    "achievement_news": (GAME,),
}


def _drop_lines(guild_id: int, user_id: int) -> Delete:
    """이 서버의 다음 일일 소식에서 그 사람의 줄을 지운다. 뺀 캐릭터의 줄도 든다."""
    mine = select(UserCharacter.ocid).where(UserCharacter.discord_user_id == user_id)
    return delete(NewsPending).where(
        NewsPending.guild_id == guild_id, NewsPending.ocid.in_(mine)
    )


async def set_history_news(
    session_factory: SessionFactory,
    guild_id: int,
    user_id: int,
    **values: bool,
) -> None:
    """강화(`enhance_news`), 파괴(`destroy_news`), 업적(`achievement_news`) 소식과 강화 운(`luck_shown`),
    친구의 공유 링크에 나오기(`share_shown`)를 이 서버에서 켜고 끈다. 참여하지 않았으면 그대로다.

    끈 소식의 아직 올리지 않은 줄은 버린다. 10시 전에 다시 켜도 그 전에 잡힌 것은 올라오지 않는다(#348).
    강화 운과 공유 링크를 끄면 내가 나온 그 서버의 링크를 닫는다(#367).
    """
    off = [
        kind
        for key, kinds in _LINES_OF.items()
        if values.get(key) is False
        for kind in kinds
    ]
    async with session_factory() as session:
        await session.execute(
            update(NewsMember)
            .where(
                NewsMember.guild_id == guild_id, NewsMember.discord_user_id == user_id
            )
            .values(**values)
        )
        if off:
            lines = _drop_lines(guild_id, user_id).where(NewsPending.kind.in_(off))
            await session.execute(lines)
        closed, here = 0, ShareLink.guild_id == guild_id
        if values.get("share_shown") is False:
            closed += await share.close(session, here, share.showing(user_id))
        if values.get("luck_shown") is False:
            luck = ShareLink.field == share.LUCK
            closed += await share.close(session, here, luck, share.involving(user_id))
        await session.commit()
    if closed:
        share.clear_soon()


async def join(
    session_factory: SessionFactory,
    guild_id: int,
    user_id: int,
    *,
    achievements: bool,
    shared: bool = False,
) -> None:
    """achievements = 동의 화면이 메이플 업적을 말했는지. 아니면 업적 소식은 꺼진 채다.

    shared = 동의 화면이 공유 링크를 말했는지. 아니면 안내 전이라 친구의 링크에서 가려진다(#369).
    """
    async with session_factory() as session:
        await session.execute(
            pg_insert(NewsMember)
            .values(
                guild_id=guild_id,
                discord_user_id=user_id,
                achievement_news=achievements,
                share_shown=True if shared else None,
            )
            .on_conflict_do_nothing()
        )
        await session.commit()


async def leave(session_factory: SessionFactory, guild_id: int, user_id: int) -> None:
    """참여 취소. 아직 올리지 않은 일일 소식의 줄도 버리고, 이 서버에서 내가 만들었거나 나온 공유 링크를 닫는다.

    비교 기억은 다음 확인의 `prune` 이 지운다.
    """
    async with session_factory() as session:
        await session.execute(
            delete(NewsMember).where(
                NewsMember.guild_id == guild_id, NewsMember.discord_user_id == user_id
            )
        )
        await session.execute(_drop_lines(guild_id, user_id))
        closed = await share.close(
            session, ShareLink.guild_id == guild_id, share.involving(user_id)
        )
        await session.commit()
    if closed:
        share.clear_soon()
    await _forget_if_silent(session_factory, guild_id)


async def welcome(session_factory: SessionFactory, guild_id: int, user_id: int) -> bool:
    """환영한 사람으로 적는다. 이 서버에서 처음이면 True. 함께 불러도 한 번만 True 다."""
    return await _once(
        session_factory,
        pg_insert(GuildWelcome)
        .values(guild_id=guild_id, discord_user_id=user_id)
        .returning(GuildWelcome.guild_id),
    )


async def mark_first_pair(session_factory: SessionFactory, guild_id: int) -> bool:
    """첫 비교 카드를 올린 서버로 적는다. 처음이면 True. 봇이 서버에서 나가면 지워진다."""
    return await _once(
        session_factory,
        pg_insert(NoticeState)
        .values(category=f"{FIRST_PAIR_KEY}{guild_id}")
        .returning(NoticeState.category),
    )


async def _once(session_factory: SessionFactory, stmt: Insert) -> bool:
    """행이 새로 들어갔는지."""
    async with session_factory() as session:
        new = await session.scalar(stmt.on_conflict_do_nothing())
        await session.commit()
    return new is not None


# ── 채널 설정 ───────────────────────────────────────────────────────────────

# 소식이 나가는 채널. 참여자만 보던 채널(`news_private`)과 보낼 수 없어 멈춘 채널(#131)은 뺀다.
_RUNNING = (
    ChannelSettings.news_alert.is_(True),
    ChannelSettings.news_private.is_(False),
    ChannelSettings.news_stopped_at.is_(None),
)


async def enabled_channels(
    session_factory: SessionFactory, guild_id: int | None = None
) -> list[tuple[int, int]]:
    """소식을 보낼 (guild_id, channel_id). guild_id 를 주면 그 서버 것만.

    참여자만 보던 채널은 자동으로 공개하지 않는다(ADR-0034 결정 15).
    """
    stmt = select(ChannelSettings.guild_id, ChannelSettings.channel_id).where(*_RUNNING)
    if guild_id is not None:
        stmt = stmt.where(ChannelSettings.guild_id == guild_id)
    async with session_factory() as session:
        rows = (await session.execute(stmt)).all()
    return [(row.guild_id, row.channel_id) for row in rows]


class Place(IntEnum):
    """개편 안내(#275)를 올려 볼 채널의 종류. 작은 것부터 올려 본다."""

    NEWS = 1  # 소식이 올라가는 채널
    PRIVATE = 2  # 참여자만 보던 소식의 채널. 소식은 멈춰 있다
    EXP = 3  # 매일 경험치 순위를 올리던 채널
    NOTICE = 4
    SUNDAY = 5


async def notice_places(
    session_factory: SessionFactory,
) -> dict[int, list[tuple[Place, int]]]:
    """서버 → 개편 안내를 올려 볼 (종류, 채널). 켜 둔 채널이 없는 서버는 빠진다."""
    kind = case(
        (and_(*_RUNNING), Place.NEWS.value),
        (
            ChannelSettings.news_alert & ChannelSettings.news_private,
            Place.PRIVATE.value,
        ),
        (ChannelSettings.exp_alert, Place.EXP.value),
        (ChannelSettings.notice_alert, Place.NOTICE.value),
        (ChannelSettings.sunday_alert, Place.SUNDAY.value),
    )
    stmt = (
        select(ChannelSettings.guild_id, kind, ChannelSettings.channel_id)
        .where(kind.is_not(None))
        .order_by(ChannelSettings.guild_id, kind, ChannelSettings.channel_id)
    )
    places: dict[int, list[tuple[Place, int]]] = {}
    async with session_factory() as session:
        for guild_id, place, channel_id in await session.execute(stmt):
            places.setdefault(guild_id, []).append((Place(place), channel_id))
    return places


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


async def channel_unset(session_factory: SessionFactory, guild_id: int) -> bool:
    """참여자는 있는데 소식 채널을 고른 적도, 소식을 끈 적도 없는 서버인지(#273)."""
    picked = select(ChannelSettings.channel_id).where(
        ChannelSettings.guild_id == guild_id, ChannelSettings.news_alert.is_(True)
    )
    off = select(NoticeState.category).where(
        NoticeState.category == f"{NEWS_OFF_KEY}{guild_id}"
    )
    unset = ~picked.exists() & ~off.exists() & participants(guild_id).exists()
    async with session_factory() as session:
        return bool(await session.scalar(select(unset)))


async def stop_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int
) -> None:
    """채널이 없거나 권한이 없어 소식을 멈춘다. 관리자가 채널을 다시 골라야 풀린다(#131)."""
    async with session_factory() as session:
        await session.execute(
            update(ChannelSettings)
            .where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.channel_id == channel_id,
                *_RUNNING,
            )
            .values(news_stopped_at=func.now())
        )
        await session.commit()
    await _forget_if_silent(session_factory, guild_id)


async def is_stopped(session_factory: SessionFactory, guild_id: int) -> bool:
    """소식을 보낼 수 없어 멈춘 채널이 있는 서버인지."""
    async with session_factory() as session:
        row = await session.execute(
            select(ChannelSettings.channel_id).where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.news_alert.is_(True),
                ChannelSettings.news_stopped_at.is_not(None),
            )
        )
        return row.first() is not None


async def enable_channel(
    session_factory: SessionFactory, guild_id: int, channel_id: int
) -> None:
    """소식을 올릴 채널로 고른다. 서버의 다른 채널은 꺼서 한 곳만 남긴다.

    소식이 멈춰 있던 서버면 비교 기억을 비운다 — 멈춘 동안의 변화가 첫 확인에 쏟아지지 않는다. 주간 경험치
    그래프도 다음 월요일부터다(#269).
    """
    values = {"news_alert": True, "news_private": False, "news_stopped_at": None}
    async with session_factory() as session:
        running = await session.scalar(
            select(ChannelSettings.channel_id)
            .where(ChannelSettings.guild_id == guild_id, *_RUNNING)
            .limit(1)
        )
        if running is None:
            for state in (NewsState, NewsPairState, NewsPending):
                await session.execute(delete(state).where(state.guild_id == guild_id))
            await session.execute(_end_week(guild_id, graph_week(datetime.now(KST))))
        await session.execute(
            update(ChannelSettings)
            .where(
                ChannelSettings.guild_id == guild_id,
                ChannelSettings.channel_id != channel_id,
            )
            .values(news_alert=False, news_stopped_at=None)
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
    """소식 끄기. 켜져 있던 채널(멈춘 것 포함)이면 True.

    채널을 비우면 서버 전체이고, 소식 없이 쓰기로 한 서버로 적는다(#273).
    """
    stmt = update(ChannelSettings).where(
        ChannelSettings.guild_id == guild_id, ChannelSettings.news_alert.is_(True)
    )
    if channel_id is not None:
        stmt = stmt.where(ChannelSettings.channel_id == channel_id)
    async with session_factory() as session:
        result = await session.execute(
            stmt.values(news_alert=False, news_stopped_at=None)
        )
        if channel_id is None:
            await session.execute(
                pg_insert(NoticeState)
                .values(category=f"{NEWS_OFF_KEY}{guild_id}")
                .on_conflict_do_nothing()
            )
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
    넥슨에 묻는 사이 키를 삭제한 사람의 캐릭터는 적지 않는다.
    그제까지 보내지 못한 줄은 버린다. 넘친 소식(#128)과 메이플 업적(#310)은 일어난 다음 날의 줄이라 하루 더 둔다.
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
    seen = {*values, *(feat.ocid for lines in feats.values() for feat in lines)}
    async with session_factory() as session:
        # 키의 삭제도 프로필부터 잠근다. 기다렸다가 지우므로 삭제한 뒤에 남지 않는다
        saved = set(
            await session.scalars(
                select(UserCharacter.ocid)
                .join(
                    UserProfile,
                    UserProfile.discord_user_id == UserCharacter.discord_user_id,
                )
                .where(UserCharacter.ocid.in_(seen))
                .order_by(UserProfile.discord_user_id)
                .with_for_update(read=True, of=UserProfile)
            )
        )
        await session.execute(delete(NewsBest).where(NewsBest.ocid.not_in(list(keep))))
        for ocid, by_kind in values.items():
            if ocid not in saved:
                continue
            for kind, value in by_kind.items():
                await session.execute(
                    best.values(ocid=ocid, kind=kind, value=value, updated_at=now)
                )
        await session.execute(
            delete(NewsPending).where(
                NewsPending.created_at
                < case(
                    (NewsPending.kind.in_(JUDGED), yesterday),
                    else_=yesterday - timedelta(days=1),
                )
            )
        )
        for guild_id, lines in feats.items():
            for feat in lines:
                if feat.ocid not in saved:
                    continue
                # 못 보낸 같은 종류의 줄은 새 줄이 대신한다. 전투력 역전은 상대가 달라 함께 싣는다(#285)
                if feat.kind in KINDS:
                    await session.execute(
                        delete(NewsPending).where(
                            NewsPending.guild_id == guild_id,
                            NewsPending.ocid == feat.ocid,
                            NewsPending.kind == feat.kind,
                        )
                    )
                others = {"others": feat.others} if feat.others else {}
                await session.execute(
                    pg_insert(NewsPending).values(
                        guild_id=guild_id,
                        realm=feat.realm.value,
                        ocid=feat.ocid,
                        kind=feat.kind,
                        detail={"value": feat.value, **others},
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
        Feat(
            Realm(realm),
            ocid,
            kind,
            detail["value"],
            tuple(detail.get("others", ())),
            detail.get("id", ""),
        )
        for realm, ocid, kind, detail in rows
        if kind in LISTED
        and isinstance(detail.get("value"), int)
        and isinstance(detail.get("others", []), list)
        and isinstance(detail.get("id", ""), str)
    ]


# ── 하루 상한 (#128) ────────────────────────────────────────────────────────


async def take_card(
    session_factory: SessionFactory, guild_id: int, realm: Realm, day: date, limit: int
) -> bool:
    """오늘의 즉시 카드 한 장을 쓴다. 이미 limit 장을 썼으면 False. 함께 불러도 limit 을 넘지 않는다."""
    first = pg_insert(NewsCardDay).values(
        guild_id=guild_id, realm=realm.value, day=day, cards=1
    )
    today = NewsCardDay.day == day
    stmt = first.on_conflict_do_update(
        index_elements=["guild_id", "realm"],
        set_={"day": day, "cards": case((today, NewsCardDay.cards + 1), else_=1)},
        where=~today | (NewsCardDay.cards < limit),
    ).returning(NewsCardDay.cards)
    async with session_factory() as session:
        taken = await session.scalar(stmt)
        await session.commit()
    return taken is not None


async def add_overflow(
    session_factory: SessionFactory, guild_id: int, feats: Sequence[Feat], now: datetime
) -> None:
    """상한을 넘친 소식과 메이플 업적(#310)을 다음 일일 소식의 줄로 남긴다. 한 사람의 같은 종류도 모두 남긴다."""
    rows = [
        {
            "guild_id": guild_id,
            "realm": feat.realm.value,
            "ocid": feat.ocid,
            "kind": feat.kind,
            "detail": {"value": feat.value, "others": feat.others}
            | ({"id": feat.id} if feat.id else {}),
            "created_at": now,
        }
        for feat in feats
    ]
    async with session_factory() as session:
        await session.execute(pg_insert(NewsPending).values(rows))
        await session.commit()


# ── 주간 경험치 그래프 (#269) ───────────────────────────────────────────────

_GRAPH_OFF = "off"
_GRAPH_MARK = NoticeState.last_identifier
_GRAPH_DONE = func.btrim(func.replace(_GRAPH_MARK, _GRAPH_OFF, ""))


def graph_week(now: datetime) -> date:
    """지금 끝낼 주의 월요일. 월요일 10시에 바뀐다."""
    day = (now.astimezone(KST) - timedelta(hours=HOUR)).date()
    return day - timedelta(days=day.weekday())


async def graph_state(
    session_factory: SessionFactory, guild_id: int
) -> tuple[bool, date | None]:
    """(켜져 있는지, 마지막으로 끝낸 주). 기본은 켜짐."""
    async with session_factory() as session:
        row = await session.get(NoticeState, f"{GRAPH_KEY}{guild_id}")
    mark = (row and row.last_identifier) or ""
    done = mark.removeprefix(_GRAPH_OFF).strip()
    return not mark.startswith(_GRAPH_OFF), date.fromisoformat(done) if done else None


async def set_graph(session_factory: SessionFactory, guild_id: int, on: bool) -> None:
    """켜고 끈다. 끝낸 주는 남아, 껐다 켜도 같은 주에 다시 올리지 않는다."""
    mark = "" if on else _GRAPH_OFF
    async with session_factory() as session:
        await session.execute(
            pg_insert(NoticeState)
            .values(category=f"{GRAPH_KEY}{guild_id}", last_identifier=mark)
            .on_conflict_do_update(
                index_elements=["category"],
                set_={
                    "last_identifier": func.btrim(func.concat(mark, " ", _GRAPH_DONE))
                },
            )
        )
        await session.commit()


async def end_graph_week(
    session_factory: SessionFactory, guild_id: int, week: date
) -> bool:
    """이 주를 끝낸 것으로 적는다. 켜져 있고 처음 끝냈으면 True. 함께 불러도 한 번만 True 다."""
    async with session_factory() as session:
        mark = await session.scalar(_end_week(guild_id, week))
        await session.commit()
    return mark == week.isoformat()


def _end_week(guild_id: int, week: date) -> Insert:
    done = week.isoformat()
    off = _GRAPH_MARK.startswith(_GRAPH_OFF)
    return (
        pg_insert(NoticeState)
        .values(category=f"{GRAPH_KEY}{guild_id}", last_identifier=done)
        .on_conflict_do_update(
            index_elements=["category"],
            set_={"last_identifier": case((off, f"{_GRAPH_OFF} {done}"), else_=done)},
            where=_GRAPH_DONE != done,
        )
        .returning(_GRAPH_MARK)
    )


async def owners(
    session_factory: SessionFactory, user_ids: Iterable[int], ocids: Iterable[str]
) -> dict[str, int]:
    """ocid → user_ids 가운데 그 캐릭터의 주인. 저장하지 않았거나 본인이 뺀 캐릭터는 없다."""
    async with session_factory() as session:
        rows = await session.execute(
            select(UserCharacter.ocid, UserCharacter.discord_user_id).where(
                UserCharacter.discord_user_id.in_(list(user_ids)),
                UserCharacter.ocid.in_(list(ocids)),
                UserCharacter.excluded.is_(False),
                NOT_LEFT,
            )
        )
        return {ocid: uid for ocid, uid in rows}


# ── 강화 소식 (#125) ────────────────────────────────────────────────────────

_HISTORY_LIMIT = 8.0  # 한 사람. 하루 한도를 다 쓴 키는 다시 시도하느라 12초까지 간다
_ROLLS_LIMIT = 5.0  # 한 사람. 몇 번 만인지 세려고 앞 기록을 더 받는 시간(#306, 임시값)
_HISTORY_AT_ONCE = 10


@dataclass(frozen=True)
class Switches:
    """한 서버에서 켠 강화 소식."""

    enhance: bool
    destroy: bool

    def allow(self, kind: enhance.FeatKind) -> bool:
        return self.destroy if kind is enhance.FeatKind.DESTROY else self.enhance


async def enhance_switches(
    session_factory: SessionFactory, guild_id: int
) -> dict[int, Switches]:
    """참여자 → 켠 것. 둘 다 끈 사람은 빠진다 — 그 사람의 키는 쓰지 않는다."""
    async with session_factory() as session:
        rows = await session.execute(
            select(
                NewsMember.discord_user_id,
                NewsMember.enhance_news,
                NewsMember.destroy_news,
            ).where(
                NewsMember.guild_id == guild_id,
                NewsMember.discord_user_id.in_(participants(guild_id)),
                NewsMember.enhance_news | NewsMember.destroy_news,
            )
        )
        return {uid: Switches(on, broken) for uid, on, broken in rows}


async def load_marks(
    session_factory: SessionFactory, user_ids: Iterable[int]
) -> dict[int, dict[str, datetime]]:
    """유저 → 이력의 종류 → 마지막으로 본 기록의 시각."""
    async with session_factory() as session:
        rows = await session.scalars(
            select(NewsEnhanceMark).where(
                NewsEnhanceMark.discord_user_id.in_(list(user_ids))
            )
        )
        marks: dict[int, dict[str, datetime]] = {}
        for row in rows:
            marks.setdefault(row.discord_user_id, {})[row.kind] = row.seen_at
        return marks


async def save_marks(
    session_factory: SessionFactory, marks: Mapping[int, Mapping[str, datetime]]
) -> None:
    """표시는 뒤로 가지 않는다. 넥슨에 묻는 사이 키를 삭제한 유저의 것은 적지 않는다."""
    async with session_factory() as session:
        saved = await session.scalars(
            select(UserProfile.discord_user_id)
            .where(UserProfile.discord_user_id.in_(list(marks)))
            .order_by(UserProfile.discord_user_id)
            .with_for_update(read=True)  # 키의 삭제도 프로필부터 잠근다
        )
        rows = [
            {"discord_user_id": uid, "kind": kind, "seen_at": at}
            for uid in saved
            for kind, at in marks[uid].items()
        ]
        if not rows:
            return
        stmt = pg_insert(NewsEnhanceMark).values(rows)
        stmt = stmt.on_conflict_do_update(
            index_elements=["discord_user_id", "kind"],
            set_={
                "seen_at": func.greatest(NewsEnhanceMark.seen_at, stmt.excluded.seen_at)
            },
        )
        await session.execute(stmt)
        await session.commit()


async def prune_marks(
    session_factory: SessionFactory,
    starforce: Collection[int],
    potential: Collection[int],
) -> None:
    """이제 보지 않는 유저의 표시를 지운다. 다시 켜면 첫 확인이라 쉬는 동안의 강화가 쏟아지지 않는다.

    starforce, potential = 그 이력을 계속 볼 유저.
    """
    is_starforce = NewsEnhanceMark.kind == enhance.STAR_SOURCE
    async with session_factory() as session:
        for of_kind, keep in ((is_starforce, starforce), (~is_starforce, potential)):
            await session.execute(
                delete(NewsEnhanceMark).where(
                    of_kind, NewsEnhanceMark.discord_user_id.not_in(list(keep))
                )
            )
        await session.commit()


async def _ask_each[T](
    deps: Deps,
    user_ids: Iterable[int],
    what: str,
    ask: Callable[[HistoryTarget], Awaitable[T]],
) -> list[tuple[HistoryTarget, T]]:
    """유저마다 개인 키로 넥슨에 묻는다. 못 받은 유저는 빠진다."""
    targets = await get_users_history_targets(deps.session_factory, list(user_ids))
    with_key = [t for t in targets if t.api_key_encrypted is not None]
    return await _ask_all(with_key, what, ask, _HISTORY_LIMIT)


async def _ask_all[T](
    targets: Iterable[HistoryTarget],
    what: str,
    ask: Callable[[HistoryTarget], Awaitable[T]],
    limit: float,
) -> list[tuple[HistoryTarget, T]]:
    """함께 묻는다. 한 사람에 limit 초를 넘거나 오류가 나면 그 사람만 빠진다."""
    slots = asyncio.Semaphore(_HISTORY_AT_ONCE)

    async def one(target: HistoryTarget) -> list[tuple[HistoryTarget, T]]:
        try:
            async with slots, asyncio.timeout(limit):
                return [(target, await ask(target))]
        except Exception as exc:  # 한 사람의 오류가 모두의 소식을 막지 않는다
            # 오류의 원문은 적지 않는다 — 키나 이력의 식별자가 들어 있을 수 있다
            nexon = isinstance(exc, NexonAPIError)
            reason = exc.code if nexon else type(exc).__name__
            log.warning(
                "%s 조회 실패 (user=%s): %s", what, target.discord_user_id, reason
            )
            return []

    return [pair for got in await asyncio.gather(*map(one, targets)) for pair in got]


async def fetch_feats(
    deps: Deps, users: Mapping[int, bool], now: datetime
) -> tuple[
    dict[int, list[tuple[Target, enhance.Feat]]],
    dict[int, list[enhance.Success] | None],
]:
    """유저 → 지난 확인 뒤의 (캐릭터, 강화 소식), 유저 → 어제와 오늘의 20성 이상 성공. users = 유저 → 큐브와 재설정도 볼지.

    성공 기록은 하나뿐 문장(#294)만 쓰고 저장하지 않는다. 이력을 받지 못한 유저는 None 이다.

    서버와 상관없이 유저마다 한 번만 조회한다. 못 받은 유저는 표시가 그대로라 다음 확인에서 잡힌다.
    발송이 실패해도 같은 강화를 되풀이하지 않도록 표시를 먼저 저장한다.
    """
    if not users:
        return {}, {}
    sf = deps.session_factory
    marks = await load_marks(sf, users)

    async def look(target: HistoryTarget) -> enhance.Records:
        potential = users[target.discord_user_id]
        return await _history(deps, target, now, potential=potential)

    found: dict[int, list[enhance.Feat]] = {}
    seen: dict[int, dict[str, datetime]] = {}
    stars: dict[int, list[enhance.Success] | None] = dict.fromkeys(users)
    asked = await _ask_each(deps, users, "강화 이력", look)
    for target, records in asked:
        uid = target.discord_user_id
        found[uid], seen[uid] = enhance.pick(records, marks.get(uid, {}), now)
        stars[uid] = enhance.successes(records[enhance.STAR_SOURCE])
    await save_marks(sf, seen)

    result: dict[int, list[tuple[Target, enhance.Feat]]] = {}
    for uid, feats in found.items():
        if not feats:
            continue
        # 저장하지 않았거나 본인이 뺀 캐릭터는 소식에 나오지 않는다
        mine = {t.nickname: t for t in await get_my_character_targets(sf, uid)}
        result[uid] = [(mine[f.character], f) for f in feats if f.character in mine]
    await _count_rolls(deps, asked, result, now)
    return result, stars


async def _count_rolls(
    deps: Deps,
    asked: Sequence[tuple[HistoryTarget, enhance.Records]],
    news: Mapping[int, list[tuple[Target, enhance.Feat]]],
    now: datetime,
) -> None:
    """news 의 레전드리에 몇 번 만인지를 채운다(#306). 못 세면 그대로 둔다.

    어제와 오늘에서 유니크가 된 기록을 못 찾았을 때만 하루씩 더 받는다. 그 사이 키를 바꿔도 다른 계정의 기록이
    섞이지 않게 처음 물은 키로 받는다.
    """
    fetched = {t.discord_user_id: records for t, records in asked}

    async def count(target: HistoryTarget) -> None:
        feats = news[target.discord_user_id]
        records = fetched[target.discord_user_id]
        rows = [r for source in enhance.ROLLED for r in records.get(source, ())]
        left = [i for i, (_, feat) in enumerate(feats) if feat.record]
        for day in (*enhance.earlier(now), None):
            counted = {i: rolls.count(feats[i][1].record, rows) for i in left}
            left = [i for i, c in counted.items() if day and c and not c.started]
            for i in counted.keys() - set(left):
                character, feat = feats[i]
                feats[i] = character, replace(feat, rolls=counted[i])
            if not left:
                return
            for got in await fetch_potential_records(deps, target, [day], now=now):
                rows += got

    legends = [
        t
        for t, _ in asked
        if any(feat.record for _, feat in news.get(t.discord_user_id, ()))
    ]
    await _ask_all(legends, "레전드리의 앞 기록", count, _ROLLS_LIMIT)


async def _history(
    deps: Deps, target: HistoryTarget, now: datetime, *, potential: bool
) -> enhance.Records:
    """어제와 오늘의 강화 이력. 이보다 앞의 기록은 `_count_rolls` 만 받는다."""
    days = enhance.dates(now)
    stars = await fetch_starforce_records(deps, target, days, now=now)
    if not potential:
        return dict(zip(enhance.SOURCES, [stars], strict=False))
    rolled = await fetch_potential_records(deps, target, days, now=now)
    return dict(zip(enhance.SOURCES, [stars, *rolled], strict=True))


# ── 메이플 업적 (#309) ──────────────────────────────────────────────────────


async def achievement_members(
    session_factory: SessionFactory, guild_id: int
) -> dict[int, bool]:
    """이 서버의 참여자 → 업적 소식을 켰는지. 다른 사람의 키로는 업적을 묻지 않는다."""
    async with session_factory() as session:
        rows = await session.execute(
            select(NewsMember.discord_user_id, NewsMember.achievement_news).where(
                NewsMember.guild_id == guild_id,
                NewsMember.discord_user_id.in_(participants(guild_id)),
            )
        )
        return {uid: on for uid, on in rows}


async def load_achievements(
    session_factory: SessionFactory, user_ids: Iterable[int]
) -> dict[int, game_achievements.Saved]:
    async with session_factory() as session:
        rows = await session.scalars(
            select(NewsGameAchievement).where(
                NewsGameAchievement.discord_user_id.in_(list(user_ids))
            )
        )
        return {
            row.discord_user_id: game_achievements.Saved(
                row.accounts, row.states, row.checked_at
            )
            for row in rows
        }


async def save_achievements(
    session_factory: SessionFactory,
    target: HistoryTarget,
    saved: game_achievements.Saved,
    now: datetime,
) -> bool:
    """이룬 업적을 적는다. 묻는 사이 키를 바꾸거나 지웠으면 다른 계정의 것이라 적지 않고 False."""
    uid = target.discord_user_id
    values = {
        "accounts": saved.accounts,
        "states": dict(saved.states),
        "checked_at": now,
    }
    async with session_factory() as session:
        # 키의 등록과 삭제도 프로필부터 잠근다. 그 뒤에 이전 계정의 행이 남지 않는다
        key = await session.scalar(
            select(UserProfile.api_key_encrypted)
            .where(UserProfile.discord_user_id == uid)
            .with_for_update()
        )
        if key != target.api_key_encrypted:
            return False
        await session.execute(
            pg_insert(NewsGameAchievement)
            .values(discord_user_id=uid, **values)
            .on_conflict_do_update(index_elements=["discord_user_id"], set_=values)
        )
        await session.commit()
    return True


async def prune_achievements(
    session_factory: SessionFactory, keep: Collection[int]
) -> None:
    """이제 보지 않는 유저의 업적을 지운다. 다시 켜면 첫 확인이라 쉬는 동안의 업적이 쏟아지지 않는다."""
    async with session_factory() as session:
        await session.execute(
            delete(NewsGameAchievement).where(
                NewsGameAchievement.discord_user_id.not_in(list(keep))
            )
        )
        await session.commit()


async def fetch_achievements(
    deps: Deps, user_ids: Collection[int], now: datetime
) -> dict[int, list[game_achievements.Achievement]]:
    """유저 → 지난 확인 뒤에 새로 이룬 메이플 업적. 새로 이룬 것이 없는 유저는 빠진다.

    서버와 상관없이 유저마다 한 번만 묻는다. 못 받은 유저의 기준은 그대로라 다음 확인에서 잡힌다.
    발송이 실패해도 되풀이하지 않도록 먼저 저장한다.
    """
    if not user_ids:
        return {}
    sf = deps.session_factory

    async def ask(target: HistoryTarget) -> dict:
        key = target.api_key_encrypted
        async with watch(sf, target.discord_user_id, key):
            return await deps.nexon.user_achievement(deps.cipher.decrypt(key))

    before = await load_achievements(sf, user_ids)
    found: dict[int, list[game_achievements.Achievement]] = {}
    for target, data in await _ask_each(deps, user_ids, "메이플 업적", ask):
        uid = target.discord_user_id
        seen = game_achievements.compare(
            before.get(uid, game_achievements.Saved()), data
        )
        if seen is None:
            continue
        new, saved = seen
        if await save_achievements(sf, target, saved, now) and new:
            found[uid] = new
    return found


async def picture_url(deps: Deps, ocid: str) -> str | None:
    """캐릭터 그림의 주소. 받지 못하면 None."""
    try:
        return (await deps.nexon.character_basic(ocid)).get("character_image")
    except NexonAPIError:
        return None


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
                cipher=deps.cipher,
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
                cipher=deps.cipher,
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
        by_day.setdefault(day, {})[ocid] = progress(level, rate or 0)
    winner_led = [
        day
        for day, values in by_day.items()
        if len(values) == 2 and values[winner] > values[loser]
    ]
    return (today - max(winner_led)).days if winner_led else None
