"""강화 운 분야 — 최근 7일 스타포스 운의 시상대 (#117)."""

from __future__ import annotations

from dataclasses import replace

from ...bot import texts
from ...bot.cooldowns import HISTORY_PER
from ...bot.status import Missing
from ...registration.realm import Realm
from .. import cast, data, solo
from ..context import Context, Screen
from . import power

KEY = "luck"
LABEL = "강화 운"
READY = True
WORLDS = False  # 기록에 월드가 없는 것이 있어 계정 전체를 합친다


async def build(ctx: Context) -> Screen:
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
            ctx, only.player, luck.image_url, label(luck), title=LABEL
        )
    else:
        picture = await power.draw(
            ctx, values, stands, cells, title=LABEL, label=label, gap=gap
        )
    mine = [p for p in cells if p.player.discord_user_id == ctx.me]
    return Screen(
        picture,
        cast=[p.player for p in (*stands, *mine)],
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
    )


async def load(ctx: Context) -> data.Loaded:
    """참여자들의 값. 설 사람이 아무도 기록이 없으면 이름을 적지 않는다."""
    try:
        return await data.load(ctx, KEY, HISTORY_PER)
    except data.Nothing as exc:
        # 받지 못한 사람에게는 기록이 있을 수 있어 이유를 그대로 적는다.
        if len(exc.missing) > 1 and {why for _, why in exc.missing} == {
            Missing.NO_HISTORY
        }:
            exc.text = texts.LUCK_NOBODY
        raise


def merge_worlds(ctx: Context) -> Context:
    """어느 월드에서 열어도 두 월드의 참여자가 모두 나온다. 둘 다 있는 사람은 본서버 대표로 선다."""
    everyone = {
        player.discord_user_id: player
        for world in (Realm.CHALLENGERS, Realm.MAIN)
        for player in ctx.people[world]
    }
    people = dict.fromkeys(ctx.people, list(everyone.values()))
    return replace(ctx, people=people, note=texts.LUCK_NOTE)


def label(luck: data.Luck) -> str:
    """`luck.value` 는 100 − `상위 N%` 의 N."""
    top = 100 - luck.value
    if top == 0:
        return texts.LUCK_BEST
    return texts.LUCK_WORST if top == 100 else texts.LUCK_TOP.format(top=top)


def gap(ahead: int, behind: int) -> str:
    """운은 차이를 적지 않는다. 같을 때만 알린다."""
    return texts.COMPARE_TIED if ahead == behind else ""
