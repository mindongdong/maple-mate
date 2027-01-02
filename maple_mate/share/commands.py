"""`링크로 공유하기` 를 눌렀을 때 (#371, ADR-0038).

본인만 보는 답에 주소와 공유될 그림이 온다. 채널에는 아무것도 올라가지 않는다. 값과 이름이 나올 사람은 버튼이 달린
카드가 아니라 누른 때의 것이다. 값을 못 받으면 비교 화면과 같은 안내가 나온다(`respond`).
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from weakref import WeakValueDictionary

import discord

from ..bot import status, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.embeds import append_source, format_footer, make_embed
from ..bot.scope import in_uninvited_guild
from ..compare import data, ids, item
from ..compare.context import Context, Notice
from ..compare.fields import enter, luck
from ..dependencies import Deps
from ..metrics import service as metrics
from ..news.rules import news_day
from ..nexon.client import KST
from ..onboarding.start import _safely, _screen, _show, settings_button
from ..registration.realm import Realm
from . import picture, service
from .picture import Share

PAGE = "https://maplemate.site/s/{code}"
SEND = "#send"  # 붙이면 보내는 화면이 열린다(#368)
REMOVE_ID = "mm:unshare:"  # 뒤에 링크의 코드가 붙는다

# 임시값. 수는 `texts.SHARE_ENOUGH` 에도 있다
DAILY = 10  # 한 사람이 하루에 만드는 링크. 하루는 소식처럼 08:00 에 바뀐다
OPENED = 20  # 한 사람이 열어 둘 수 있는 링크
SAME_FOR = timedelta(minutes=5)  # 같은 것을 다시 누르면 앞의 링크를 주는 동안

_Key = tuple[int, int, str, Realm, str | None]  # 서버, 유저, 분야, 월드, 부위


@dataclass(frozen=True)
class _Made:
    code: str
    share: Share
    shown: frozenset[int]  # 만들 때 이름이 나오기로 한 참여자
    as_of: datetime
    at: datetime


# 셋 다 메모리에만 둔다. 재시작으로 사라지면 그날 더 만들 수 있고, 같은 것을 눌러도 새 링크가 생긴다.
_count: Counter[tuple[date, int]] = Counter()  # (날, 유저) → 만든 수
_recent: dict[_Key, _Made] = {}
# 여러 카드에서 함께 눌러도 한도를 넘거나 같은 링크가 둘 생기지 않는다
_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()

# 그림과 글, 값의 시각. 공유할 것이 없으면 None
Draw = Callable[[], Awaitable[tuple[Share | None, datetime]]]


async def show(ctx: Context, values: list[str]) -> Notice | None:
    """`mm:share:c:<분야>:<월드>` 나 `mm:share:b:<월드>:<부위>`"""
    if not service.is_on(ctx.deps):  # 버튼이 나온 뒤에 껐다
        return Notice(status.empty(texts.SHARE_UNABLE))
    match values:
        case ["c", *rest] if (spot := ids.read_spot(rest)) is not None:
            return await _compare(ctx, *spot)
        case ["b", *rest] if (found := ids.read_brag(rest)) is not None:
            return await _brag(ctx, *found) if found[1] in item.SLOTS else None
    return None


async def _compare(ctx: Context, field: str, world: Realm | None) -> Notice:
    ctx = enter(replace(ctx, world=world or ctx.world), field)
    if field == luck.KEY:
        luck.check(ctx)
    if not any(p.discord_user_id == ctx.me for p in ctx.players):
        return _nothing()
    agreed = await service.shown_in(ctx.deps.session_factory, ctx.interaction.guild_id)
    shown = frozenset(agreed & {p.discord_user_id for p in ctx.players} - {ctx.me})

    async def draw() -> tuple[Share | None, datetime]:
        if field == luck.KEY:
            loaded = await luck.load(ctx)
        else:
            loaded = await data.load(ctx, field, SPEC_PER)
        _only_now(loaded)
        return await picture.of_compare(ctx, loaded, shown), loaded.as_of

    return await _make(ctx, field, None, shown, draw, metrics.Item.SHARE_COMPARE)


async def _brag(ctx: Context, world: Realm, slot: str) -> Notice:
    mine = item.players_of(ctx, world, [ctx.me])
    if not mine:
        return _nothing()
    ctx = replace(ctx, world=world, people={world: mine})

    async def draw() -> tuple[Share | None, datetime]:
        loaded = await data.load(ctx, "item", SPEC_PER)
        _only_now(loaded)
        worn = loaded.values[mine[0]]
        if item.SLOTS[slot] not in worn.slots:
            return None, loaded.as_of
        return await picture.of_brag(ctx, mine[0], slot, worn), loaded.as_of

    try:
        return await _make(
            ctx, service.BRAG, slot, frozenset(), draw, metrics.Item.SHARE_BRAG
        )
    except data.Nothing as exc:
        return exc.notice


def _only_now(loaded: data.Loaded) -> None:
    """지금 값이 아닌 것은 링크로 굳히지 않는다."""
    if loaded.outage:
        raise data.Unavailable(loaded.outage)


def _nothing() -> Notice:
    return Notice(status.empty(texts.SHARE_NOTHING))


async def _make(
    ctx: Context,
    field: str,
    slot: str | None,
    shown: frozenset[int],
    draw: Draw,
    counted: metrics.Item,
) -> Notice:
    """앞의 링크를 다시 주거나, 한도를 보고 새로 만든다. 만들지 못한 것은 하루의 수에 세지 않는다."""
    sf, me, guild_id = ctx.deps.session_factory, ctx.me, ctx.interaction.guild_id
    now = ctx.interaction.created_at
    key = guild_id, me, field, ctx.world, slot
    lock = _locks.setdefault(me, asyncio.Lock())
    async with lock:
        for old in [k for k, made in _recent.items() if now - made.at >= SAME_FOR]:
            del _recent[old]
        before = _recent.get(key)
        if before and before.shown == shown and await service.is_open(sf, before.code):
            return _answer(before)

        today = news_day(now.astimezone(KST)), me
        for old in [k for k in _count if k[0] < today[0]]:
            del _count[old]
        if _count[today] >= DAILY:
            return Notice(status.empty(texts.SHARE_ENOUGH))
        if await service.count_open(sf, me) >= OPENED:
            return Notice(status.empty(texts.SHARE_FULL), [settings_button()])
        share, as_of = await draw()
        if share is None:
            return _nothing()
        code = await service.create(
            ctx.deps,
            share,
            guild_id=guild_id,
            user_id=me,
            field=field,
            realm=ctx.world,
            slot=slot,
            as_of=as_of,
        )
        if code is None:
            return Notice(status.error(texts.SHARE_UNABLE), retry=True)
        _count[today] += 1
        made = _recent[key] = _Made(code, share, shown, as_of, now)
    return replace(_answer(made), counted=counted)


def _answer(made: _Made) -> Notice:
    """본문에는 주소만 둔다. 휴대폰에서 메시지를 복사하면 주소만 남는다."""
    url, share = PAGE.format(code=made.code), made.share
    about = [texts.SHARE_MADE_SHOWN] if share.friends else []
    about += [texts.SHARE_MADE_HIDDEN] if share.hidden else []
    lines = [texts.SHARE_MADE, ". ".join(about), texts.SHARE_MADE_WHERE]
    embed = make_embed(
        texts.SHARE_MADE_TITLE,
        "\n".join(filter(None, lines)),
        footer=append_source(format_footer(made.as_of, datetime.now(KST))),
    )
    remove = discord.ui.Button(
        label=texts.SHARE_REMOVE,
        custom_id=f"{REMOVE_ID}{made.code}",
        style=discord.ButtonStyle.secondary,
    )
    send = discord.ui.Button(label=texts.SHARE_SEND, url=f"{url}{SEND}")
    return Notice(embed, [send, remove], content=url, picture=share.card)


# ── 지우기 ──────────────────────────────────────────────────────────────────


async def _remove(code: str, deps: Deps, interaction: discord.Interaction) -> None:
    removed = await service.remove(deps.session_factory, interaction.user.id, [code])
    text = texts.SHARE_REMOVED if removed else texts.SHARE_GONE
    await _show(interaction, _screen(status.empty(text)))
    if removed:
        await metrics.count(deps.session_factory, metrics.Item.SHARE_CLOSED)


async def handle_component(interaction: discord.Interaction) -> None:
    """`링크 지우기`. 만든 사람만 된다. 참여했는지, 공유 링크가 켜져 있는지는 보지 않는다. 지우는 것은 늘 된다."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    if not custom_id.startswith(REMOVE_ID) or interaction.guild_id is None:
        return
    if in_uninvited_guild(interaction):
        return
    code = custom_id.removeprefix(REMOVE_ID)
    # 실패하면 내 설정의 공유 링크에서 지우게 한다. 코드가 든 id 는 로그에 남아 넘기지 않는다
    await _safely(interaction, partial(_remove, code), "mm:me:share")
