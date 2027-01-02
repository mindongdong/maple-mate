"""봇 DM 의 `올릴 곳` (#414). 누른 사람도 메이트도 글을 쓸 수 있는 채널만 고른다.

서버, 멤버, 권한은 봇이 이미 가진 것만 본다. 메뉴를 만들 때와 올리기 직전에 같은 `_writable` 로 본다.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import zip_longest

import discord

from ..dependencies import Deps
from ..news import service as news
from . import service

MOST = 24  # 메뉴는 25개이고 하나는 `올리지 않고 나만 보기` 다
_TYPES = (discord.ChannelType.text, discord.ChannelType.news)


def _writable(channel: discord.abc.GuildChannel, user_id: int) -> bool:
    guild = channel.guild
    member, me = guild.get_member(user_id), guild.me
    # pending = 서버의 규칙에 아직 동의하지 않아 글을 쓸 수 없는 사람
    if guild.unavailable or not member or not me or member.pending:
        return False
    both = [channel.permissions_for(who) for who in (member, me)]
    return all(may.view_channel and may.send_messages for may in both)


def find(
    bot: discord.Client, user_id: int, channel_id: int
) -> discord.TextChannel | None:
    """고른 채널. 지금 누른 사람이나 메이트가 글을 쓸 수 없으면 None."""
    channel = bot.get_channel(channel_id)
    if channel is None or channel.type not in _TYPES:
        return None
    return channel if _writable(channel, user_id) else None


def _open_to(
    bot: discord.Client, user_id: int
) -> dict[int, dict[int, discord.TextChannel]]:
    """내가 있는 서버 → 글을 쓸 수 있는 채널. 서버의 채널 순서다."""
    return {
        guild.id: {
            channel.id: channel
            for _, channels in guild.by_category()
            for channel in channels
            if channel.type in _TYPES and _writable(channel, user_id)
        }
        for guild in bot.guilds
        if guild.get_member(user_id)
    }


def is_any(bot: discord.Client, user_id: int) -> bool:
    """올릴 수 있는 채널이 하나라도 있는지."""
    return any(_open_to(bot, user_id).values())


async def choose(
    deps: Deps, bot: discord.Client, user_id: int
) -> tuple[list[discord.TextChannel], int | None]:
    """메뉴에 나올 채널과, 그 가운데 내가 지난번에 올린 채널. 마지막 일정이 나만 보는 것이면 없다.

    내가 지난번에 올린 곳과 그 서버가 맨 앞이다. 서버마다 최근에 일정이 올라간 곳, 소식 채널, 서버의 채널 순서이고,
    서버가 여럿이면 고르게 나눈다.
    """
    open_to = _open_to(bot, user_id)
    if not any(open_to.values()):
        return [], None
    sf = deps.session_factory
    recent = await service.recent_places(sf, [*open_to])
    mine = [place for *place, maker in recent if maker == user_id]
    first = [*mine[:1], *([guild, channel] for guild, channel, _ in recent)]
    first += await news.enabled_channels(sf)
    guilds = dict.fromkeys([guild for guild, _ in first if guild in open_to])
    lists = []
    for guild_id in guilds | dict.fromkeys(open_to):
        channels = open_to[guild_id]
        front = [channel for guild, channel in first if guild == guild_id]
        order = dict.fromkeys([c for c in front if c in channels]) | channels
        lists.append([channels[channel] for channel in order])
    shown = _evenly(lists)
    last = mine[0][1] if mine and not await service.made_alone(sf, user_id) else None
    return shown, last if last in {channel.id for channel in shown} else None


def _evenly[T](lists: Sequence[Sequence[T]]) -> list[T]:
    """앞에서부터 하나씩 돌아가며 `MOST` 개를 고르고, 다시 서버끼리 모은다."""
    turns = [
        (row, turn)
        for turn, line in enumerate(zip_longest(*lists))
        for row, channel in enumerate(line)
        if channel is not None
    ]
    return [lists[row][turn] for row, turn in sorted(turns[:MOST])]
