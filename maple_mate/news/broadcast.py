"""서버 소식 확인·발송 잡 (ADR-0031).

15분마다 참여자의 현재 경험치를 직전 확인과 비교해, 소식이 생긴 서버의 채널에 보낸다.
확인을 쉬는 새벽(01~08시)의 변화는 08:00 첫 확인에서, 넥슨 장애 동안의 변화는 복구 뒤 첫 확인에서
한 메시지로 묶인다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta

import discord

from ..bot import texts
from ..dependencies import Deps
from ..nexon.client import KST
from ..notification.scheduler import _resolve_channel
from ..registration.realm import Realm
from ..registration.service import Target, get_targets
from . import service
from .messages import Message, Scene, build_message, day_word
from .rules import (
    DAY_START_HOUR,
    Event,
    Kind,
    days_until_overtake,
    detect,
    news_day,
    ranking,
)

log = logging.getLogger(__name__)

MIN_MEMBERS = 2
# 레벨업을 알리기 시작하는 레벨. 챌린저스는 시즌 서버라 285 를 넘는 사람이 적다.
LEVEL_FROM = {Realm.MAIN: 285, Realm.CHALLENGERS: 280}
FORECAST_GAP = 1.0  # 역전 예보: 1레벨 이내, 14일 안일 때만
FORECAST_DAYS = 14
_CHUNK_TIMEOUT = 30.0
# 모두의 조회가 실패한 서버 → 일부만 복구됐을 때 나머지를 이미 한 번 기다렸는지.
# 재시작으로 잊어도 소식은 빠지거나 겹치지 않는다 — 직전 값이 DB 에 그대로 있다.
_outages: dict[int, bool] = {}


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
    return texts.NEWS_FORECAST.format(days=day_word(days))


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
            return texts.NEWS_CAPTION_LED.format(days=led)
    place = ranking(scene.roster).index(event.actor) + 1
    return texts.NEWS_CAPTION_PLACE.format(place=place)


@dataclass(frozen=True)
class Fetched:
    """한 서버·한 realm 의 이번 조회. wanted = 조회한 캐릭터 수(current 에는 성공한 것만)."""

    realm: Realm
    names: Mapping[str, str]
    wanted: int
    current: Mapping[str, service.Current]


async def fetch_realm(
    deps: Deps, guild: discord.Guild, realm: Realm, cache: dict[str, dict]
) -> Fetched | None:
    """참여자의 현재 값을 조회한다. 비교할 사람이 없으면 None."""
    targets, names = await member_targets(deps, guild, realm)
    comparable = len(targets) >= MIN_MEMBERS
    # 비교를 쉬는 동안의 값은 남기지 않는다 — 재개할 때 묵은 변화가 쏟아진다.
    await service.prune(
        deps.session_factory, guild.id, realm, names if comparable else ()
    )
    if not comparable:
        return None
    current = await service.fetch_current(deps, targets, cache)
    return Fetched(realm, names, len(targets), current)


async def check_realm(
    deps: Deps, guild_id: int, fetched: Fetched, now: datetime, *, recovered: bool
) -> Message | None:
    """직전 값과 비교하고 상태를 저장한다. 보낼 소식이 있으면 메시지."""
    realm = fetched.realm
    prev, pairs = await service.load_state(deps.session_factory, guild_id, realm)
    # 레벨은 내려가지 않는다 — 낮아졌으면 넥슨이 돌려준 옛 값이라 조회 실패로 본다.
    # 저장하면 다음 확인에서 같은 레벨업과 추월이 다시 나온다.
    current = {
        ocid: c
        for ocid, c in fetched.current.items()
        if ocid not in prev or c.entry.level >= prev[ocid].level
    }
    entries = {ocid: c.entry for ocid, c in current.items()}
    events, changed = detect(
        prev, entries, pairs, today=news_day(now), level_from=LEVEL_FROM[realm]
    )
    # 발송이 실패해도 같은 소식을 되풀이하지 않도록 먼저 저장한다.
    await service.save_state(deps.session_factory, guild_id, realm, entries, changed)
    if not events:
        return None

    scene = Scene(
        realm=realm,
        names=fetched.names,
        current=current,
        roster={**prev, **entries},
        now=now,
    )
    top = events[0]
    if top.kind in (Kind.OVERTAKE, Kind.RECLAIM):
        scene = replace(scene, caption=await _caption(deps, guild_id, top, scene))
    elif top.kind is Kind.APPROACH:
        scene = replace(scene, forecast=await _forecast(deps, top, scene))
    overnight = now.hour == DAY_START_HOUR and now.minute < 15
    return await build_message(
        deps.nexon, events, scene, overnight=overnight, recovered=recovered
    )


async def check_guild(
    deps: Deps, guild: discord.Guild, now: datetime, cache: dict[str, dict]
) -> list[Message]:
    """한 서버를 확인한다. 돌려준 소식(realm 마다 하나까지)은 한 메시지로 보낸다."""
    fetched: list[Fetched] = []
    for realm in Realm:
        try:
            if (result := await fetch_realm(deps, guild, realm, cache)) is not None:
                fetched.append(result)
        except Exception:  # 한 서버의 오류가 다른 서버의 소식을 막지 않는다
            log.exception("소식 조회 실패 (guild=%s realm=%s)", guild.id, realm)
    if not fetched:
        return []

    received = sum(len(f.current) for f in fetched)
    if not received:  # 넥슨 장애. 직전 값을 그대로 두어 복구 뒤에 한꺼번에 비교한다
        _outages.setdefault(guild.id, False)
        return []
    if _outages.get(guild.id) is False and received < sum(f.wanted for f in fetched):
        _outages[guild.id] = True  # 나머지를 한 번만 기다려 한 메시지로 묶는다
        return []
    recovered = _outages.pop(guild.id, None) is not None

    messages: list[Message] = []
    for result in fetched:
        try:
            message = await check_realm(
                deps, guild.id, result, now, recovered=recovered
            )
        except Exception:
            log.exception("소식 확인 실패 (guild=%s realm=%s)", guild.id, result.realm)
            continue
        if message is not None:
            messages.append(message)
    return messages


# ── 발송 ────────────────────────────────────────────────────────────────────


async def _send(
    bot: discord.Client,
    channels: Sequence[tuple[int, int]],
    messages: Sequence[Message],
) -> int:
    from .commands import message_view  # 순환 import 회피

    sent = 0
    for guild_id, channel_id in channels:
        try:
            channel = await _resolve_channel(bot, guild_id, channel_id)
            if channel is None:
                continue
            await channel.send(
                embeds=[message.embed for message in messages],
                files=[file for message in messages for file in message.to_files()],
                view=message_view(),
                allowed_mentions=discord.AllowedMentions.none(),
            )
            sent += 1
        except Exception as exc:  # 한 채널의 오류가 다른 채널·서버를 막지 않는다
            log.warning("소식 발송 실패 (channel=%s): %s", channel_id, exc)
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


async def _remove_boards(bot: discord.Client, deps: Deps) -> None:
    """채널에 남은 옛 참여 현황판을 지운다 — 나중에 참여를 취소한 사람의 이름도 계속 보인다."""
    for channel_id, message_id in await service.boards(deps.session_factory):
        channel = bot.get_partial_messageable(channel_id)
        try:
            await channel.get_partial_message(message_id).delete()
        except Exception as exc:
            log.warning("옛 현황판 삭제 실패 (channel=%s): %s", channel_id, exc)
            if getattr(exc, "status", None) not in (400, 403, 404):
                continue  # 일시 오류 — 다음 확인 때 다시 지운다
        await service.forget_board(deps.session_factory, channel_id, message_id)


async def run_news_job(bot: discord.Client, deps: Deps) -> None:
    """소식을 켠 서버를 돌며 확인·발송한다. 켠 채널이 없으면 넥슨을 호출하지 않는다."""
    await _remove_boards(bot, deps)
    by_guild: dict[int, list[tuple[int, int]]] = {}
    for guild_id, channel_id in await service.enabled_channels(deps.session_factory):
        by_guild.setdefault(guild_id, []).append((guild_id, channel_id))

    now = datetime.now(KST)
    cache: dict[str, dict] = {}  # 여러 서버에 등록된 같은 캐릭터는 한 번만 조회
    sent = 0
    for guild_id, channels in by_guild.items():
        guild = bot.get_guild(guild_id)
        if guild is None or not await _members_ready(guild):
            continue
        messages = await check_guild(deps, guild, now, cache)
        if messages:
            sent += await _send(bot, channels, messages)
    if by_guild:
        log.info(
            "소식 확인: 서버 %d · 캐릭터 %d · 발송 %d", len(by_guild), len(cache), sent
        )
