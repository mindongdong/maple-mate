"""사용 지표 세기와 읽기 (#133).

항목은 `Item` 의 고정 목록만 받는다 — 이름에 유저나 서버의 ID 가 섞여 들어갈 길이 없다. 디스코드에 답한 뒤에
세고, 세다가 난 오류는 삼킨다. 밖으로 보내지 않는다. 운영자가 `GET /usage` 로 읽는다.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping
from datetime import date, datetime, timedelta
from enum import StrEnum

import discord
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..bot.scope import in_uninvited_guild
from ..compare import ids
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration.models import UserProfile
from .models import UsageMetric

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]


class Item(StrEnum):
    GUILDS = "guilds"  # 봇이 있는 서버 수. 하루 한 번 적는 값
    REGISTERED = "registered"  # 쓸 수 있는 키가 있는 유저 수. 하루 한 번 적는 값
    GUILD_JOIN = "guild_join"
    GUILD_LEAVE = "guild_leave"
    COMPARE = "compare"  # `/비교` 실행
    COMPARE_CARD = "compare_card"  # 채널에 올라간 비교 카드
    FOLLOW_PRESS = "follow_press"  # 남이 연 비교 카드의 버튼을 누름
    FOLLOWED_CARD = "followed_card"  # 남이 한 번이라도 누른 비교 카드
    ITEM_VIEW = "item_view"  # 그려서 보여 준 아이템 화면. 본인만 보는 것도 센다
    GRAPH_VIEW = "graph_view"  # 그려서 보여 준 경험치 그래프. 주간 글은 세지 않는다
    NEWS_SENT = "news_sent"  # 채널에 올린 소식 메시지
    NEWS_REACTION = "news_reaction"  # 소식 메시지의 버튼을 누름
    ITEM_NEWS = "item_news"  # 소식과 자랑 카드의 `내 것과 비교` 를 누름
    BRAG = "brag"  # 채널에 올라간 자랑 카드
    PLAN_NEW = "plan_new"  # 만든 일정
    PLAN_JOIN = "plan_join"  # `같이 가기` 로 들어간 횟수
    SHARE_COMPARE = "share_compare"  # 비교 카드로 만든 공유 링크
    SHARE_BRAG = "share_brag"  # 자랑으로 만든 공유 링크
    SHARE_CLOSED = "share_closed"  # 만든 사람이 지운 공유 링크


_LEVELS = (Item.GUILDS, Item.REGISTERED)  # 더하면 뜻이 없는 값

_COMPARE_SCREENS = (
    *("compare", "rank", "graph", "pair", "item", "info", "gear", "invite", "share"),
)
_NEWS_PREFIX = "mm:news:"  # `축하하기` 와 옛 소식의 버튼
_GEAR_PREFIX = "mm:gear:"
_SETTINGS_ID = "mm:me:home"  # 새 소식에는 `비교하기` 와 이 버튼이 붙는다
_WELCOME_PREFIX = "mm:server:"  # 환영 메시지에도 `내 설정` 이 있지만 소식이 아니다

# 남이 누른 카드의 메시지 ID. 같은 카드를 한 번만 세려고 최근 것만 메모리에 둔다 — 서버를 알 수 있는 값이라
# 저장하지 않는다. 재시작하면 잊어 드물게 두 번 센다.
_KEEP_CARDS = 2000
_followed: dict[int, None] = {}


# ── 저장 ────────────────────────────────────────────────────────────────────


async def count(session_factory: SessionFactory, item: Item, n: int = 1) -> None:
    """오늘의 횟수에 n 을 더한다."""
    added = UsageMetric.count + n
    await _write(session_factory, item, n, added)


async def put(session_factory: SessionFactory, item: Item, value: int) -> None:
    """오늘의 값을 적는다. 다시 적으면 덮어쓴다."""
    await _write(session_factory, item, value, value)


async def _write(session_factory: SessionFactory, item: Item, first: int, then) -> None:
    """오늘 행이 없으면 first, 있으면 then."""
    item = Item(item)  # 목록 밖의 이름은 오류다
    today = datetime.now(KST).date()
    try:
        async with session_factory() as session:
            await session.execute(
                pg_insert(UsageMetric)
                .values(day=today, item=item.value, count=first)
                .on_conflict_do_update(
                    index_elements=["day", "item"], set_={"count": then}
                )
            )
            await session.commit()
    except Exception as exc:  # 세지 못해도 부른 쪽의 일은 그대로다
        log.warning("사용 지표를 적지 못함 (%s): %s", item.value, type(exc).__name__)


# ── 버튼 ────────────────────────────────────────────────────────────────────


def press_kind(
    custom_id: str, presser: int, opener: int | None, beside: Collection[str] = ()
) -> Item | None:
    """서버 채널의 공개 메시지에서 누른 버튼이 어느 항목인지. 세지 않으면 None. 순수.

    opener = 그 메시지를 연 사람. 봇이 먼저 올린 메시지면 None. beside = 같은 메시지의 버튼과 메뉴.
    """
    screen, _ = ids.split(custom_id) or ("", [])
    on_compare = screen in _COMPARE_SCREENS
    # 자랑 카드의 버튼. 비교 카드의 이어 누름 비율(`follow_ratio`)에 넣지 않는다
    if screen == "gear" and opener is not None:
        return Item.ITEM_NEWS
    if opener is not None:
        return Item.FOLLOW_PRESS if on_compare and opener != presser else None
    if custom_id == _SETTINGS_ID:
        welcome = any(other.startswith(_WELCOME_PREFIX) for other in beside)
        return None if welcome else Item.NEWS_REACTION
    if on_compare or custom_id.startswith(_NEWS_PREFIX):
        return Item.NEWS_REACTION
    return None


async def pressed(
    deps: Deps, interaction: discord.Interaction, custom_id: str | None
) -> None:
    """누른 버튼을 센다. 답을 다 한 뒤에 부른다. custom_id = 새 버튼으로 바꿔 읽기 전의 값."""
    try:
        kind = _kind_of(interaction, custom_id)
    except Exception as exc:
        log.warning("누른 버튼을 세지 못함: %s", type(exc).__name__)
        return
    if kind is None:
        return
    await count(deps.session_factory, kind)
    if kind is Item.FOLLOW_PRESS and _is_first(interaction.message.id):
        await count(deps.session_factory, Item.FOLLOWED_CARD)
    if kind is Item.NEWS_REACTION and custom_id.startswith(_GEAR_PREFIX):
        await count(deps.session_factory, Item.ITEM_NEWS)


def _kind_of(interaction: discord.Interaction, custom_id: str | None) -> Item | None:
    message = interaction.message
    if (
        not custom_id
        or message is None
        or interaction.guild_id is None
        or in_uninvited_guild(interaction)
        or message.flags.ephemeral
    ):
        return None
    opened = message.interaction_metadata
    opener = None if opened is None else opened.user.id
    beside = ()
    if custom_id == _SETTINGS_ID:
        parts = [part for row in message.components for part in row.children]
        beside = [part.custom_id for part in parts if part.custom_id]
    return press_kind(custom_id, interaction.user.id, opener, beside)


def _is_first(message_id: int) -> bool:
    """이 카드를 남이 누른 것이 처음인지."""
    if message_id in _followed:
        return False
    _followed[message_id] = None
    if len(_followed) > _KEEP_CARDS:
        del _followed[next(iter(_followed))]
    return True


# ── 하루 한 번 적는 값 ──────────────────────────────────────────────────────


async def daily(bot: discord.Client, deps: Deps) -> None:
    """서버 수와 등록자 수를 적는다. 디스코드에 붙어 있지 않으면 서버 수를 모른다."""
    sf = deps.session_factory
    try:
        async with sf() as session:
            registered = await session.scalar(
                select(func.count())
                .select_from(UserProfile)
                .where(
                    UserProfile.api_key_encrypted.is_not(None),
                    UserProfile.key_invalid_at.is_(None),
                )
            )
        guilds = len(bot.guilds) if bot.is_ready() else None
    except Exception as exc:
        log.warning("하루 지표를 세지 못함: %s", type(exc).__name__)
        return
    await put(sf, Item.REGISTERED, registered)
    if guilds is not None:
        await put(sf, Item.GUILDS, guilds)


# ── 보기 ────────────────────────────────────────────────────────────────────


def follow_ratio(total: Mapping[str, int]) -> float | None:
    """비교 카드 하나를 남이 이어서 누른 비율(판단 지표). 올라간 카드가 없으면 None. 순수."""
    cards = total.get(Item.COMPARE_CARD, 0)
    return round(total.get(Item.FOLLOWED_CARD, 0) / cards, 3) if cards else None


async def report(session_factory: SessionFactory, days: int) -> dict:
    """오늘을 끝으로 days 일의 날짜별 횟수, 기간의 합, 이어 누른 비율."""
    today = datetime.now(KST).date()
    since = today - timedelta(days=days - 1)
    async with session_factory() as session:
        rows = await session.execute(
            select(UsageMetric.day, UsageMetric.item, UsageMetric.count)
            .where(UsageMetric.day >= since)
            .order_by(UsageMetric.day)
        )
        by_day: dict[date, dict[str, int]] = {}
        total = {item.value: 0 for item in Item if item not in _LEVELS}
        for day, item, n in rows:
            by_day.setdefault(day, {})[item] = n
            if item in total:
                total[item] += n
    return {
        "since": since.isoformat(),
        "until": today.isoformat(),
        "follow_ratio": follow_ratio(total),
        "total": total,
        "days": {day.isoformat(): counts for day, counts in by_day.items()},
    }
