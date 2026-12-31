"""썬데이 알림 비즈니스 로직 (전달-무관: 순수 + DB). discord/apscheduler 타입에 의존하지 않는다.

순수: 제목 매칭(`match_sunday`)·주차 식별자(`current_week_id`)·기간 포맷(`format_period`)·
이벤트 선별(`select_sunday_events`). DB: 주차 dedup 마커(notice_state) 읽기/쓰기, 알림 채널
조회, 채널 토글 upsert. 작업지시서(docs/sunday-work-order.md) §2 빌드 단위 #2.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime

import httpx
from sqlalchemy import (
    BigInteger,
    ColumnElement,
    delete,
    exists,
    literal,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql import func

from ..nexon.client import KST, NexonClient
from ..nexon.errors import NexonAPIError
from ..scheduler.models import UserSchedulerSubscription
from .models import (
    APART_KEY,
    ChannelSettings,
    NoticeState,
    UserDmBlock,
    UserNotification,
)

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]

# notice_state 의 썬데이 dedup 마커가 사는 카테고리 키(design §5④).
SUNDAY_CATEGORY = "sunday"

# 개인 DM 구독 종류(user_notification.kind, ADR-0017 결정 5).
KIND_NOTICE = "notice"
KIND_SUNDAY = "sunday"

# 상세 본문(contents) HTML 에서 첫 <img src> 추출 — 단·쌍따옴표 모두 허용.
# 태그 밖(`<`)으로 넘어가지 않게 해 긴 본문에서도 한 번만 훑는다.
_IMG_SRC_RE = re.compile(r'<img[^<>]+src=["\']([^"\'<>]+)["\']', re.IGNORECASE)


@dataclass(frozen=True)
class SundayEvent:
    """발송 대상 이벤트 1건(전달 계층이 임베드로 렌더).

    thumbnail_url=목록의 작은 썸네일, detail_image_url=상세 본문의 큰 배너(둘 다 없을 수 있음).
    """

    title: str
    url: str
    thumbnail_url: str | None
    period_text: str
    detail_image_url: str | None = None


# ── 순수 함수 (단위테스트 대상) ────────────────────────────────────────────


def match_sunday(title: str | None) -> bool:
    """제목이 썬데이 이벤트인지(공백 무시 부분일치, 작업지시서 Q2).

    "썬데이 메이플"·"썬데이메이플" 등 공백 변형을 모두 흡수하기 위해 공백 제거 후 부분일치한다.
    어느 주의 것인지는 `select_sunday_events` 가 본다.
    """
    if not title or not isinstance(title, str):
        return False
    return "썬데이메이플" in title.replace(" ", "")


def current_week_id(now_kst: datetime) -> str:
    """이번 주 dedup 식별자 `"YYYY-Www"` (ISO 연-주차, KST 기준).

    naive datetime 은 KST 로 간주, tz-aware 는 KST 로 변환 후 ISO 주차를 뽑는다.
    연말/연초 경계에서 ISO 연도가 달력 연도와 다를 수 있어 `isocalendar().year` 를 쓴다.
    """
    kst = now_kst if now_kst.tzinfo is None else now_kst.astimezone(KST)
    iso = kst.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _parse_kst(value: str | None) -> datetime | None:
    """ISO 문자열(`...+09:00` / `...Z` / 초·밀리초 유무 혼재)을 KST datetime 으로. 실패 시 None."""
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        return (dt if dt.tzinfo else dt.replace(tzinfo=KST)).astimezone(KST)
    except (TypeError, ValueError, OverflowError):  # 9999-12-31T23:59Z 는 넘친다
        return None


def format_period(start_iso: str | None, end_iso: str | None) -> str:
    """이벤트 기간 표시 `"YYYY-MM-DD HH:MM ~ YYYY-MM-DD HH:MM"` (KST). 파싱 실패는 우아하게 폴백."""
    start = _parse_kst(start_iso)
    end = _parse_kst(end_iso)
    if start is None and end is None:
        return "기간 미정"
    if start is None:
        return f"~ {end:%Y-%m-%d %H:%M}"
    if end is None:
        return f"{start:%Y-%m-%d %H:%M} ~"
    return f"{start:%Y-%m-%d %H:%M} ~ {end:%Y-%m-%d %H:%M}"


def nexon_url(url: object) -> str | None:
    """넥슨(`nexon.com` 과 그 아래)의 주소면 그대로, 아니면 None. 알림의 링크와 그림에 쓴다."""
    # 보통의 넥슨 주소에 없는 글자가 든 것은 쓰지 않는다
    if not isinstance(url, str) or re.search(r"[\\@\s\x00-\x1f\x7f]", url):
        return None
    try:
        parsed = httpx.URL(url)
        ours = f".{parsed.host}".endswith(".nexon.com")
    except (httpx.InvalidURL, ValueError):  # 호스트를 읽다가 나는 오류는 ValueError 다
        return None
    return url if ours and parsed.scheme in ("http", "https") else None


def extract_content_image(contents: str | None) -> str | None:
    """상세 본문 HTML 에서 첫 절대(http/https) 이미지 URL. 없으면 None. 순수 — 단위테스트 대상."""
    if not contents or not isinstance(contents, str):
        return None
    for match in _IMG_SRC_RE.finditer(contents):
        url = match.group(1).strip()
        if url.lower().startswith(("http://", "https://")):
            return url
    return None


async def _detail_image_url(nexon: NexonClient, notice_id: object) -> str | None:
    """이벤트 상세를 페치해 본문 배너 이미지 URL 추출. 상세 페치 실패는 비치명(배너만 생략).

    배너는 보조 정보라, 상세 호출이 실패해도 이벤트 자체는 썸네일로 발송한다(목록 페치 실패와 구분).
    """
    if not isinstance(notice_id, int):
        return None
    try:
        detail = await nexon.notice_event_detail(notice_id)
    except NexonAPIError as exc:
        log.warning("썬데이 상세 페치 실패 (notice_id=%s): %s", notice_id, exc)
        return None
    return extract_content_image(detail.get("contents"))


async def select_sunday_events(nexon: NexonClient, now: datetime) -> list[SundayEvent]:
    """이벤트를 페치해 이번 주(KST 월~일)에 시작하는 썬데이만 선별(없으면 빈 리스트).

    목록에는 지난주 것과 아직 시작하지 않은 것도 있다. 시작일을 읽을 수 없는 것은 고르지 않는다.
    매칭된 항목은 상세를 1회 더 호출해 본문 배너 이미지 URL 까지 채운다(상세 실패는 비치명).
    목록 페치 실패는 NexonAPIError 로 그대로 전파(잡 본체가 잡아 error_log 적재).
    """
    events = await nexon.notice_event()
    selected: list[SundayEvent] = []
    for event in events:
        title = event.get("title")
        if not match_sunday(title):
            continue
        start = _parse_kst(event.get("date_event_start"))
        if start is None:
            log.warning("썬데이의 시작일을 읽을 수 없어 고르지 않음")
            continue
        if current_week_id(start) != current_week_id(now):
            continue
        selected.append(
            SundayEvent(
                title=title or "",
                url=event.get("url") or "",
                thumbnail_url=event.get("thumbnail_url"),
                period_text=format_period(
                    event.get("date_event_start"), event.get("date_event_end")
                ),
                detail_image_url=await _detail_image_url(nexon, event.get("notice_id")),
            )
        )
    return selected


# ── DB (전달-무관) ────────────────────────────────────────────────────────


async def already_sent_this_week(
    session_factory: async_sessionmaker[AsyncSession], week_id: str
) -> bool:
    """이번 주 썬데이가 이미 발송됐는지(notice_state 마커 == week_id)."""
    async with session_factory() as session:
        row = await session.get(NoticeState, SUNDAY_CATEGORY)
    return row is not None and row.last_identifier == week_id


async def mark_week_sent(
    session_factory: async_sessionmaker[AsyncSession], week_id: str
) -> None:
    """이번 주를 발송 완료로 마킹(notice_state upsert)."""
    async with session_factory() as session:
        stmt = (
            pg_insert(NoticeState)
            .values(category=SUNDAY_CATEGORY, last_identifier=week_id)
            .on_conflict_do_update(
                index_elements=["category"],
                set_={"last_identifier": week_id, "updated_at": func.now()},
            )
        )
        await session.execute(stmt)
        await session.commit()


async def enabled_sunday_channels(
    session_factory: async_sessionmaker[AsyncSession],
) -> list[tuple[int, int]]:
    """썬데이 알림이 켜진 (guild_id, channel_id) 목록(알림은 채널 단위, design §2)."""
    async with session_factory() as session:
        stmt = select(ChannelSettings.guild_id, ChannelSettings.channel_id).where(
            ChannelSettings.sunday_alert.is_(True)
        )
        rows = (await session.execute(stmt)).all()
    return [(row.guild_id, row.channel_id) for row in rows]


async def set_sunday_alert(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    guild_id: int,
    channel_id: int,
    enabled: bool,
) -> None:
    """채널의 썬데이 알림 토글 upsert. `sunday_alert` 만 set 해 `notice_alert` 는 보존(Q5)."""
    async with session_factory() as session:
        stmt = (
            pg_insert(ChannelSettings)
            .values(guild_id=guild_id, channel_id=channel_id, sunday_alert=enabled)
            .on_conflict_do_update(
                index_elements=["guild_id", "channel_id"],
                set_={"sunday_alert": enabled},
            )
        )
        await session.execute(stmt)
        await session.commit()


_CHANNEL_ALERTS = {
    KIND_NOTICE: ChannelSettings.notice_alert,
    KIND_SUNDAY: ChannelSettings.sunday_alert,
}


async def alert_channels(
    session_factory: async_sessionmaker[AsyncSession], guild_id: int, kind: str
) -> list[int]:
    """이 서버에서 그 알림(`KIND_*`)을 켠 채널. 옛 설정이면 여러 곳일 수 있다."""
    async with session_factory() as session:
        rows = await session.scalars(
            select(ChannelSettings.channel_id)
            .where(
                ChannelSettings.guild_id == guild_id, _CHANNEL_ALERTS[kind].is_(True)
            )
            .order_by(ChannelSettings.channel_id)
        )
        return list(rows)


async def set_alert_channel(
    session_factory: async_sessionmaker[AsyncSession],
    guild_id: int,
    kind: str,
    channel_id: int | None,
) -> None:
    """그 알림을 이 채널 한 곳에만 켠다. None 이면 끈다. 다른 알림의 값은 그대로다(ADR-0034 결정 15)."""
    alert = _CHANNEL_ALERTS[kind].key
    async with session_factory() as session:
        await session.execute(
            update(ChannelSettings)
            .where(ChannelSettings.guild_id == guild_id)
            .values({alert: False})
        )
        if channel_id is not None:
            await session.execute(
                pg_insert(ChannelSettings)
                .values(guild_id=guild_id, channel_id=channel_id, **{alert: True})
                .on_conflict_do_update(
                    index_elements=["guild_id", "channel_id"], set_={alert: True}
                )
            )
        await session.commit()


# ── 개인 DM 구독 (user_notification, ADR-0017·0035) ─────────────────────────


async def subscribe_dm(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    kind: str,
) -> None:
    """개인 DM 구독 켜기 — 행 삽입(이미 있으면 no-op). 멱등(중복 켜기 무해)."""
    async with session_factory() as session:
        stmt = (
            pg_insert(UserNotification)
            .values(discord_user_id=discord_user_id, kind=kind)
            .on_conflict_do_nothing()
        )
        await session.execute(stmt)
        await session.commit()


async def unsubscribe_dm(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    kind: str,
) -> bool:
    """개인 DM 구독 끄기 — delete. 실제로 지운 행이 있으면 True(미구독 끄기는 False → 안내 분기)."""
    async with session_factory() as session:
        result = await session.execute(
            delete(UserNotification).where(
                UserNotification.discord_user_id == discord_user_id,
                UserNotification.kind == kind,
            )
        )
        await session.commit()
    return (result.rowcount or 0) > 0


async def dm_kinds(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> set[str]:
    """이 유저가 켠 개인 DM 알림의 kind."""
    async with session_factory() as session:
        rows = await session.scalars(
            select(UserNotification.kind).where(
                UserNotification.discord_user_id == discord_user_id
            )
        )
        return set(rows)


async def dm_subscriber_users(
    session_factory: async_sessionmaker[AsyncSession], kind: str
) -> list[int]:
    """그 kind 를 켠 유저. 유저에 하나라 여러 서버에 있어도 한 번만 보낸다(결정 6). DM 이 막힌 사람은 뺀다."""
    async with session_factory() as session:
        rows = await session.execute(
            select(UserNotification.discord_user_id).where(
                UserNotification.kind == kind,
                UserNotification.discord_user_id.not_in(
                    select(UserDmBlock.discord_user_id)
                ),
            )
        )
        return list(rows.scalars())


# ── DM 이 막힌 유저 (user_dm_block, #131) ───────────────────────────────────


def _wants_alerts(discord_user_id: int) -> ColumnElement[bool]:
    """켜 둔 정기 알림이 하나라도 있는지."""
    return exists().where(
        UserNotification.discord_user_id == discord_user_id
    ) | exists().where(
        UserSchedulerSubscription.discord_user_id == discord_user_id,
        UserSchedulerSubscription.enabled.is_(True),
    )


async def lock_marks(session: AsyncSession, discord_user_id: int) -> None:
    """이 유저의 못 보냄 표시를 적는 일과 키 삭제를 한 번에 하나만 하게 한다. 커밋하면 풀린다 (#348).

    트랜잭션에서 가장 먼저 부른다. 다른 행을 잠근 뒤에 부르면 교착이 날 수 있다.
    """
    user = literal(discord_user_id, BigInteger)
    await session.execute(select(func.pg_advisory_xact_lock(user)))


async def block_dm(session_factory: SessionFactory, discord_user_id: int) -> None:
    """정기 알림을 멈춘다. 이미 멈췄으면 처음 시각이 남는다.

    켜 둔 알림이 없으면 적지 않는다 — 보내는 사이 키를 삭제한 사람의 ID 가 다시 생기지 않는다.
    """
    who = select(literal(discord_user_id, BigInteger)).where(
        _wants_alerts(discord_user_id)
    )
    async with session_factory() as session:
        await lock_marks(session, discord_user_id)
        await session.execute(
            pg_insert(UserDmBlock)
            .from_select(["discord_user_id"], who)
            .on_conflict_do_nothing()
        )
        await session.commit()


async def unblock_dm(session_factory: SessionFactory, discord_user_id: int) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(UserDmBlock).where(UserDmBlock.discord_user_id == discord_user_id)
        )
        await session.commit()


async def dm_stopped(session_factory: SessionFactory, discord_user_id: int) -> bool:
    """켜 둔 알림이 있는데 DM 이 막혀 멈춰 있는지. 모두 껐으면 알릴 것이 없다."""
    async with session_factory() as session:
        return bool(
            await session.scalar(
                select(
                    exists().where(UserDmBlock.discord_user_id == discord_user_id)
                    & _wants_alerts(discord_user_id)
                )
            )
        )


# ── 함께 있는 서버가 없어 알림을 못 받은 유저 (notice_state 의 `apart:`, #283) ──────
#
# 멈춤이 아니다. 대상 조회에서 빠지지 않고 다음 회차에도 보내 본다.


async def mark_apart(session_factory: SessionFactory, discord_user_id: int) -> None:
    """정기 알림을 못 보냈다고 적는다. 켜 둔 알림이 없으면 `block_dm` 처럼 적지 않는다."""
    who = select(literal(f"{APART_KEY}{discord_user_id}")).where(
        _wants_alerts(discord_user_id)
    )
    async with session_factory() as session:
        await lock_marks(session, discord_user_id)
        await session.execute(
            pg_insert(NoticeState)
            .from_select(["category"], who)
            .on_conflict_do_update(
                index_elements=["category"], set_={"updated_at": func.now()}
            )
        )
        await session.commit()


async def clear_apart(session_factory: SessionFactory, discord_user_id: int) -> None:
    async with session_factory() as session:
        await session.execute(
            delete(NoticeState).where(
                NoticeState.category == f"{APART_KEY}{discord_user_id}"
            )
        )
        await session.commit()


async def was_apart(session_factory: SessionFactory, discord_user_id: int) -> bool:
    """켜 둔 알림이 있는데 마지막 정기 알림을 `mark_apart` 로 적었는지."""
    async with session_factory() as session:
        return bool(
            await session.scalar(
                select(
                    exists().where(
                        NoticeState.category == f"{APART_KEY}{discord_user_id}"
                    )
                    & _wants_alerts(discord_user_id)
                )
            )
        )
