"""서버 소식 확인·발송 잡 (ADR-0031).

15분마다 참여자의 현재 경험치를 직전 확인과 비교해, 소식이 생긴 서버의 채널에 보낸다.
확인을 쉬는 새벽(01~08시)의 변화는 08:00 첫 확인에서 한 메시지로 묶인다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime, time, timedelta

import discord

from ..dependencies import Deps
from ..nexon.client import KST
from ..notification.scheduler import _resolve_channel
from ..registration.realm import Realm
from ..registration.service import Target, get_targets
from . import service
from .messages import Message, Scene, build_message, day_word
from .rules import Event, Kind, days_until_overtake, detect, ranking
from .service import NewsChannel

log = logging.getLogger(__name__)

THREAD_NAME = "메이트 소식"
_THREAD_ARCHIVE_MINUTES = (
    10080  # 7일(디스코드 최댓값). 보관돼도 새 소식을 보내면 다시 열린다
)
MIN_MEMBERS = 2
# 레벨업을 알리기 시작하는 레벨. 챌린저스는 시즌 서버라 285 를 넘는 사람이 적다.
LEVEL_FROM = {Realm.MAIN: 285, Realm.CHALLENGERS: 280}
FORECAST_GAP = 1.0  # 역전 예보: 1레벨 이내, 14일 안일 때만
FORECAST_DAYS = 14
OVERNIGHT_HOUR = 8  # 하루의 첫 확인 시각. '하루 1건'의 하루도 여기서 바뀐다
_CHUNK_TIMEOUT = 30.0


def member_names(guild: discord.Guild, user_ids: Sequence[int]) -> dict[int, str]:
    """유저 → 서버 별명. 서버를 떠난 사람은 빠진다."""
    members = ((uid, guild.get_member(uid)) for uid in user_ids)
    return {uid: m.display_name for uid, m in members if m is not None}


async def member_targets(
    deps: Deps, guild: discord.Guild, realm: Realm
) -> tuple[list[Target], dict[str, str]]:
    """(참여자의 그 realm 대표 캐릭터, ocid → 서버 별명)."""
    names = member_names(
        guild, await service.member_ids(deps.session_factory, guild.id)
    )
    if not names:
        return [], {}
    targets = await get_targets(
        deps.session_factory, guild.id, user_ids=list(names), realm=realm
    )
    return targets, {t.ocid: names[t.discord_user_id] for t in targets}


async def _forecast(deps: Deps, event: Event, scene: Scene) -> str:
    """추격 소식의 역전 예보. 자료가 없거나 조건 밖이면 빈 문자열."""
    if event.gap > FORECAST_GAP:
        return ""
    chaser, leader = event.actor, event.others[0]
    day = scene.now.date() - timedelta(days=7)
    chaser_then = await service.progress_on(deps, chaser, day)
    leader_then = await service.progress_on(deps, leader, day)
    if chaser_then is None or leader_then is None:
        return ""
    closed_at = datetime.combine(day + timedelta(days=1), time(), tzinfo=KST)
    elapsed = (scene.now - closed_at) / timedelta(days=1)
    closing = (leader_then - chaser_then - event.gap) / elapsed
    days = days_until_overtake(event.gap, closing)
    if days is None or days > FORECAST_DAYS:
        return ""
    return f"이 속도면 {day_word(days)}쯤 뒤에 역전이에요."


async def _caption(deps: Deps, guild_id: int, event: Event, scene: Scene) -> str:
    """역전 카드의 막대 아래 한 줄. 날짜는 두 사람 사이의 순위만 센 것이다."""
    if event.kind is Kind.OVERTAKE:
        led = await service.days_led(
            deps.session_factory,
            guild_id,
            event.others[0],
            event.actor,
            scene.now.date(),
        )
        if led:
            return f"{led}일 만에 바뀐 순위"
    return f"이제 {ranking(scene.roster).index(event.actor) + 1}위"


async def check_guild(
    deps: Deps,
    guild: discord.Guild,
    realm: Realm,
    now: datetime,
    cache: dict[str, dict],
) -> Message | None:
    """한 서버·한 realm 을 확인하고 상태를 저장한다. 보낼 소식이 있으면 메시지."""
    targets, names = await member_targets(deps, guild, realm)
    comparable = len(targets) >= MIN_MEMBERS
    # 비교를 쉬는 동안의 값은 남기지 않는다 — 재개할 때 묵은 변화가 쏟아진다.
    await service.prune(
        deps.session_factory, guild.id, realm, names if comparable else ()
    )
    if not comparable:
        return None
    current = await service.fetch_current(deps, targets, cache)
    prev, pairs = await service.load_state(deps.session_factory, guild.id, realm)
    entries = {ocid: c.entry for ocid, c in current.items()}
    today = (now - timedelta(hours=OVERNIGHT_HOUR)).date()
    events, changed = detect(
        prev, entries, pairs, today=today, level_from=LEVEL_FROM[realm]
    )
    # 발송이 실패해도 같은 소식을 되풀이하지 않도록 먼저 저장한다.
    await service.save_state(deps.session_factory, guild.id, realm, entries, changed)
    if not events:
        return None

    scene = Scene(
        realm=realm,
        names=names,
        current=current,
        roster={**prev, **entries},
        now=now,
    )
    top = events[0]
    if top.kind in (Kind.OVERTAKE, Kind.RECLAIM):
        scene = replace(scene, caption=await _caption(deps, guild.id, top, scene))
    elif top.kind is Kind.APPROACH:
        scene = replace(scene, forecast=await _forecast(deps, top, scene))
    overnight = now.hour == OVERNIGHT_HOUR and now.minute < 15
    return await build_message(deps.nexon, events, scene, overnight=overnight)


# ── 보낼 곳 ─────────────────────────────────────────────────────────────────


async def create_thread(
    deps: Deps, channel: discord.TextChannel, user_ids: Sequence[int]
) -> discord.Thread:
    """참여자만 보는 비공개 스레드를 만들고 참여자를 초대한다. 권한이 없으면 Forbidden."""
    thread = await channel.create_thread(
        name=THREAD_NAME,
        type=discord.ChannelType.private_thread,
        invitable=False,
        auto_archive_duration=_THREAD_ARCHIVE_MINUTES,
    )
    await service.update_channel(
        deps.session_factory, channel.guild.id, channel.id, news_thread_id=thread.id
    )
    for user_id in user_ids:
        await set_thread_member(thread, user_id, present=True)
    return thread


async def set_thread_member(
    thread: discord.Thread, user_id: int, *, present: bool
) -> None:
    """스레드 초대·내보내기. 채널을 못 보는 사람 등은 앱로그만 남긴다."""
    user = discord.Object(id=user_id)
    try:
        if thread.archived:  # 보관된 스레드는 먼저 연다
            await thread.edit(archived=False)
        await (thread.add_user(user) if present else thread.remove_user(user))
    except discord.HTTPException as exc:
        log.warning("소식 스레드 인원 변경 실패 (thread=%s): %s", thread.id, exc)


async def align_thread(thread: discord.Thread, user_ids: Sequence[int]) -> None:
    """스레드 인원을 지금 참여자와 맞춘다 — 꺼 둔 사이에 참여하거나 취소한 사람을 반영한다."""
    try:
        present = {m.id for m in await thread.fetch_members()}
    except discord.HTTPException as exc:
        log.warning("소식 스레드 인원 조회 실패 (thread=%s): %s", thread.id, exc)
        return
    present.discard(thread.guild.me.id)
    for user_id in present - set(user_ids):
        await set_thread_member(thread, user_id, present=False)
    for user_id in set(user_ids) - present:
        await set_thread_member(thread, user_id, present=True)


async def find_thread(
    bot: discord.Client, thread_id: int
) -> tuple[discord.Thread | None, bool]:
    """(스레드, 지워졌는지). 일시 장애면 (None, False) — 새로 만들지 않는다."""
    channel = bot.get_channel(thread_id)
    if channel is not None:
        return channel, False  # type: ignore[return-value]
    try:
        return await bot.fetch_channel(thread_id), False  # type: ignore[return-value]
    except discord.NotFound:
        return None, True
    except discord.HTTPException as exc:
        log.warning("소식 스레드 해석 실패 (thread=%s): %s", thread_id, exc)
        return None, False


async def _destination(
    bot: discord.Client, deps: Deps, target: NewsChannel
) -> discord.abc.Messageable | None:
    if target.private and target.thread_id is not None:
        thread, gone = await find_thread(bot, target.thread_id)
        if not gone:
            return thread
    channel = await _resolve_channel(bot, target.guild_id, target.channel_id)
    if not target.private or channel is None:
        return channel
    # 스레드가 지워졌다 → 다시 만든다. 채널에 대신 올리지 않는다(참여자만 보기로 한 소식이다).
    members = await service.member_ids(deps.session_factory, target.guild_id)
    try:
        return await create_thread(deps, channel, members)  # type: ignore[arg-type]
    except discord.HTTPException as exc:
        log.warning("소식 스레드 재생성 실패 (channel=%s): %s", target.channel_id, exc)
        return None


async def _send(
    bot: discord.Client,
    deps: Deps,
    channels: Sequence[NewsChannel],
    messages: Mapping[Realm, Message],
) -> int:
    from .commands import message_view  # 순환 import 회피

    sent = 0
    for target in channels:
        try:
            destination = await _destination(bot, deps, target)
            if destination is None:
                continue
            for realm, message in messages.items():
                await destination.send(
                    embed=message.embed,
                    files=message.to_files(),
                    view=message_view(realm),
                    allowed_mentions=discord.AllowedMentions.none(),
                )
                sent += 1
        except Exception as exc:  # 한 채널의 오류가 다른 채널·서버를 막지 않는다
            log.warning("소식 발송 실패 (channel=%s): %s", target.channel_id, exc)
    return sent


async def _members_ready(guild: discord.Guild) -> bool:
    """멤버 목록이 갖춰졌는지. 없으면 한 번 받아 온다 — 비어 있으면 전원이 떠난 것처럼 보인다."""
    if guild.chunked:
        return True
    try:
        await asyncio.wait_for(guild.chunk(), _CHUNK_TIMEOUT)
    except (discord.DiscordException, TimeoutError) as exc:
        log.warning("멤버 목록 수신 실패 — 소식 건너뜀 (guild=%s): %s", guild.id, exc)
        return False
    return True


async def run_news_job(bot: discord.Client, deps: Deps) -> None:
    """소식을 켠 서버를 돌며 확인·발송한다. 켠 채널이 없으면 넥슨을 호출하지 않는다."""
    channels = await service.enabled_channels(deps.session_factory)
    by_guild: dict[int, list[NewsChannel]] = {}
    for channel in channels:
        by_guild.setdefault(channel.guild_id, []).append(channel)

    now = datetime.now(KST)
    cache: dict[str, dict] = {}  # 여러 서버에 등록된 같은 캐릭터는 한 번만 조회
    sent = 0
    for guild_id, targets in by_guild.items():
        guild = bot.get_guild(guild_id)
        if guild is None or not await _members_ready(guild):
            continue
        messages: dict[Realm, Message] = {}
        for realm in Realm:
            try:
                message = await check_guild(deps, guild, realm, now, cache)
            except Exception:  # 한 서버의 오류가 다른 서버의 소식을 막지 않는다
                log.exception("소식 확인 실패 (guild=%s realm=%s)", guild_id, realm)
                continue
            if message is not None:
                messages[realm] = message
        if messages:
            sent += await _send(bot, deps, targets, messages)
    if by_guild:
        log.info(
            "소식 확인: 서버 %d · 캐릭터 %d · 발송 %d", len(by_guild), len(cache), sent
        )
