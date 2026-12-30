"""둘이 선 카드 — 우클릭 `나와 비교` (#114).

두 사람은 버튼에 담겨 있어 누가 눌러도 같다. 누를 때마다 아직 이 서버의 참여자인지 다시 본다.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace

import discord

from ..bot import status, texts
from ..bot.embeds import Mate
from ..bot.names import safe_name
from ..registration.realm import Realm
from . import data, ids, item, solo
from .context import Context, Notice, Screen
from .fields import FIELDS, enter


async def meet(ctx: Context, member: discord.Member) -> Screen | Notice:
    """나와 고른 친구의 첫 화면."""
    if member.id == ctx.me:
        return Notice(status.empty(texts.PAIR_SELF))
    if member.bot:
        return Notice(status.empty(texts.PAIR_BOT))
    if not _worlds(ctx, (member.id,)):
        # 키 없음, 동의 전, 키 무효를 가르지 않는다 — 고른 사람의 상태가 새지 않게.
        embed = status.empty(texts.PAIR_NOT_JOINED, mate=Mate.HELLO)
        return Notice(embed, [solo.invite_button()])
    users = ctx.me, member.id
    worlds = _worlds(ctx, users)
    if not worlds:
        who = safe_name(member.display_name)
        return Notice(status.empty(texts.PAIR_NO_SHARED_WORLD.format(who=who)))
    return await draw(ctx, users, "power", worlds[0])


async def show(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:pair:<분야>:<월드>:<ID들>`"""
    spot, users = ids.read_spot(values[:2]), ids.unpack_users(":".join(values[2:]))
    if spot is None or users is None or len(users) != 2 or users[0] == users[1]:
        return None
    worlds = _worlds(ctx, users)
    if not worlds:
        return Notice(status.empty(texts.PAIR_GONE))
    key, world = spot
    return await draw(ctx, tuple(users), key, world if world in worlds else worlds[0])


async def draw(
    ctx: Context, users: tuple[int, int], key: str, world: Realm
) -> Screen | Notice:
    """둘 다 이 월드의 참여자여야 한다."""
    field = FIELDS[key] if FIELDS[key].READY else FIELDS["power"]
    ctx = enter(replace(ctx, world=world, only=users), field.KEY)
    try:
        screen = await field.build(ctx)
    except data.Nothing as exc:
        screen = exc.notice
    return replace(screen, buttons=[*_buttons(ctx, screen), *screen.buttons])


def _worlds(ctx: Context, users: tuple[int, ...] | list[int]) -> list[Realm]:
    """이 사람들이 모두 참여자로 있는 월드. 본서버가 먼저다."""
    return [
        world
        for world in Realm
        if {*users} <= {p.discord_user_id for p in ctx.people[world]}
    ]


def _buttons(ctx: Context, screen: Screen | Notice) -> Iterator[discord.ui.Button]:
    """`/비교` 와 같은 줄(`respond.buttons`)에서 전체 순위만 없다."""

    def made(label: str, key: str, world: Realm, *, row: int = 0) -> discord.ui.Button:
        now = row == 0 and key == ctx.field and isinstance(screen, Screen)
        style = discord.ButtonStyle.primary if now else discord.ButtonStyle.secondary
        where = world if FIELDS[key].WORLDS else None
        custom_id = ids.pair_id(key, where, ctx.only)
        return discord.ui.Button(label=label, custom_id=custom_id, style=style, row=row)

    for field in FIELDS.values():
        if field.READY:
            yield made(field.LABEL, field.KEY, ctx.world)
    if button := item.button(ctx, screen):
        yield button
    if FIELDS[ctx.field].WORLDS:
        for world in _worlds(ctx, ctx.only):
            if world is not ctx.world:
                yield made(world.value, ctx.field, world, row=1)
