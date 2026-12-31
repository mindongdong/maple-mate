"""경험치 그래프 (#270). 레벨 분야의 참여자 모두를 10명씩, 지난 7일이나 30일의 선으로 보여 준다.

지난 기록은 매일 10시 잡이 모아 둔 것만 읽는다. 화면을 열 때 채우려고 넥슨을 부르지 않는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta

import discord

from ..bot import drawing, texts
from ..bot.cooldowns import SPEC_PER
from ..bot.leaderboard_image import ExpEntry, Graph
from ..character.motion import pose_image
from ..leaderboard import service as exp
from ..metrics.service import Item
from ..news.messages import percent
from ..nexon.client import KST
from ..registration.realm import Realm
from . import cast, data, ids, rank
from .cast import RANKING
from .context import Context, Screen
from .fields import enter, level

_FEWEST = 2  # 혼자면 내 설정의 `내 캐릭터 레벨` 에서 본다


def button(ctx: Context) -> discord.ui.Button | None:
    if ctx.field != level.KEY or len(ctx.players) < _FEWEST:
        return None
    custom_id = ids.graph_id(ctx.world, exp.DEFAULT_PERIOD_DAYS, 0)
    return _button(texts.GRAPH_TITLE, custom_id, row=1)


async def show(ctx: Context, values: list[str]) -> Screen | None:
    """`mm:graph:<월드>:<기간>:<쪽>`. 소식에서 열었으면 끝에 `:news` 가 붙는다"""
    found = ids.read_graph(values)
    if found is None:
        return None
    world, period, page, news = found
    ctx = enter(replace(ctx, world=world or ctx.world), level.KEY)
    if len(ctx.players) < _FEWEST:  # 버튼이 나온 뒤에 인원이 줄었다
        return None
    loaded = await data.load(ctx, level.KEY, SPEC_PER)
    ctx = replace(ctx, stale=loaded.stale)
    places = cast.rank({p: got.value for p, got in loaded.values.items()})
    count, me = len(places), cast.index_of(places, ctx.me)
    page, mine = (rank.page_of(count, me, asked) for asked in (page, 0))
    entries = await _entries(ctx, loaded, places, period, page)
    marks = {"challengers": ctx.marks["challengers"], "stale": ctx.marks["stale"]}
    graph = Graph(entries, period=period, **marks)
    motion = ctx.deps.config.card_motion
    return Screen(
        await drawing.draw(graph.picture, motion=motion),
        cast=(),
        missing=loaded.missing,
        as_of=loaded.as_of,
        outage=loaded.outage,
        buttons=_buttons(ctx, period, page, mine, count, news),
        counted=Item.GRAPH_VIEW,
    )


async def _entries(
    ctx: Context,
    loaded: data.Loaded,
    places: Sequence[cast.Place],
    period: int,
    page: int,
) -> list[ExpEntry]:
    """이 쪽의 줄. 오른 순위는 다른 쪽까지 모두를 세야 맞아서 기록은 모두의 것을 읽는다."""
    today = datetime.now(KST).date()
    dates = exp.sample_dates(today - timedelta(days=1), period)
    whose = [(p.player.discord_user_id, p.player.ocid) for p in places]
    past = await exp.history_of(ctx.deps.session_factory, whose, dates)
    points = [
        [*past[key], (today, place.value)]
        for key, place in zip(whose, places, strict=True)
    ]
    climbed = exp.climbs(points, [p.rank for p in places])
    start = (page - 1) * RANKING
    shown = places[start : start + RANKING]
    faces = await asyncio.gather(*(_face(ctx, loaded, place) for place in shown))
    return [
        ExpEntry(
            name=place.player.owner,
            character=place.player.nickname,
            level=loaded.values[place.player].entry.level,
            percent=percent(loaded.values[place.player].entry),
            rank=place.rank,
            points=points[i],
            face=face,
            tied=place.tied,
            climbed=climbed[i],
            mine=place.player.discord_user_id == ctx.me,
        )
        for i, (place, face) in enumerate(zip(shown, faces, strict=True), start)
    ]


async def _face(ctx: Context, loaded: data.Loaded, place: cast.Place) -> bytes | None:
    """얼굴. 1위만 환호하고 나머지는 웃는다."""
    url = loaded.values[place.player].image_url
    emotion = "E09" if place.rank == 1 else "E02"
    return await data.picture(pose_image(ctx.deps.nexon, url, "A00", emotion), None)


def _buttons(
    ctx: Context, period: int, page: int, mine: int, count: int, news: bool
) -> list[discord.ui.Button]:
    """첫째 줄은 기간과 `돌아가기`, 둘째 줄은 쪽과 월드. 소식에서 열었으면 `돌아가기` 대신 `비교하기`."""

    def to(world: Realm, days: int, page: int) -> str:
        return ids.graph_id(world, days, page, news=news)

    # 내 쪽을 보고 있으면 기간 버튼에 쪽을 담지 않는다. 남이 누르면 그 사람의 쪽이 열린다.
    here = 0 if page == mine else page
    made = [
        _button(
            texts.GRAPH_PERIOD.format(days=days),
            to(ctx.world, days, here),
            primary=days == period,
        )
        for days in ids.GRAPH_DAYS
    ]
    back = ids.compare_id(level.KEY, ctx.world)
    made.append(_button(texts.NEWS_COMPARE if news else texts.BACK, back))
    if page > 1:
        previous = to(ctx.world, period, page - 1)
        made.append(_button(texts.COMPARE_RANK_PREVIOUS, previous, row=1))
    if page * RANKING < count:
        following = to(ctx.world, period, page + 1)
        made.append(_button(texts.COMPARE_RANK_NEXT, following, row=1))
    [other] = ctx.people.keys() - {ctx.world}
    if len(ctx.people[other]) >= _FEWEST:
        made.append(_button(other.value, to(other, period, 0), row=1))
    return made


def _button(
    label: str, custom_id: str, *, primary: bool = False, row: int = 0
) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style, row=row)
