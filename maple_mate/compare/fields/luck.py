"""강화 운 분야 — 최근 7일 스타포스 운의 시상대. 잠재는 등업 횟수만 별명 옆에 적는다 (#117)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

from ...bot import status, texts
from ...bot.cooldowns import HISTORY_PER
from ...bot.status import Missing
from ...registration.realm import Realm
from .. import cast, data, solo
from ..context import Context, Notice, Player, Screen
from . import power

KEY = "luck"
LABEL = "강화 운"
READY = True
WORLDS = False  # 기록에 월드가 없는 것이 있어 계정 전체를 합친다


async def build(ctx: Context) -> Screen | Notice:
    loaded = await load(ctx)
    if isinstance(loaded, Notice):
        return loaded
    places = cast.rank({p: luck.value for p, luck in loaded.values.items()})
    if ctx.only:
        stands, cells = cast.pair(places, ctx.only), []
    else:
        stands, cells = cast.podium(places), cast.below(places, ctx.me)
    shown = [p.player for p in (*stands, *cells)]
    values = (await data.with_images(ctx, loaded, shown)).values
    if len(stands) == 1:
        [only] = stands
        url, detail = values[only.player].image_url, owner(only.player, values)
        text = label(only.value)
        picture = await solo.draw(ctx, only, url, detail, texts.LUCK_LABEL, text)
    else:
        picture = await power.draw(
            ctx,
            values,
            stands,
            cells,
            label=label,
            owner=lambda player: owner(player, values),
            top=100,
        )
    mine = [p for p in cells if p.player.discord_user_id == ctx.me]
    return Screen(
        picture,
        cast=[p.player for p in (*stands, *mine)],
        missing=loaded.missing,
        as_of=loaded.as_of,
    )


async def load(ctx: Context) -> data.Loaded | Notice:
    """참여자들의 값. 설 사람이 아무도 기록이 없으면 본인에게만 보이는 안내."""
    try:
        return await data.load(ctx, KEY, HISTORY_PER)
    except data.Unavailable as exc:
        reasons = {why for _, why in exc.missing}
        if Missing.NO_HISTORY not in reasons:
            raise
        if len(reasons) == 1:
            text = texts.LUCK_NOBODY
        else:  # 받지 못한 사람에게는 기록이 있을 수 있다
            text = "\n".join(status.missing_lines(exc.missing))
        me = [p for p in ctx.players if p.discord_user_id == ctx.me]
        return Notice(status.empty(text), cast=me)


def merge_worlds(ctx: Context) -> Context:
    """어느 월드에서 열어도 두 월드의 참여자가 모두 나온다. 둘 다 있는 사람은 본서버 대표로 선다."""
    everyone = {
        player.discord_user_id: player
        for world in (Realm.CHALLENGERS, Realm.MAIN)
        for player in ctx.people[world]
    }
    people = dict.fromkeys(ctx.people, list(everyone.values()))
    return replace(ctx, people=people, note=texts.LUCK_BADGE)


def label(value: float) -> str:
    """value = 100 − `상위 N%` 의 N."""
    top = 100 - value
    if top == 0:
        return texts.LUCK_BEST
    return texts.LUCK_WORST if top == 100 else texts.LUCK_TOP.format(top=top)


def owner(player: Player, values: Mapping[Player, data.Luck]) -> str:
    """별명 줄. 횟수가 앞이라 별명이 길면 별명만 줄어든다."""
    count = values[player].tierups
    if not count:
        return player.owner
    return texts.LUCK_TIERUPS.format(count=count, owner=player.owner)
