"""새 친구 환영 (#175) — 그 서버에 처음 참여한 사람을 소식 채널에 알린다.

봇이 초대된 직후의 환영 메시지(`onboarding/welcome.py`)와 다르다. 환영은 서버마다 한 사람에 한 번이고,
참여자가 둘이 되는 순간에는 `/비교` 의 두 사람 카드를 서버마다 한 번 붙이고, 그 밖에는 새 친구 카드(#301)를 붙인다.
채널을 뒤늦게 고른 서버에는 그동안 참여한 친구를 한 장으로 알린다(#286).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime

import discord

from .. import switches
from ..bot import cooldowns, drawing, texts
from ..bot.canvas import load_character
from ..bot.names import safe_name
from ..bot.newcomer_card import render_newcomer
from ..character.motion import pose_image, walk_frames
from ..compare import data, ids
from ..compare.context import Context, Screen
from ..compare.fields import power
from ..dependencies import Deps
from ..registration.participants import participant_ids
from ..registration.realm import Realm
from . import service
from .broadcast import _send
from .messages import Message, pick_title

log = logging.getLogger(__name__)

_FILE = "first-pair.webp"
_CARD_LIMIT = 5.0  # 새 친구 카드를 기다리는 시간(초, 임시값). 넘으면 글만 올린다
_SMILE = "E02"  # 걷기, 점프, 서기가 모두 웃는 얼굴이다 (DESIGN.md 의 `자세와 표정`)
# 키를 삭제하면 환영한 기록도 지워진다. 지우고 다시 참여하기를 되풀이해도 채널에는 하루 한 번만 올린다.
_ONCE_A_DAY = cooldowns.ComponentCooldown(86400.0)
# 껐다 켜기를 되풀이해도 채널의 첫 글은 하루 한 번이다.
_OPENED_TODAY = cooldowns.ComponentCooldown(86400.0, key=cooldowns.per_guild)
_NAMES = 3  # 첫 글에 이름을 모두 적는 인원


async def greet(deps: Deps, interaction: discord.Interaction) -> None:
    """방금 참여한 사람을 환영한다. 실패해도 그 사람의 화면은 그대로다."""
    try:
        with drawing.patient():
            await _greet(deps, interaction)
    except Exception:
        log.exception("새 친구 환영 실패 (guild=%s)", interaction.guild_id)


async def _greet(deps: Deps, interaction: discord.Interaction) -> None:
    sf, guild_id = deps.session_factory, interaction.guild_id
    # 먼저 적는다. 발송이 실패해도, 채널을 나중에 골라도 다시 알리지 않는다.
    if not await service.welcome(sf, guild_id, interaction.user.id):
        return
    again = _ONCE_A_DAY.retry_after(interaction) is not None
    channels = await service.enabled_channels(sf, guild_id)
    if not channels or switches.is_off("news"):
        return
    pair = await _try_first_pair(deps, interaction)
    if (
        again and pair is None
    ):  # 첫 비교 카드는 서버에 한 번뿐이라 그날 다시 온 사람이어도 올린다
        return

    title = pick_title(guild_id, "newcomer", texts.NEWCOMER)
    title = title.format(name=safe_name(interaction.user.display_name))
    if pair is None:
        as_of, files = await _hello(deps, interaction)
        message = Message(
            title,
            (texts.NEWCOMER_LINE,),
            as_of,
            files=files,
            compare=ids.compare_id("power", None),
            cheer=True,
        )
    else:
        world, screen = pair
        message = Message(
            title,
            (texts.NEWCOMER_PAIR,),
            screen.as_of,
            files=((_FILE, screen.picture),),
            compare=ids.compare_id("power", world),
            cheer=True,
        )
    await _send(interaction.client, deps, channels, [message])


async def open_channel(deps: Deps, interaction: discord.Interaction) -> None:
    """소식이 올라가지 않던 서버에서 방금 고른 채널의 첫 글(#286). 실패해도 고른 채널은 그대로다."""
    try:
        with drawing.patient():
            await _open_channel(deps, interaction)
    except Exception:
        log.exception("소식 채널의 첫 글 실패 (guild=%s)", interaction.guild_id)


async def _open_channel(deps: Deps, interaction: discord.Interaction) -> None:
    sf, guild = deps.session_factory, interaction.guild
    if switches.is_off("news"):  # 서버 설정은 늘 열려 있어 여기서 본다
        return
    if not await service.enabled_channels(sf, guild.id):  # 고른 채널이 거절됐다
        return
    people = await data.participants(deps, guild)
    here = {p.discord_user_id: p.owner for world in people.values() for p in world}
    joined = await participant_ids(sf, guild.id)
    names = [safe_name(here[user]) for user in joined if user in here]
    if not names or _OPENED_TODAY.retry_after(interaction) is not None:
        return
    if len(names) > _NAMES:
        who = texts.NEWS_OPENED_MANY.format(name=names[0], count=len(names) - 1)
    else:
        listed = ", ".join(f"{name} 님" for name in names)
        who = texts.NEWS_OPENED_WHO.format(names=listed)
    world, screen = await _try_first_pair(deps, interaction) or (None, None)
    message = Message(
        texts.NEWS_OPENED,
        (who, texts.NEWS_OPENED_PAIR) if screen else (who,),
        screen and screen.as_of,
        files=((_FILE, screen.picture),) if screen else (),
        compare=ids.compare_id("power", world),
        bundled=True,
    )
    # 그리는 사이 채널을 또 바꿨을 수 있다
    channels = await service.enabled_channels(sf, guild.id)
    await _send(interaction.client, deps, channels, [message])


async def _hello(
    deps: Deps, interaction: discord.Interaction
) -> tuple[datetime | None, tuple[tuple[str, bytes], ...]]:
    """(값의 시각, 새 친구 카드의 첨부). 카드 때문에 환영이 늦어지거나 빠지지 않는다."""
    try:
        async with asyncio.timeout(_CARD_LIMIT):
            found = await _own_card(deps, interaction)
    except Exception:
        guild_id = interaction.guild_id
        log.warning("새 친구 카드를 그리지 못함 (guild=%s)", guild_id, exc_info=True)
        found = None
    if found is None:
        return None, ()
    as_of, card = found
    return as_of, (("newcomer.webp", card),)


async def _own_card(
    deps: Deps, interaction: discord.Interaction
) -> tuple[datetime, bytes] | None:
    """방금 참여한 사람의 카드. 대표 캐릭터가 없거나 레벨이나 그림을 못 받으면 None."""
    people, me = await data.participants(deps, interaction.guild), interaction.user
    mine = (
        (world, player)
        for world in Realm  # 본서버 먼저
        for player in people[world]
        if player.discord_user_id == me.id
    )
    world, player = next(mine, (None, None))
    if player is None:
        return None
    got = await data.refresh(deps, player, "level")
    if not isinstance(got.value, data.Level):
        return None
    nexon, url, motion = deps.nexon, got.value.image_url, deps.config.card_motion
    image, jump, walk = await asyncio.gather(
        pose_image(nexon, url, "A00", _SMILE),
        pose_image(nexon, url if motion else None, "A06", _SMILE),
        walk_frames(nexon, url if motion else None, _SMILE),
    )
    if load_character(image) is None:
        return None
    card = await drawing.draw(
        render_newcomer,
        me.display_name,
        player.nickname,
        got.value.entry.level,
        image=image,
        walk=walk,
        jump=jump,
        badge=world.value if world is Realm.CHALLENGERS else None,
        motion=motion,
    )
    return got.at, card


async def _try_first_pair(
    deps: Deps, interaction: discord.Interaction
) -> tuple[Realm, Screen] | None:
    """`_first_pair`. 카드 때문에 글을 버리지 않는다."""
    try:
        return await _first_pair(deps, interaction)
    except Exception:
        guild_id = interaction.guild_id
        log.warning("첫 비교 카드를 그리지 못함 (guild=%s)", guild_id, exc_info=True)
        return None


async def _first_pair(
    deps: Deps, interaction: discord.Interaction
) -> tuple[Realm, Screen] | None:
    """참여자가 둘뿐인 서버의 첫 비교 카드. 이미 올렸거나 둘의 값이 다 있지 않으면 None."""
    if switches.is_off("compare"):
        return None
    people = await data.participants(deps, interaction.guild)
    users = {p.discord_user_id for players in people.values() for p in players}
    world = next((world for world in Realm if len(people[world]) == 2), None)
    if len(users) != 2 or world is None:
        return None
    # 참여한 사람의 화면이 방금 받은 값을 쓴다. 그 화면이 실패했을 때만 여기서 받는다.
    await asyncio.gather(*(data.refresh(deps, p, power.KEY) for p in people[world]))
    ctx = Context(deps, interaction, people, world, only=tuple(users), public=True)
    screen = await power.build(ctx)
    if len(screen.cast) < 2 or screen.outage:
        return None
    if not await service.mark_first_pair(deps.session_factory, interaction.guild_id):
        return None
    return world, screen
