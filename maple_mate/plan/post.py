"""일정 카드를 올리고 고치고, 들어온 사람을 부른다 (#413).

카드는 늘 DB 의 지금 값으로 그린다. 같은 일정을 고치는 일은 `held` 로 하나씩 해, 늦게 끝난 것이 새 값을 덮지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from weakref import WeakValueDictionary

import aiohttp
import discord

from ..bot.names import with_subject
from ..dependencies import Deps
from ..news.broadcast import _members_ready
from . import card, picture, service
from .rules import What
from .service import Made, Refused, Saved, Touched

log = logging.getLogger(__name__)

Edit = Callable[..., Awaitable[object]]

# 몰리면 디스코드가 몇십 분 뒤에 다시 보내라고 하고, 라이브러리는 그만큼 기다린다. 임시값
LIMIT = 10.0
# 디스코드 오류 코드. 채널이나 메시지가 지워졌다
_GONE = (10003, 10008)
_LEFT = (10007, 10013)  # 서버에 없는 사람, 없는 유저
TROUBLE = (
    discord.HTTPException,
    aiohttp.ClientError,
    OSError,
)  # 시간 초과도 OSError 다

# 일정마다 한 번에 하나씩 고친다. 쓰는 동안만 남는다. 봇은 한 대만 돈다
_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()
_waiting: Counter[int] = Counter()  # 일정 → 차례를 기다리는 수
# 카드를 고치지 못한 일정. 1분 잡이 다시 고친다
stale: set[int] = set()


@asynccontextmanager
async def held(plan_id: int) -> AsyncIterator[None]:
    """`async with held(id):` 안에서 저장하고 카드를 고친다."""
    lock = _locks.setdefault(plan_id, asyncio.Lock())
    _waiting[plan_id] += 1
    try:
        await lock.acquire()
    finally:
        _waiting[plan_id] -= 1
        if not _waiting[plan_id]:
            del _waiting[plan_id]
    try:
        yield
    finally:
        lock.release()


async def _names(bot: discord.Client, saved: Saved) -> dict[int, str]:
    """들어온 사람과 만든 사람의 서버 별명. 서버에 없는 사람은 뺀다."""
    guild = bot.get_guild(saved.plan.guild_id)
    if guild is None or not await _members_ready(guild):
        raise discord.DiscordException("멤버 목록을 받지 못함")
    members = map(guild.get_member, {*saved.people, saved.plan.creator_id} - {None})
    return {member.id: member.display_name for member in members if member}


def _edit_of(bot: discord.Client, saved: Saved) -> Edit:
    plan = saved.plan
    channel = bot.get_partial_messageable(plan.channel_id, guild_id=plan.guild_id)
    return channel.get_partial_message(plan.message_id).edit


# ── 올리기와 고치기 ─────────────────────────────────────────────────────────


async def _screen(bot: discord.Client, saved: Saved) -> dict:
    """지금의 카드. 그림을 그리지 못하면 글로 된 카드다."""
    names, now = await _names(bot, saved), datetime.now(UTC)
    guild = bot.get_guild(saved.plan.guild_id)
    drawn = await picture.draw(bot.deps, guild, saved, names, now)  # type: ignore[attr-defined]
    return card.message(saved, names, now, picture=drawn)


async def publish(
    bot: discord.Client,
    channel: discord.abc.MessageableChannel,
    what: What,
    start: datetime,
    user_id: int,
    *,
    weekly: bool = False,
) -> Made | Refused:
    """일정을 적고 서버의 채널에 카드를 올린다. 올리지 못하면 지우고 오류를 그대로 낸다.

    누른 사람과 봇이 그 채널에 글을 쓸 수 있는지는 부르는 쪽이 본다.
    """
    sf, now = bot.deps.session_factory, datetime.now(UTC)  # type: ignore[attr-defined]
    where = {"guild_id": channel.guild.id, "channel_id": channel.id}
    made = await service.create(sf, what, start, user_id, now, weekly=weekly, **where)
    if isinstance(made, Refused) or not made.new:
        return made
    plan = made.saved.plan
    async with held(plan.id):
        try:
            await _send(bot, channel, made.saved)
        except Exception:
            await service.drop(sf, plan.id)
            raise
    return made


async def _send(
    bot: discord.Client, channel: discord.abc.Messageable, saved: Saved
) -> bool:
    """카드를 새 글로 올리고 그 번호를 적는다. 아무도 부르지 않는다. 올리는 사이에 일정이 없어졌으면 False."""
    plan = saved.plan
    screen = await _screen(bot, saved)
    files = screen.pop("attachments")
    async with asyncio.timeout(LIMIT):
        # 답을 못 들은 사이에 올라갔으면 디스코드가 또 올리지 않고 그 글을 돌려준다(몇 분 동안)
        nonce = f"plan-{plan.id}"
        message = await channel.send(**screen, files=files, nonce=nonce)
    plan.message_id = message.id
    return await service.posted(bot.deps.session_factory, plan.id, message.id)  # type: ignore[attr-defined]


async def publish_next(bot: discord.Client, plan_id: int) -> None:
    """매주 일정의 다음 주 카드를 올린다. 디스코드가 아프면 오류를 내고, 1분 잡이 다시 부른다.

    채널이 없거나 글을 쓸 수 없게 됐으면 지운다. 매주는 거기에서 멈춘다.
    """
    sf = bot.deps.session_factory  # type: ignore[attr-defined]
    async with held(plan_id):
        saved = await service.load(sf, plan_id)
        if saved is None or saved.plan.message_id is not None:
            return
        plan = saved.plan
        channel = bot.get_partial_messageable(plan.channel_id, guild_id=plan.guild_id)
        try:
            if not await _send(bot, channel, saved):  # 그사이 취소했다
                await finish(bot, saved)
        except discord.HTTPException as exc:
            if exc.status >= 500 or exc.status == 429:
                raise
            log.warning("매주 일정을 올릴 수 없어 멈춤 (%s): %s", plan_id, exc.code)
            await service.drop(sf, plan_id)


async def _apply(deps: Deps, plan_id: int, edit: Edit, screen: dict) -> bool:
    """고친다. 카드가 지워졌으면 일정도 조용히 지우고 False — 취소한 것으로 본다."""
    try:
        async with asyncio.timeout(LIMIT):
            await edit(**screen, allowed_mentions=discord.AllowedMentions.none())
    except discord.NotFound as exc:
        if exc.code not in _GONE:
            raise
        await service.drop(deps.session_factory, plan_id)
        return False
    return True


async def redraw(bot: discord.Client, plan_id: int, edit: Edit | None = None) -> bool:
    """카드를 지금 값으로 고친다. `held` 안에서 부른다. edit = 누른 메시지를 고치는 길.

    일정이나 카드가 없어졌으면 False. 잠깐 고치지 못했으면 `stale` 에 적고 오류를 그대로 낸다.
    누른 뒤에 차례를 기다리는 것이 또 있으면 고치지 않고 맡긴다 — 몰릴 때 그림과 수정을 아낀다.
    """
    deps: Deps = bot.deps  # type: ignore[attr-defined]
    if edit and _waiting[plan_id]:
        stale.add(plan_id)  # 뒤의 것이 고치지 않고 끝나면 1분 잡이 고친다
        return True
    stale.discard(plan_id)
    saved = await service.load(deps.session_factory, plan_id)
    if saved is None or saved.plan.message_id is None:
        return False
    try:
        screen = await _screen(bot, saved)
        return await _apply(deps, plan_id, edit or _edit_of(bot, saved), screen)
    except discord.Forbidden:  # 채널을 볼 수 없게 됐다. 다시 해도 같다
        raise
    except Exception:
        stale.add(plan_id)
        raise


async def redraw_calmly(bot: discord.Client, plan_id: int) -> bool:
    """고치지 못한 것은 1분 잡에 맡긴다. 카드가 없어졌을 때만 False."""
    try:
        return await redraw(bot, plan_id)
    except Exception as exc:
        log.warning("일정 카드를 고치지 못함 (%s): %s", plan_id, type(exc).__name__)
        return True


async def finish(
    bot: discord.Client,
    saved: Saved,
    edit: Edit | None = None,
    *,
    named: bool = True,
) -> None:
    """지운 일정의 카드를 취소로 고친다. named = 올린 사람의 이름을 남길지. 못 고쳐도 지나간다."""
    if saved.plan.message_id is None:
        return
    try:
        names = await _names(bot, saved) if named else {}
        screen = card.message(saved, names, datetime.now(UTC), cancelled=True)
        edit = edit or _edit_of(bot, saved)
        await _apply(bot.deps, saved.plan.id, edit, screen)  # type: ignore[attr-defined]
    except Exception as exc:
        log.warning(
            "취소한 카드를 고치지 못함 (%s): %s", saved.plan.id, type(exc).__name__
        )


# ── 부르기 ──────────────────────────────────────────────────────────────────


async def call(
    bot: discord.Client,
    saved: Saved,
    text: str,
    *,
    but: int | None = None,
    at: str = "",
    buttons: bool = True,
) -> None:
    """일정에 들어온 사람을 그 채널의 새 글로 부른다. but = 빼고 부를 사람(스스로 바꾼 사람).

    봇이 멘션을 울리는 곳은 여기뿐이다. 그 밖의 글은 `bot/core.py` 가 막은 그대로다.
    못 보내도 지나간다 — 늦은 알림은 없는 것보다 나쁘다.
    """
    people = [user for user in saved.people if user != but]
    if not people:
        return
    plan = saved.plan
    content = text.format(
        who=" ".join(f"<@{user}>" for user in people),
        what=with_subject(saved.what.label),
        at=at,
    )
    allowed = discord.AllowedMentions(
        everyone=False, roles=False, users=[discord.Object(user) for user in people]
    )
    view = {"view": card.view(card.link(saved), card.new_button())} if buttons else {}
    channel = bot.get_partial_messageable(plan.channel_id, guild_id=plan.guild_id)
    try:
        async with asyncio.timeout(LIMIT):
            await channel.send(content=content, allowed_mentions=allowed, **view)
    except TROUBLE as exc:
        log.warning("일정에 들어온 사람을 부르지 못함 (%s): %s", plan.id, exc)


# ── 떠난 사람 ───────────────────────────────────────────────────────────────


async def touched(bot: discord.Client, what: Touched) -> None:
    """사람이 떠나 달라진 카드를 고친다. 떠난 사람의 이름을 남기지 않는다."""
    for gone in what.gone:
        await finish(bot, gone, named=False)
    for plan_id in what.changed:
        async with held(plan_id):
            await redraw_calmly(bot, plan_id)


async def member_left(bot: discord.Client, guild_id: int, user_id: int) -> None:
    sf = bot.deps.session_factory  # type: ignore[attr-defined]
    try:
        await touched(bot, await service.leave_guild(sf, guild_id, user_id))
    except Exception as exc:
        log.warning("떠난 사람을 일정에서 빼지 못함: %s", type(exc).__name__)


async def sync(bot: discord.Client) -> None:
    """꺼져 있던 동안 서버를 떠난 사람을 일정에서 뺀다. 디스코드가 없다고 답할 때만 뺀다."""
    sf, left = bot.deps.session_factory, set()  # type: ignore[attr-defined]
    try:
        for plan_id, guild_id in await service.on_cards(sf, datetime.now(UTC)):
            guild = bot.get_guild(guild_id)
            if guild is None or not await _members_ready(guild):
                continue
            saved = await service.load(sf, plan_id)
            for user in saved.people if saved else ():
                if guild.get_member(user) is None and await _has_left(guild, user):
                    left.add((guild_id, user))
    except Exception as exc:
        log.warning("일정에서 떠난 사람을 찾지 못함: %s", type(exc).__name__)
    for guild_id, user in left:
        await member_left(bot, guild_id, user)


async def _has_left(guild: discord.Guild, user_id: int) -> bool:
    try:
        await guild.fetch_member(user_id)
    except discord.NotFound as exc:
        return exc.code in _LEFT
    return False
