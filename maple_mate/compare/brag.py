"""아이템 자랑하기 (#293). 본인만 보는 화면에서 누르면 내 장비 하나가 큰 카드로 채널에 올라간다.

채널에 공개로 올라가는 글이다. 그래서 누른 사람의 것만, 그 채널에 글을 쓸 수 있는 사람만, 하루 몇 장까지만 올린다.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Sequence
from dataclasses import replace
from datetime import date

import discord

from ..bot import status, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.item_brag_card import render_brag
from ..bot.names import with_object
from ..character.motion import pose_image
from ..metrics import service as metrics
from ..news.messages import Message
from ..news.rules import news_day
from ..nexon.client import KST
from ..registration.realm import Realm, realm_of
from . import data, ids, item, limits
from .context import Context, Notice, Player

DAILY = 3  # 한 사람이 한 채널에 하루에 올리는 자랑. 임시값이다(`texts.BRAG_ENOUGH` 에도 있다)
# (날, 채널, 유저) → 올린 수. 재시작으로 사라지면 그날 더 올릴 수 있다.
_posted: Counter[tuple[date, int, int]] = Counter()


def button(
    ctx: Context,
    slot: str,
    mine: Sequence[Player],
    loaded: data.Loaded,
    *,
    primary: bool = False,
) -> discord.ui.Button | None:
    """`내 모자 자랑하기`. 내가 그 부위를 꼈고, 지금 값이고, 이 채널에 글을 쓸 수 있을 때만 있다. mine = 나.

    이 버튼을 놓는 화면은 카드 밑에 `texts.BRAG_BEFORE` 를 함께 적는다. 누르면 바로 올라가기 때문이다.
    """
    worn = loaded.values.get(mine[0]) if mine else None
    if (
        worn is None
        or loaded.outage
        or item.SLOTS[slot] not in worn.slots
        or not _can_write(ctx.interaction)
    ):
        return None
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(
        label=texts.BRAG_BUTTON.format(part=item.part(item.SLOTS[slot])),
        custom_id=ids.brag_id(realm_of(mine[0].world), slot),
        style=style,
        row=1,
    )


async def show(ctx: Context, values: list[str]) -> Notice | None:
    """`mm:brag:<월드>:<부위>` — 누른 사람의 장비를 채널에 올리고, 올렸다고 본인에게 알린다."""
    world, slot = ids.read_brag(values) or (None, "")
    mine = item.players_of(ctx, world, [ctx.me]) if slot in item.SLOTS else []
    if not mine:
        return None
    interaction = ctx.interaction
    if not _can_write(interaction):  # 버튼이 나온 뒤에 권한을 잃었다
        return Notice(status.empty(texts.BRAG_CLOSED))
    ctx = replace(ctx, world=world, people={world: mine})
    try:
        loaded = await data.load(ctx, "item", SPEC_PER)
    except data.Nothing as exc:
        return exc.notice
    if loaded.outage:  # 지금 값이 아닌 것은 올리지 않는다
        raise data.Unavailable(loaded.outage)
    if item.SLOTS[slot] not in loaded.values[mine[0]].slots:
        return Notice(status.empty(texts.BRAG_NOT_WORN))

    today = news_day(interaction.created_at.astimezone(KST))
    for old in [key for key in _posted if key[0] < today]:
        del _posted[old]
    key = today, interaction.channel_id, ctx.me
    if _posted[key] >= DAILY:
        return Notice(status.empty(texts.BRAG_ENOUGH))
    if (left := limits.post(interaction)) is not None:
        raise limits.TooSoon(left)
    _posted[key] += 1  # 보내기 전에 센다 — 여러 화면에서 함께 눌러도 넘지 않는다
    try:
        await _post(ctx, mine[0], slot, loaded)
    except Exception:
        _posted[key] -= 1
        raise
    return Notice(status.empty(texts.BRAG_POSTED), counted=metrics.Item.BRAG)


async def _post(ctx: Context, me: Player, slot: str, loaded: data.Loaded) -> None:
    """소식과 같은 모양의 글. 디스코드의 답이라 봇 권한이 더 필요하지 않다."""
    worn, name = loaded.values[me], item.SLOTS[slot]
    public = replace(ctx, public=True)  # `(나)` 를 적지 않는다
    face, person = await asyncio.gather(
        _cheering(ctx, me), item.wearer(public, me, worn, slot)
    )
    picture = await asyncio.to_thread(
        render_brag,
        replace(person, image=face),
        challengers=ctx.world is Realm.CHALLENGERS,
    )
    title = texts.BRAG.format(
        who=item.who([me.owner]), part=with_object(item.part(name))
    )
    message = Message(title, as_of=loaded.as_of, files=(("brag.png", picture),))
    view = discord.ui.View()
    gear_id = ids.gear_id(
        ctx.world, me.discord_user_id, "b", me.ocid, worn.slots[name].item_name
    )
    style = discord.ButtonStyle.primary
    view.add_item(
        discord.ui.Button(label=texts.NEWS_GEAR, custom_id=gear_id, style=style)
    )
    await ctx.interaction.followup.send(
        content=message.to_content(),
        files=message.to_files(),
        view=view,
        allowed_mentions=discord.AllowedMentions.none(),
    )


async def _cheering(ctx: Context, me: Player) -> bytes | None:
    url = await data.image_url(ctx.deps, me)
    return await data.picture(pose_image(ctx.deps.nexon, url, "A00", "E09"), None)


def _can_write(interaction: discord.Interaction) -> bool:
    """누른 사람이 이 채널에 직접 글을 쓸 수 있는지.

    버튼의 답은 봇이 올려 디스코드가 막지 않는다. 보지 않으면 공지 전용 채널에 누구나 카드를 올린다.
    """
    may, channel = interaction.permissions, interaction.channel
    if not isinstance(channel, discord.Thread):
        return may.send_messages
    return may.send_messages_in_threads and (not channel.locked or may.manage_threads)
