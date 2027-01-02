"""일정 카드의 그림 (#415). 들어온 사람의 캐릭터를 모아 `bot/plan_card.py` 로 그린다.

참여자의 캐릭터만 앱 키로 읽고, 그림 주소는 `/비교` 가 받아 둔 값(40분)을 함께 쓴다. 참여하지 않았거나 키가 없는
사람은 서버 별명과 두건을 쓴 캐릭터뿐이다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import datetime

import discord

from ..bot import drawing
from ..bot.plan_card import _STAND_MAX, Member, plan_alt, render_plan
from ..character.motion import FRAME_MS, pose_image, walk_frames
from ..compare import data
from ..compare.context import Player
from ..dependencies import Deps
from ..registration.realm import Realm
from ..registration.service import Target, get_targets
from .service import Saved

log = logging.getLogger(__name__)

LIMIT = 4.0  # 캐릭터를 받아 그릴 때까지 기다리는 시간(초). 넘으면 글로 된 카드다
_SMILE, _CHEER = "E02", "E09"


async def draw(
    deps: Deps,
    guild: discord.Guild,
    saved: Saved,
    names: Mapping[int, str],
    now: datetime,
) -> tuple[bytes, str] | None:
    """(그림, 그림을 못 보는 사람을 위한 글). 그리지 못하거나 늦으면 None. names = 유저 → 서버 별명."""
    if not _may_attach(guild, saved.plan.channel_id):
        return None
    try:
        async with asyncio.timeout(LIMIT):
            return await _draw(deps, saved, names, now)
    except Exception as exc:  # 카드는 글로 나간다. 제목은 로그에 남기지 않는다
        why = type(exc).__name__
        log.warning("일정 카드를 그리지 못함 (%s): %s", saved.plan.id, why)
        return None


def _may_attach(guild: discord.Guild, channel_id: int) -> bool:
    """이 채널에 봇이 파일을 올릴 수 있는지. 없는 채로 붙이면 글까지 거절된다."""
    channel = guild.get_channel_or_thread(channel_id)
    return channel is None or channel.permissions_for(guild.me).attach_files


async def _draw(
    deps: Deps, saved: Saved, names: Mapping[int, str], now: datetime
) -> tuple[bytes, str]:
    plan = saved.plan
    started = plan.start_at <= now
    targets = await _targets(deps, plan.guild_id, names)
    walks = started and len(saved.people) <= _STAND_MAX
    emotion = _CHEER if started else _SMILE

    async def member(user: int) -> Member:
        owner, target = names.get(user, ""), targets.get(user)
        if target is None:
            return Member(owner)
        url = await data.image_url(deps, Player(**vars(target)))
        image, walk = await asyncio.gather(
            data.picture(pose_image(deps.nexon, url, "A00", emotion), None),
            data.picture(walk_frames(deps.nexon, url if walks else None, emotion), []),
        )
        return Member(owner, target.nickname, image, walk)

    people = await asyncio.gather(*map(member, saved.people))
    shown = saved.what.label, plan.start_at, people
    given = {"capacity": plan.capacity or 0, "started": started}
    motion = deps.config.card_motion
    picture = await drawing.draw(
        render_plan, *shown, **given, frame_ms=FRAME_MS, motion=motion
    )
    return picture, plan_alt(*shown, **given)


async def _targets(
    deps: Deps, guild_id: int, names: Mapping[int, str]
) -> dict[int, Target]:
    """유저 → 대표 캐릭터. 이 서버의 참여자만이고 본서버가 먼저다."""
    found: dict[int, Target] = {}
    for world in Realm:
        for target in await get_targets(
            deps.session_factory, guild_id, [*names], realm=world
        ):
            found.setdefault(target.discord_user_id, target)
    return found
