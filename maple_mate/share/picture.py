"""링크로 공유할 때의 그림과 글 (#366). 링크를 받은 사람은 그 서버에 없을 수 있다.

이름은 모두 캐릭터 이름이다. 서버 별명은 만든 사람의 것도 나가지 않는다. 가린 친구는 그리기 전에 이름, 그림, 정확한
값을 지우고 순위와 어림수만 남긴다. 그 뒤의 코드와 글은 지운 것을 모른다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass, replace
from itertools import groupby, pairwise

from ..bot import drawing, texts
from ..bot.item_brag_card import render_brag
from ..bot.item_compare_card import Gear, Wearer
from ..bot.level_card import Racer, render_level
from ..bot.names import with_object
from ..bot.podium_card import Stand, render_podium
from ..bot.preview_card import (
    render_brag_preview,
    render_level_preview,
    render_preview,
)
from ..character.motion import ACTION, FRAME_MS, pose_image
from ..compare import brag, cast, data, item
from ..compare.context import Context, Player
from ..compare.fields import FIELDS, level, luck, power
from ..news.rules import Entry
from ..registration.realm import Realm


@dataclass(frozen=True)
class Share:
    """링크 하나의 그림과 글. 글은 꾸밈이 없어 웹에 넣을 때 그쪽에서 막는다."""

    card: bytes  # PNG
    preview: bytes  # 대화방에 뜨는 2:1 의 PNG
    title: str
    description: str
    alt: str  # 그림을 못 보는 사람을 위한 글
    friends: Sequence[int] = ()  # 이름이 나온 친구의 유저 ID. 그림과 글에는 없다
    # 이름이 나온 사람(만든 사람도)의 (유저 ID, ocid). `service.create` 가 아직 빼지 않았는지 볼 때만 쓴다
    characters: Sequence[tuple[int, str]] = ()
    hidden: bool = False  # 가린 친구가 있는지


@dataclass(frozen=True)
class _Shown:
    """전투력과 강화 운에서 한 사람에게 적을 글. 가린 친구는 전투력의 어림수뿐이다."""

    text: str
    image_url: str | None = None
    sub: str = ""  # 강화 운의 횟수


# ── 비교 카드 ───────────────────────────────────────────────────────────────


async def of_compare(
    ctx: Context, loaded: data.Loaded, shown: Collection[int]
) -> Share | None:
    """ctx 의 분야를 만든 사람 기준으로. shown = 이름이 나오는 유저들. 그 밖의 친구는 가린다. 견줄 친구가 없으면 None.

    만든 사람의 값은 있어야 한다. 값을 받지 못한 친구(`loaded.missing`)는 어디에도 적지 않는다.
    """
    seen = {ctx.me, *shown}
    places = _ranked(loaded, seen)
    if len(places) < 2:
        return None
    ctx = replace(ctx, stale=loaded.stale)
    if ctx.field == level.KEY:
        line = cast.neighbors(places, ctx.me)
    else:
        mine = [p for p in places[3:] if p.player.discord_user_id == ctx.me]
        line = [*cast.podium(places), *mine]
    open_ = [p.player for p in line if p.player.discord_user_id in seen]
    if ctx.field == luck.KEY:
        loaded = await data.with_images(ctx, loaded, open_)
    hidden = len(open_) < len(line)

    # 여기부터는 가린 친구의 이름과 정확한 값이 없다
    public, values = [], {}
    for place in line:
        player, got = place.player, loaded.values[place.player]
        if player not in open_:
            player, got = _hidden(player), _rough(ctx.field, got)
            place = replace(place, value=0)
        else:
            player = _named(player)
            if ctx.field != level.KEY:
                got = _exact(ctx.field, got, narrow=len(line) > 3)
        public.append(replace(place, player=player))
        values[player] = got
    draw = _level if ctx.field == level.KEY else _podium
    (card, preview), written, more = await draw(ctx, public, values)

    me = public[cast.index_of(public, ctx.me)]
    label = FIELDS[ctx.field].LABEL
    world = f"{ctx.world.value} " if ctx.marks["challengers"] else ""
    people = ", ".join(
        texts.SHARE_PERSON.format(
            rank=place.written,
            who=place.player.owner,
            value=written[place.player],
        ).rstrip()
        for place in sorted(public, key=lambda place: place.rank)
    )
    alt = texts.SHARE_ALT.format(field=world + label, people=people)
    return Share(
        card,
        preview,
        title=texts.SHARE_TITLE.format(
            name=me.player.owner, field=label, rank=me.written
        ),
        description=texts.SHARE_NOTE.format(count=len(places)),
        alt=". ".join([alt, *more]),
        friends=tuple(p.discord_user_id for p in open_ if p.discord_user_id != ctx.me),
        characters=tuple((p.discord_user_id, p.ocid) for p in open_),
        hidden=hidden,
    )


def _ranked(loaded: data.Loaded, seen: Collection[int]) -> list[cast.Place]:
    """순위. 가린 친구와 보이는 사람이 동률이면 보이는 값이 곧 친구의 값이라, 가린 친구가 바로 뒤에 선 것처럼 적는다.

    이름 순서대로 세우면 값이 같은 두 사람 사이에 가린 친구가 서서 또 드러난다. 보이는 사람의 순위는 그대로다.
    """

    def is_hidden(place: cast.Place) -> bool:
        return place.player.discord_user_id not in seen

    places = cast.rank({p: got.value for p, got in loaded.values.items()})
    ranked = []
    for _, group in groupby(places, key=lambda place: place.rank):
        tied = sorted(group, key=is_hidden)
        known = [place for place in tied if not is_hidden(place)]
        if known and len(known) < len(tied):
            tied = [
                replace(place, rank=place.rank + i, tied=False)
                if is_hidden(place)
                else replace(place, tied=len(known) > 1)
                for i, place in enumerate(tied)
            ]
        ranked += tied
    return ranked


def _named(player: Player) -> Player:
    """서버 별명은 디스코드의 것이라 밖으로 내보내지 않는다."""
    return replace(player, owner=player.nickname)


def _hidden(friend: Player) -> Player:
    return replace(friend, owner=texts.SHARE_FRIEND, nickname="", ocid="")


def _is_shown(place: cast.Place) -> bool:
    """`_hidden` 을 거치지 않은 사람인지."""
    return bool(place.player.nickname)


def _exact(field: str, got: data.Power | data.Luck, *, narrow: bool) -> _Shown:
    """narrow = 넷이 서서 단상이 좁다."""
    if field == luck.KEY:
        sub = luck.cell(got) if narrow else luck.sub(got)
        return _Shown(luck.label(got), got.image_url, sub)
    return _Shown(power.label(got), got.image_url)


def _rough(field: str, got: data.Power | data.Level | data.Luck) -> _Shown | data.Level:
    if field == level.KEY:
        whole = got.entry.level
        return data.Level(Entry(whole, whole), None)
    # 강화 운은 어림수와 앞뒤 사람의 값만으로 하나로 정해질 때가 있어 적지 않는다
    return _Shown("" if field == luck.KEY else rough_power(got.value))


def rough_power(value: int) -> str:
    """`4억대`, `9천만대`, `1천만 아래`"""
    if value >= 10**8:
        return texts.SHARE_EOK.format(eok=value // 10**8)
    if value >= 10**7:
        return texts.SHARE_MAN.format(man=value // 10**7)
    return texts.SHARE_MAN_LESS


# ── 그리기 ──────────────────────────────────────────────────────────────────

# (카드와 미리보기, 사람마다 카드에 적힌 값, 그 밖에 적힌 문장)
_Drawn = tuple[tuple[bytes, bytes], dict[Player, str], list[str]]


async def _podium(ctx: Context, line: list[cast.Place], values: dict) -> _Drawn:
    field, first = FIELDS[ctx.field], min(line, key=lambda place: place.rank)
    poses = await asyncio.gather(
        *(
            data.picture(
                pose_image(
                    ctx.deps.nexon,
                    values[place.player].image_url,
                    f"{ACTION}.1",  # 멈춘 걷기
                    power.emotion(place, line),
                ),
                None,
            )
            for place in line
        )
    )
    everyone = all(map(_is_shown, line))
    stands, between = power.standing(
        values,
        line,
        [[pose] if pose else [] for pose in poses],
        label=lambda got: got.text,
        behind=field.behind,
        lead=field.lead if everyone else lambda *_: ("", ""),
        sub=lambda got: got.sub,
    )

    def behind(place: cast.Place) -> str:
        """단상에 적는 1위와의 차이. 둘이면 가운데에 있다."""
        known = _is_shown(first) and _is_shown(place)
        if len(line) == 2 or not known or place.rank == first.rank:
            return ""
        return field.behind(first.value, place.value)

    stands = [
        replace(
            stand,
            sub=stand.sub or behind(place),
            place=texts.SHARE_PLACE.format(rank=place.written),
        )
        for stand, place in zip(stands, line, strict=True)
    ]
    pictures = await drawing.draw(
        _draw_podium,
        stands,
        title=field.LABEL,
        close=not everyone,
        **between,
        **ctx.marks,
    )
    written = {
        player: " ".join(filter(None, (got.text, got.sub)))
        for player, got in values.items()
    }
    return pictures, written, []


def _draw_podium(stands: Sequence[Stand], **kwargs) -> tuple[bytes, bytes]:
    card = render_podium(stands, frame_ms=FRAME_MS, motion=False, png=True, **kwargs)
    people = [(stand.rank, next(iter(stand.frames), None)) for stand in stands]
    return card, render_preview(people)


async def _level(ctx: Context, line: list[cast.Place], values: dict) -> _Drawn:
    racers = [
        racer if racer.name else replace(racer, ratio=None)
        for racer in await level.racers_of(ctx, values, line)
    ]
    gaps = [
        gap if all(map(_is_shown, both)) else ("", False)
        for gap, both in zip(level.gaps_of(ctx, line), pairwise(line), strict=True)
    ]
    week = await level.my_week(ctx, line)
    pictures = await drawing.draw(_draw_level, racers, gaps, week=week, **ctx.marks)
    written = {
        player: level.label(got)
        if player.nickname
        else texts.SHARE_LEVEL.format(level=got.entry.level)
        for player, got in values.items()
    }
    if week is None:
        return pictures, written, []
    name, gain = week
    return pictures, written, [texts.COMPARE_MY_WEEK.format(name=name, gain=gain)]


def _draw_level(
    racers: Sequence[Racer], gaps: Sequence[tuple[str, bool]], **kwargs
) -> tuple[bytes, bytes]:
    card = render_level(racers, gaps, png=True, **kwargs)
    return card, render_level_preview([(racer.rank, racer.image) for racer in racers])


# ── 아이템 자랑 ─────────────────────────────────────────────────────────────


async def of_brag(ctx: Context, me: Player, slot: str, worn: data.Worn) -> Share:
    """내 장비 하나. slot 은 `item.SLOTS` 의 값이고, 그 부위를 꼈어야 한다."""
    me = _named(me)
    person = await brag.cheering(ctx, me, slot, worn)
    challengers = ctx.world is Realm.CHALLENGERS
    card, preview = await drawing.draw(_draw_brag, person, challengers=challengers)
    part = item.part(item.SLOTS[slot])
    return Share(
        card,
        preview,
        title=texts.BRAG.format(who=f"{me.owner} 님", part=with_object(part)),
        description=texts.SHARE_BRAG_NOTE,
        alt=texts.SHARE_BRAG_ALT.format(
            who=me.owner, part=part, gear=_gear(person.gear)
        ),
        characters=((me.discord_user_id, me.ocid),),
    )


def _draw_brag(person: Wearer, *, challengers: bool) -> tuple[bytes, bytes]:
    card = render_brag(person, challengers=challengers, png=True)
    return card, render_brag_preview(person.image, person.gear)


def _gear(gear: Gear) -> str:
    """자랑 카드에 적힌 것을 쉼표로 이은 글."""
    if gear.ring_level:
        ring = texts.CARD_SPECIAL_RING.format(level=gear.ring_level)
        return f"{gear.name}, {ring}"
    heads = (
        (texts.SHARE_STAR, {"star": gear.star}),
        (texts.SHARE_POTENTIAL, {"grade": gear.potential}),
        (texts.SHARE_ADDITIONAL, {"grade": gear.additional}),
    )
    words = [text.format(**got) for text, got in heads if all(got.values())]
    return ", ".join([gear.name, *words, *gear.total, *gear.flat, *gear.notes])
