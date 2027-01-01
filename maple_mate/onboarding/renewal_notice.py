"""리뉴얼 전부터 메이트를 쓰던 서버에 바뀐 점과 `참여하기` 를 한 번 알린다 (#275).

`RENEWAL_NOTICE=1` 일 때만 올린다. 표시는 `notice_state` 의 한 줄이다. 봇이 처음 켜질 때 넣고, 올리기 직전에
닫는다. 그래서 다시 켜거나 두 봇이 함께 떠도 두 번 가지 않는다. 올리는 도중 꺼지면 남은 서버에는 가지 않는다.
0.2.0 베타 동안은 꺼 두고 1.0.0 을 낸 뒤 켠다(#364). 한 번만 쓰는 코드라 원래 표를 지울 때(2027-01-24 뒤) 함께 지운다.
`told` 와 서버마다의 표시(`COUNTED_KEY`)는 남긴다. 안내를 읽지 못한 서버는 그 뒤에도 끈 사람에게 묻지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import discord
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .. import switches
from ..bot import texts
from ..bot.embeds import make_embed
from ..dependencies import Deps
from ..news import service as news
from ..news.models import COUNTED_KEY, NEWS_OFF_KEY
from ..news.service import Place, SessionFactory
from ..nexon.client import KST
from ..notification.models import NoticeState
from ..settings.server import missing_permissions, news_select
from .start import settings_button, start_button
from .welcome import TUTORIAL_URL

log = logging.getLogger(__name__)

_KEY = "renewal_notice"  # notice_state 의 행. updated_at = 처음 켜진 시각
_SENT, _CLOSED = "sent", "closed"
HOLD = 3600.0  # 켜진 뒤 기다리는 초. 되돌릴지 정하고 `/비교` 가 명령 목록에 퍼지는 시간이다
HOURS = range(10, 22)
KEEP = timedelta(days=30)  # 베타부터 센다. 1.0.0 이 밀려도 나가고 너무 늦으면 막는다
PACE = 1.0  # 서버 사이에 쉬는 초
_NEEDED = ("view_channel", "send_messages", "embed_links")
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다

_Targets = list[tuple[discord.Guild, list[tuple[Place, int]]]]


@dataclass
class _Process:
    """이번에 켜진 봇이 기억하는 것."""

    started: float | None = None
    counted: bool = False  # 올릴 서버 수를 로그에 남겼는지
    closed: bool = False  # 행이 닫혔다. DB 도 읽지 않는다


_here = _Process()


# ── 표시 ────────────────────────────────────────────────────────────────────


async def _opened(session_factory: SessionFactory) -> datetime | None:
    """리뉴얼(0.2.0 베타)이 처음 켜진 시각. 행이 없으면 지금 넣는다. 이미 닫혔으면 None."""
    async with session_factory() as session:
        await session.execute(
            pg_insert(NoticeState).values(category=_KEY).on_conflict_do_nothing()
        )
        await session.commit()
        return await session.scalar(
            select(NoticeState.updated_at).where(
                NoticeState.category == _KEY, NoticeState.last_identifier.is_(None)
            )
        )


async def _close(session_factory: SessionFactory, mark: str) -> bool:
    """행을 닫는다. 이번에 닫았으면 True. 함께 불러도 한 번만 True 다. 처음 켜진 시각은 그대로 둔다."""
    async with session_factory() as session:
        closed = await session.execute(
            update(NoticeState)
            .where(NoticeState.category == _KEY, NoticeState.last_identifier.is_(None))
            .values(last_identifier=mark, updated_at=NoticeState.updated_at)
        )
        await session.commit()
    return closed.rowcount == 1


# ── 언제, 어느 서버 ─────────────────────────────────────────────────────────


async def start(deps: Deps) -> None:
    """봇이 켜질 때 한 번. 처음 켜진 시각을 적는다. 못 적으면 다음 확인이 적는다."""
    _here.started = time.monotonic()
    try:
        await _opened(deps.session_factory)
    except Exception:
        log.exception("리뉴얼 안내의 표시를 넣지 못함")


async def told(bot: discord.Client, session_factory: SessionFactory) -> set[int]:
    """업적 소식을 끈 참여자의 업적도 순서를 세려고 물어도 되는 서버.

    그렇게 센다는 안내가 올라간 서버와, 리뉴얼 뒤에 들어가 모두가 새 동의 화면을 본 서버다.
    """
    async with session_factory() as session:
        marks = await session.scalars(
            select(NoticeState.category).where(
                NoticeState.category.startswith(COUNTED_KEY)
            )
        )
        read = {int(mark.removeprefix(COUNTED_KEY)) for mark in marks}
        opened = await session.scalar(
            select(NoticeState.updated_at).where(NoticeState.category == _KEY)
        )
    if opened is None:
        return read
    return read | {
        guild.id
        for guild in bot.guilds
        if guild.me and guild.me.joined_at and guild.me.joined_at >= opened
    }


async def _mark_told(session_factory: SessionFactory, guild_id: int) -> None:
    async with session_factory() as session:
        await session.execute(
            pg_insert(NoticeState)
            .values(category=f"{COUNTED_KEY}{guild_id}")
            .on_conflict_do_nothing()
        )
        await session.commit()


def settled() -> bool:
    """이번에 켜진 지 한 시간이 지났는지. 다시 켜거나 다시 배포하면 처음부터 센다.

    `notice_state` 의 시각은 되돌려도 남아, 다시 배포한 때를 알려 주지 못한다.
    """
    return _here.started is not None and time.monotonic() - _here.started >= HOLD


async def run(bot: discord.Client, deps: Deps) -> None:
    """소식 확인(15분마다)이 부른다. 여기서 난 오류는 소식을 막지 않는다."""
    if _here.started is None or _here.closed:
        return
    # 한 번만 가는 글이 `/비교` 와 `참여하기` 를 권한다. 둘 다 켜질 때까지 기다린다. 소식을 끄면 잡이 돌지 않는다
    if switches.is_off("compare") or switches.is_off("start"):
        return
    try:
        await _check(bot, deps, datetime.now(KST))
    except Exception:
        log.exception("리뉴얼 안내 확인 실패")


async def _check(bot: discord.Client, deps: Deps, now: datetime) -> None:
    if not bot.is_ready():  # 서버가 아직 안 보인다
        return
    sf, on = deps.session_factory, deps.config.renewal_notice
    opened = await _opened(sf)
    if opened is None:
        _here.closed = True
        return
    if not _here.counted:
        count = len(await _targets(bot, deps, opened))
        log.info("리뉴얼 안내: 올릴 서버 %d곳 (%s)", count, "켜짐" if on else "꺼짐")
        _here.counted = True
    if not on:
        return
    if now - opened >= KEEP:
        await _close(sf, _CLOSED)
        _here.closed = True
        log.warning("리뉴얼 안내: 기한이 지나 올리지 않고 닫음")
        return
    if not settled() or now.hour not in HOURS:
        return
    if hidden := sum(guild.unavailable for guild in bot.guilds):
        # 지금 올리고 닫으면 안 보이는 서버는 받지 못한다
        log.warning("리뉴얼 안내: 서버 %d곳이 안 보여 다음 확인으로 미룸", hidden)
        return
    targets = await _targets(bot, deps, opened)
    if not targets:  # 올릴 곳이 없으면 닫지 않고 다시 본다
        return
    quiet = await _quiet_guilds(sf)
    mine = await _close(sf, _SENT)
    _here.closed = True
    if mine:
        await _send(bot, deps, targets, quiet)


async def _targets(bot: discord.Client, deps: Deps, opened: datetime) -> _Targets:
    """처음 켜지기 전부터 봇이 있던 서버와, 올려 볼 채널. 안 보이거나 들어온 때를 모르면 뺀다."""
    found = []
    for guild_id, places in (await news.notice_places(deps.session_factory)).items():
        guild = bot.get_guild(guild_id)
        if guild is None or guild.unavailable or guild.me is None:
            continue
        joined = guild.me.joined_at
        if joined is not None and joined < opened:
            found.append((guild, places))
    return found


async def _quiet_guilds(session_factory: SessionFactory) -> set[int]:
    """`소식 없이 쓰기`를 고른 서버. 채널을 다시 고른 서버에도 표시가 남아 있다(#273)."""
    async with session_factory() as session:
        marks = await session.scalars(
            select(NoticeState.category).where(
                NoticeState.category.startswith(NEWS_OFF_KEY)
            )
        )
        return {int(mark.removeprefix(NEWS_OFF_KEY)) for mark in marks}


# ── 올리기 ──────────────────────────────────────────────────────────────────


async def _send(
    bot: discord.Client, deps: Deps, targets: _Targets, quiet: set[int]
) -> None:
    """서버마다 한 곳에 한 장. 한 서버씩 쉬어 가며 올리고, 실패한 서버에 다시 올리지 않는다."""
    log.info("리뉴얼 안내: 서버 %d곳에 올리기 시작", len(targets))
    achievements, sent = deps.config.game_achievements, 0
    for turn, (guild, places) in enumerate(targets):
        if turn:
            await asyncio.sleep(PACE)
        try:
            if await _post(bot, places, guild.id in quiet, achievements=achievements):
                sent += 1
                if achievements:
                    await _mark_told(deps.session_factory, guild.id)
            else:
                log.warning("리뉴얼 안내를 올릴 채널이 없음 (guild=%s)", guild.id)
        except Exception as exc:  # 이미 올라갔을 수 있어 다른 채널에 올리지 않는다
            log.warning("리뉴얼 안내 실패 (guild=%s): %s", guild.id, type(exc).__name__)
    log.info("리뉴얼 안내: 서버 %d곳 중 %d곳", len(targets), sent)


async def _post(
    bot: discord.Client,
    places: list[tuple[Place, int]],
    quiet: bool,
    *,
    achievements: bool,
) -> bool:
    """쓸 수 있는 첫 채널에 올린다. 채널이 없거나 권한이 없을 때만 다음으로 간다."""
    kinds = {place for place, _ in places}
    private = Place.PRIVATE in kinds
    quiet = quiet and Place.NEWS not in kinds  # 채널을 다시 골랐으면 뜻이 없다
    for place, channel_id in places:
        try:
            channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
            if not _writable(channel):
                continue
            await channel.send(**_message(place, private, achievements, quiet))
            return True
        except (discord.Forbidden, discord.NotFound) as exc:
            log.debug("리뉴얼 안내가 거절됨 (channel=%s): %s", channel_id, exc)
    return False


def _writable(channel: discord.abc.GuildChannel | discord.Thread) -> bool:
    needed = set(_NEEDED)
    if isinstance(channel, discord.Thread):  # 스레드는 다른 권한으로 쓴다
        needed.discard("send_messages")
    return not missing_permissions(channel, channel.guild.me, needed)


def _message(
    place: Place, private: bool, achievements: bool, quiet: bool = False
) -> dict:
    """소식이 올라가는 채널이 아니면 채널 메뉴를 함께 단다. 소식 없이 쓰는 서버(quiet)에는 권하지 않는다."""
    running = place is Place.NEWS
    if quiet:
        last = None
    elif running:
        last = texts.RENEWAL_SWITCHES[achievements]
    else:
        last = texts.SERVER_PICK_AGAIN if private else texts.RENEWAL_NO_NEWS
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    asking = not running and not quiet
    if asking:
        view.add_item(news_select())
    view.add_item(start_button(texts.START_JOIN))
    view.add_item(settings_button())
    view.add_item(discord.ui.Button(label=texts.WELCOME_GUIDE, url=TUTORIAL_URL))
    counted = texts.RENEWAL_COUNTED if achievements else None
    embed = make_embed(
        texts.RENEWAL_TITLE,
        "\n".join(filter(None, (texts.RENEWAL, last, counted))),
        footer=texts.WELCOME_MANAGER_ONLY if asking else None,
    )
    return {"embed": embed, "view": view}
