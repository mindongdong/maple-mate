"""강화 운 분야 — 최근 1년 스타포스 운의 시상대 (#117, #400)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace

import discord

from ...bot import status, texts
from ...bot.cooldowns import HISTORY_PER
from ...bot.embeds import Mate
from ...bot.status import Missing
from ...history.luck import State
from ...onboarding.start import settings_button
from ...registration.realm import Realm
from .. import cast, data, limits, luck_fill, luck_wait, solo
from ..context import Context, Notice, Player, Screen
from . import power

KEY = "luck"
LABEL = texts.LUCK
READY = True
WORLDS = False  # 스타포스 운은 계정의 운으로 본다


class Off(data.Nothing):
    """누른 사람이 이 서버의 강화 운을 껐다. 친구를 보려면 나도 나온다(ADR-0034 결정 8)."""

    @property
    def notice(self) -> Notice:
        ctx = self.ctx
        me = [p for p in ctx.hidden if p.discord_user_id == ctx.me and ctx.shows(p)]
        button = settings_button()
        button.style, button.row = discord.ButtonStyle.primary, 1
        embed = status.empty(texts.LUCK_OFF, mate=Mate.HELLO)
        return Notice(embed, [button], cast=me)


def check(ctx: Context) -> None:
    """강화 운을 볼 수 없으면 `data.Nothing`. 넥슨에 묻기 전에 부른다."""
    if any(p.discord_user_id == ctx.me for p in ctx.hidden):
        raise Off(ctx, ())
    if not any(map(ctx.shows, ctx.players)):  # 카드에 설 사람이 모두 껐다
        nobody = data.Nothing(ctx, _left_out(ctx))
        nobody.text = nobody.text or texts.LUCK_ALL_OFF
        raise nobody


def _left_out(ctx: Context) -> list[tuple[str, Missing]]:
    """둘이 선 카드에서만 끈 사람의 이름을 적는다."""
    off = [p for p in ctx.hidden if p.discord_user_id in ctx.only]
    return [(p.owner, Missing.LUCK_OFF) for p in off]


async def build(ctx: Context) -> Screen:
    check(ctx)
    loaded = await load(ctx)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: luck.value for p, luck in loaded.values.items()})
    if ctx.only:
        stands, cells = cast.pair(places, ctx.only), []
    else:
        stands = cast.podium(places)
        cells = cast.below(places, ctx.me, len(ctx.players))
    shown = [p.player for p in (*stands, *cells)]
    values = (await data.with_images(ctx, loaded, shown)).values
    if len(stands) == 1:
        [only] = stands
        luck = values[only.player]
        picture = await solo.draw(
            ctx, only.player, luck.image_url, label(luck), title=LABEL, sub=sub(luck)
        )
    else:
        picture = await power.draw(
            ctx,
            values,
            stands,
            cells,
            title=LABEL,
            label=label,
            behind=behind,
            lead=lead,
            sub=sub,
            cell=cell,
        )
    mine = [p for p in cells if p.player.discord_user_id == ctx.me]
    return Screen(
        picture,
        cast=[p.player for p in (*stands, *mine)],
        missing=[*loaded.missing, *_left_out(ctx)],
        as_of=loaded.as_of,
        percent=loaded.percent,
        outage=loaded.outage,
    )


async def load(ctx: Context) -> data.Loaded:
    """참여자들의 값. 설 사람이 모두 강화하지 않았거나, 적게 했거나, 받는 중이면 이름을 적지 않는다.

    내 지난 기록을 받는 중이면 `luck_wait.Waiting`.
    """
    me = next((p for p in ctx.players if p.discord_user_id == ctx.me), None)
    if me and not ctx.shows(me):
        me = None
    try:
        loaded = await _load(ctx)
        missing, percent = await _so_far(ctx, loaded.missing, loaded.filling)
        return replace(loaded, missing=missing, percent=percent)
    except limits.TooSoon:
        if me is None or data.knows(KEY, me) or not ctx.deps.config.luck_backfill:
            raise
        raise await luck_wait.begin(ctx, me) from None  # 방금 다 받아 계산할 차례다
    except data.Nothing as exc:
        if me in exc.filling and ctx.deps.config.luck_backfill:
            raise await luck_wait.begin(ctx, me) from None
        exc.missing, percent = await _so_far(ctx, exc.missing, exc.filling)
        exc.text = "\n".join(status.missing_lines(exc.missing, percent))
        # 받지 못한 사람에게는 기록이 있을 수 있어 이유를 그대로 적는다.
        reasons = {why for _, why in exc.missing}
        if len(exc.missing) > 1 and reasons <= {Missing.NO_HISTORY, Missing.FEW_TRIES}:
            if Missing.FEW_TRIES not in reasons:
                exc.text = texts.LUCK_NOBODY
            elif not ctx.only:  # 두 사람 카드면 순위에 다른 친구가 있을 수 있다
                exc.text = texts.LUCK_FEW_TRIES
        elif reasons == {Missing.LOADING} and len(exc.missing) > 1 and not ctx.only:
            exc.text = texts.LUCK_LOADING
        raise


async def _load(ctx: Context) -> data.Loaded:
    try:
        return await data.load(ctx, KEY, HISTORY_PER)
    finally:  # 지난 기록이 모자란 사람은 다음 회차를 기다리지 않고 바로 받기 시작한다
        for player, why in data.left_out(ctx, KEY).items():
            if why is Missing.LOADING:
                luck_fill.start(ctx.deps, player.discord_user_id)


async def _so_far(
    ctx: Context, missing: Sequence[tuple[str, Missing]], filling: Sequence[Player]
) -> tuple[Sequence[tuple[str, Missing]], int | None]:
    """받는 중인 친구에서 내일 이어 받을 사람을 가르고, 받는 중인 사람이 하나면 그 퍼센트를 함께 준다."""
    if not filling or not ctx.deps.config.luck_backfill:
        return missing, None
    got = await luck_fill.progress(ctx.deps, [p.discord_user_id for p in filling])
    going, lines = [], [line for line in missing if line[1] is not Missing.LOADING]
    for player in filling:
        so_far = got.get(player.discord_user_id)
        limited = so_far and so_far.state is State.LIMITED
        lines.append((player.owner, Missing.LIMITED if limited else Missing.LOADING))
        going += [] if limited else [so_far]
    return lines, going[0].percent if len(going) == 1 and going[0] else None


def merge_worlds(ctx: Context) -> Context:
    """어느 월드에서 열어도 두 월드의 참여자가 모두 나온다. 둘 다 있는 사람은 본서버 대표로 선다.

    강화 운을 끈 사람은 뺀다. 그 뒤로는 값을 묻지도, 인원으로 세지도 않는다.
    """
    everyone = {
        player.discord_user_id: player
        for world in (Realm.CHALLENGERS, Realm.MAIN)
        for player in ctx.people[world]
    }
    shown = [p for p in everyone.values() if p.luck_shown]
    hidden = [p for p in everyone.values() if not p.luck_shown]
    people = dict.fromkeys(ctx.people, shown)
    return replace(ctx, people=people, hidden=hidden, note=texts.LUCK_NOTE)


def label(luck: data.Luck) -> str:
    """`luck.value` 는 100 − `상위 N%` 의 N."""
    top = 100 - luck.value
    if top == 0:
        return texts.LUCK_BEST
    return texts.LUCK_WORST if top == 100 else texts.LUCK_TOP.format(top=top)


def _counted(text: str, luck: data.Luck, most: int) -> str:
    tries, wins = (
        f"{value:,}" if value <= most else f"{most:,}+"
        for value in (luck.tries, luck.wins)
    )
    return text.format(tries=tries, wins=wins)


def sub(luck: data.Luck) -> str:
    """단상과 한 명 카드의 값 아래에 적는 성공 횟수."""
    return _counted(texts.LUCK_WINS, luck, 9999)


def listed(luck: data.Luck) -> str:
    """전체 순위 목록의 것. 네 자리면 별명이 두 글자도 남지 않는다."""
    return _counted(texts.LUCK_WINS, luck, 999)


def cell(luck: data.Luck) -> str:
    """시상대 밑의 좁은 칸의 것. 네 자리 둘은 칸을 넘는다."""
    return _counted(texts.LUCK_WINS_SHORT, luck, 999)


def behind(ahead: int, other: int) -> str:
    """시상대에는 차이 대신 성공 횟수를 적는다(`sub`)."""
    return ""


def lead(ahead: cast.Place, other: cast.Place) -> tuple[str, str]:
    """`34%p` 와 `서준 님의 운이 더 좋아요`. 양 끝의 `1% 미만` 과 `99% 초과` 는 1과 99로 센다."""
    if ahead.value == other.value:
        return texts.COMPARE_TIED, ""
    top, low = (min(max(place.value, 1), 99) for place in (ahead, other))
    return f"{top - low}%p" if top > low else "", texts.PAIR_LUCK
