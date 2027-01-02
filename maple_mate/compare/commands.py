"""`/비교` 명령과 그 버튼, 유저 우클릭 `나와 비교` (ADR-0034, #112, #114)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import partial

import discord
from discord import app_commands

from .. import switches
from ..bot import status, texts
from ..bot.old_buttons import OLD
from ..bot.scope import in_uninvited_guild
from ..dependencies import Deps
from ..metrics import service as metrics
from ..onboarding.key_notice import show_merge_notice
from ..registration.realm import Realm
from ..settings.notices import show_stops
from ..share import commands as share
from . import (
    brag,
    data,
    gate,
    gear,
    graph,
    ids,
    item,
    item_detail,
    pair,
    rank,
    respond,
    solo,
)
from .context import Context, Notice, Screen
from .fields import FIELDS, enter

Route = Callable[[Context, list[str]], Awaitable[Screen | Notice | None]]

_FIRST = ["power", "-"]  # 첫 화면은 내 월드의 전투력


async def _compare(ctx: Context, values: list[str]) -> Screen | Notice | None:
    """`mm:compare:<분야>:<월드>`"""
    spot = ids.read_spot(values)
    if spot is None:
        return None
    key, world = spot
    ctx = replace(ctx, world=world if ctx.people.get(world) else ctx.world)
    if not FIELDS[key].READY or solo.alone(enter(ctx, key)):
        key = "power"
    ctx = enter(ctx, key)
    screen = await FIELDS[ctx.field].build(ctx)
    return replace(screen, buttons=respond.buttons(ctx, screen))


# custom_id 의 화면 → 그리는 함수. 그릴 수 없는 값이면 None 을 준다.
_ROUTES: dict[str, Route] = {
    "compare": _compare,
    "rank": rank.show,
    "graph": graph.show,
    "pair": pair.show,
    "item": item.show,
    "info": item_detail.show,
    "gear": gear.show,
    "brag": brag.show,
    "invite": solo.invite,
    "share": share.show,
}


async def _open(
    deps: Deps, interaction: discord.Interaction, route: Route, values: list[str]
) -> Screen | Notice:
    people = await data.participants(deps, interaction.guild)
    ctx = Context(deps, interaction, people, _my_world(people, interaction.user.id))
    if notice := await gate.check(ctx):
        return notice
    gone = OLD in interaction.extras
    result = await route(ctx, values)
    if result is None:
        gone, result = True, await _compare(ctx, _FIRST)
    if gone and isinstance(result, Screen):  # 없어진 버튼은 본인에게만 연다
        return replace(result, private=True)
    return result


def _my_world(people, me: int) -> Realm:
    """내 캐릭터가 있는 쪽, 둘 다면 본서버. 어디에도 없으면 참여자가 있는 쪽."""
    for has in (lambda ps: any(p.discord_user_id == me for p in ps), bool):
        for world in (Realm.MAIN, Realm.CHALLENGERS):
            if has(people[world]):
                return world
    return Realm.MAIN


async def handle_compare(deps: Deps, interaction: discord.Interaction) -> None:
    await respond.post(interaction, partial(_open, deps, interaction, _compare, _FIRST))
    await show_merge_notice(deps, interaction)
    await show_stops(deps, interaction)
    await metrics.count(deps.session_factory, metrics.Item.COMPARE)


async def fill_compare(deps: Deps, interaction: discord.Interaction) -> None:
    """본인만 보는 `불러오는 중` 자리에 첫 화면을 채운다 — 참여한 직후."""

    async def draw() -> Screen | Notice:
        if switches.is_off("compare"):  # 시작하기에서 이어져 관문을 지나지 않았다
            return Notice(status.notice(texts.PAUSED), retry=True)
        return await _open(deps, interaction, _compare, _FIRST)

    await respond.fill(interaction, draw)


async def handle_versus(
    deps: Deps, interaction: discord.Interaction, member: discord.Member
) -> None:
    """우클릭 `나와 비교`."""

    async def meet(ctx: Context, values: list[str]) -> Screen | Notice:
        return await pair.meet(ctx, member)

    users = interaction.user.id, member.id
    interaction.extras["retry"] = ids.pair_id("power", None, users)
    await respond.post(interaction, partial(_open, deps, interaction, meet, []))


async def handle_component(interaction: discord.Interaction) -> None:
    """비교 화면의 버튼이면 처리한다(그 외 컴포넌트는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    screen, values = ids.split(custom_id) or ("", [])
    route = _ROUTES.get(screen)
    if route is None or interaction.guild is None or in_uninvited_guild(interaction):
        return
    deps: Deps = interaction.client.deps  # type: ignore[attr-defined]
    # `자세히` 는 보던 화면을 두고 새 메시지로 연다. 그 안의 친구 넘기기(차례가 붙는다)와 `다시 시도` 는 그 메시지를 바꾼다.
    # `자랑하기`, `친구 초대하기`, `링크로 공유하기` 도 보던 화면을 두고 새 메시지로 답한다.
    apart = screen in ("brag", "share") or custom_id == "mm:invite"
    apart = apart or (screen == "info" and len(values) < 6)
    apart = apart and not ids.is_retry(custom_id)
    # `자세히` 는 본인만 보는 화면이라 채널의 카드를 바꾸지 않는다.
    apart = apart or (screen == "info" and not interaction.message.flags.ephemeral)
    if screen == "gear":
        values = ids.stamp(values, interaction.message.created_at)
        interaction.extras["retry"] = ":".join(["mm", screen, *values])
    draw = partial(_open, deps, interaction, route, values)
    after = None
    if screen == "share":
        # 강화 운을 다 받은 뒤에 링크가 저절로 생기지 않고 순위 카드가 나온다
        after = (
            ids.compare_id("luck", None),
            partial(_open, deps, interaction, _compare, ["luck", "-"]),
        )
    await respond.click(interaction, draw, apart=apart, after=after)


def setup(bot: discord.Client) -> None:
    deps: Deps = bot.deps  # type: ignore[attr-defined]

    @bot.tree.command(  # type: ignore[attr-defined]
        name="비교", description="이 서버 친구들과 전투력, 레벨, 강화 운 비교"
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def compare_command(interaction: discord.Interaction) -> None:
        await handle_compare(deps, interaction)

    @bot.tree.context_menu(name="나와 비교")  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    async def versus_menu(interaction: discord.Interaction, member: discord.Member):
        await handle_versus(deps, interaction, member)
