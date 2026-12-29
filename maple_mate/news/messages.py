"""서버 소식 문구·카드 조립 (ADR-0031). 판정 결과(Event)를 디스코드 임베드로 바꾼다.

문장은 `bot/texts.py` 에 있다.
"""

from __future__ import annotations

import asyncio
import io
import logging
import random
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime

import discord

from ..bot import texts
from ..bot.canvas import SIZE_TITLE, Canvas, load_character
from ..bot.daily_card import (
    MAX_STARS,
    EnhanceStar,
    Star,
    render_daily,
    render_enhance,
)
from ..bot.embeds import BRAND_COLOR, append_source, format_footer
from ..bot.names import safe_name
from ..bot.news_card import Gap, RaceCard, Runner, render_race_card
from ..bot.tokens import COLOR
from ..character.motion import pose_image
from ..character.service import format_eok
from ..compare.ids import compare_id
from ..nexon.client import NexonClient
from ..registration.realm import Realm, realm_title
from . import enhance
from .daily import INSTANT, Feat
from .enhance import FeatKind
from .rules import Entry, Event, Kind, ranking
from .service import Current

log = logging.getLogger(__name__)

MAX_EVENTS = 5  # 한 메시지에 담는 소식 수. 넘치면 '외 N건'
_MAX_DAILY_LINES = 5  # 일일 소식의 카드를 못 그렸을 때 글로 적는 사람 수
_MAX_FEATS = 3  # 일일 소식에서 한 사람에 적는 일. 넘치면 '외 N건'
# 카드에 적는 상대 이름의 폭. 이름을 먼저 줄여야 뒤의 '님을 역전' 이 잘리지 않는다
_FRIEND_WIDTH = 120
_EMBED_TITLE_LIMIT = 256

# 장면별 (동작, 표정) — 작업지시서 §5. 앞선 쪽, 뒤처진 쪽.
_WINNER_JUMP = ("A06", "E09")
_STAND_CHEER = ("A00", "E09")
_POSES: dict[Kind, tuple[tuple[str, str], tuple[str, str]]] = {
    Kind.OVERTAKE: (_WINNER_JUMP, ("A04", "E03")),
    Kind.RECLAIM: (_WINNER_JUMP, ("A07", "E03")),
    Kind.APPROACH: (("A02.1", "E00"), ("A02.1", "E07")),
    Kind.WIDEN: (("A02.1", "E01"), ("A07", "E03")),
}
_POSE_ABOVE, _POSE_ME, _POSE_BELOW = ("A02.1", "E01"), ("A00", "E02"), ("A02.1", "E07")

_LABELS = {
    Kind.OVERTAKE: "역전",
    Kind.RECLAIM: "다시 역전",
    Kind.APPROACH: "추격",
    Kind.WIDEN: "벌리기",
}
_HEADLINES = {
    Kind.OVERTAKE: texts.NEWS_OVERTAKE,
    Kind.APPROACH: texts.NEWS_APPROACH,
    Kind.WIDEN: texts.NEWS_WIDEN,
}
_CHEERS = {
    Kind.OVERTAKE: texts.NEWS_OVERTAKE_CHEERS,
    Kind.RECLAIM: texts.NEWS_RECLAIM_CHEERS,
    Kind.APPROACH: texts.NEWS_APPROACH_CHEERS,
    Kind.WIDEN: texts.NEWS_WIDEN_CHEERS,
}
# 강화 소식의 말과 카드 (#125)
_ENHANCE_TITLES = {
    FeatKind.STAR: texts.NEWS_STAR,
    FeatKind.LEGEND: texts.NEWS_LEGEND,
    FeatKind.DESTROY: texts.NEWS_DESTROY,
}
_ENHANCE_CHEERS = {
    FeatKind.STAR: texts.NEWS_STAR_CHEERS,
    FeatKind.LEGEND: texts.NEWS_LEGEND_CHEERS,
    FeatKind.DESTROY: texts.NEWS_DESTROY_CHEERS,
}
_ENHANCE_LABELS = {
    FeatKind.STAR: texts.NEWS_STAR_LABEL,
    FeatKind.LEGEND: texts.NEWS_LEGEND_LABEL,
    FeatKind.DESTROY: texts.NEWS_DESTROY_LABEL,
}
_ENHANCE_CARDS = {
    FeatKind.STAR: (texts.NEWS_STAR_CARD, COLOR["starforce"]),
    FeatKind.LEGEND: (texts.NEWS_LEGEND_CARD, COLOR["potential"]),
    FeatKind.DESTROY: (texts.NEWS_DESTROY_CARD, COLOR["destroy"]),
}
_ENHANCE_HAPPY, _ENHANCE_SAD = ("A10", "E22"), ("A33", "E23")
_DAY_WORDS = {
    1: "하루",
    2: "이틀",
    3: "사흘",
    4: "나흘",
    5: "닷새",
    6: "엿새",
    7: "일주일",
}
_FEATS: dict[str, Callable[[int], str]] = {
    "level": lambda value: f"Lv.{value}",
    "power": lambda value: f"전투력 {format_eok(value)}",
    "union": lambda value: f"유니온 {value:,}",
    FeatKind.STAR.value: lambda value: texts.NEWS_STAR_LABEL.format(star=value),
    FeatKind.LEGEND.value: lambda value: texts.NEWS_LEGEND_LABEL,
    FeatKind.DESTROY.value: lambda value: texts.NEWS_DESTROY_CARD.format(star=value),
}
# 하루 상한을 넘친 순위 소식 (#128)
_RACES = {
    Kind.OVERTAKE.value: texts.DAILY_OVERTAKE,
    Kind.RECLAIM.value: texts.DAILY_RECLAIM,
    Kind.APPROACH.value: texts.DAILY_APPROACH,
    Kind.WIDEN.value: texts.DAILY_WIDEN,
}


@dataclass(frozen=True)
class Message:
    """한 realm 의 소식 1개. 채널마다 새 File 이 필요해 바이트로 들고 있는다."""

    embed: discord.Embed
    files: tuple[tuple[str, bytes], ...] = ()
    compare: str | None = None  # `비교하기` 가 여는 화면의 custom_id

    def to_files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(data), name) for name, data in self.files]


@dataclass(frozen=True)
class Scene:
    """한 서버·한 realm 의 이번 확인 결과. names = ocid → 서버 별명."""

    realm: Realm
    names: Mapping[str, str]
    current: Mapping[str, Current]
    roster: Mapping[str, Entry]  # 조회에 실패한 사람까지 포함한 순위 기준
    now: datetime
    # 맨 앞 소식에만 쓰는 덧붙임. 자료가 없으면 비운다.
    caption: str = ""  # 카드 막대 아래 한 줄("67일 만에 바뀐 1위")
    forecast: str = ""  # 추격 본문 앞 한 문장("이 속도면 …"). 마침표는 이을 때 찍는다


@dataclass(frozen=True)
class Enhanced:
    """한 서버에 올릴 강화 소식 하나."""

    name: str  # 서버 별명
    character: str  # 강화한 캐릭터
    ocid: str
    realm: Realm
    feat: enhance.Feat
    image_url: str | None = None  # 카드에 설 때만 채운다
    user_id: int = 0  # 보내기 직전에 아직 참여 중인지 본다

    @property
    def tail(self) -> str:
        if self.feat.kind is not FeatKind.LEGEND:
            return ""
        return texts.NEWS_ADDITIONAL if self.feat.additional else texts.NEWS_POTENTIAL

    @property
    def item(self) -> str:
        return safe_name(self.feat.item) + self.tail

    @property
    def title(self) -> str:
        """아이템은 아래 줄에 둔다 — 이름에 조사가 붙지 않고, 휴대폰에서 제목이 한 줄이다."""
        title = _ENHANCE_TITLES[self.feat.kind]
        return title.format(name=safe_name(self.name), star=self.feat.star)

    @property
    def line(self) -> str:
        label = _ENHANCE_LABELS[self.feat.kind].format(star=self.feat.star)
        line = texts.NEWS_ENHANCE_LINE.format(name=safe_name(self.name), item=self.item)
        return f"**{label}** {line}"


def day_word(days: int) -> str:
    return _DAY_WORDS.get(days, f"{days}일")


def format_gap(gap: float) -> str:
    """격차 표기 — 0.1레벨보다 작으면 소수 둘째 자리까지, 그보다 작으면 말로."""
    if gap < 0.005:
        return "거의 동률"
    text = f"{gap:.1f}" if gap >= 0.1 else f"{gap:.2f}"
    return f"{text.removesuffix('.0')}레벨"


def gap_label(gap: float) -> str:
    """'0.8레벨 차' — 사실상 같으면 '거의 동률'."""
    text = format_gap(gap)
    return f"{text} 차" if text.endswith("레벨") else text


def level_label(entry: Entry) -> str:
    percent = min(int((entry.progress - entry.level) * 100 + 1e-6), 99)
    return f"Lv.{entry.level} ({percent}%)"


def headline(event: Event, names: Mapping[str, str]) -> str:
    actor = names[event.actor]
    if event.kind is Kind.RECLAIM:
        return texts.NEWS_RECLAIM.format(actor=actor, days=day_word(event.days))
    others = " · ".join(names[o] for o in event.others)
    return _HEADLINES[event.kind].format(actor=actor, others=others)


def _body(event: Event, scene: Scene) -> str:
    """맨 앞 소식 아래에 덧붙이는 말."""
    other = safe_name(scene.names[event.others[0]])
    cheer = random.choice(_CHEERS[event.kind]).format(other=other)
    return f"{scene.forecast}. {cheer}" if scene.forecast else cheer


def _detail(ocid: str, scene: Scene) -> str:
    place = ranking(scene.roster).index(ocid) + 1
    return f"{level_label(scene.roster[ocid])} · {place}위"


async def _runners(
    nexon: NexonClient,
    scene: Scene,
    cast: Sequence[tuple[str, tuple[str, str]]],
    *,
    dot: str,
    name: str | None = None,
) -> list[Runner] | None:
    """(ocid, 자세) 목록 → 카드에 설 사람들. 그림을 하나라도 못 받거나 깨졌으면 None.

    dot·name = 막대 점과 이름을 주황으로 칠할 사람의 ocid.
    """
    images = await asyncio.gather(
        *(pose_image(nexon, scene.current[o].image_url, *pose) for o, pose in cast)
    )
    lost = sum(load_character(image) is None for image in images)
    if lost:
        log.warning("소식 카드 그림 %d/%d장 없음 — 글로 보냄", lost, len(images))
        return None
    return [
        Runner(
            name=scene.names[ocid],
            detail=_detail(ocid, scene),
            value=scene.roster[ocid].progress,
            image=image,
            alt_name=scene.current[ocid].nickname,
            accent_name=ocid == name,
            accent_dot=ocid == dot,
        )
        for (ocid, _), image in zip(cast, images, strict=True)
    ]


async def _render(draw: Callable[..., bytes], *args, **kwargs) -> bytes | None:
    try:
        return await asyncio.to_thread(draw, *args, **kwargs)
    except Exception:  # 그림 때문에 소식을 버리지 않는다
        log.warning("소식 카드 렌더 실패 — 글로 보냄", exc_info=True)
        return None


def _badge(realm: Realm) -> str | None:
    return realm.value if realm is Realm.CHALLENGERS else None


async def _event_card(nexon: NexonClient, event: Event, scene: Scene) -> bytes | None:
    ahead, behind = (
        (event.others[0], event.actor)
        if event.kind is Kind.APPROACH
        else (event.actor, event.others[0])
    )
    ahead_pose, behind_pose = _POSES[event.kind]
    cast = [(behind, behind_pose), (ahead, ahead_pose)]
    runners = await _runners(nexon, scene, cast, dot=ahead)
    if runners is None:
        return None
    if event.kind in (Kind.OVERTAKE, Kind.RECLAIM):
        gap = "역전!" if event.kind is Kind.OVERTAKE else "다시 역전!"
        caption = scene.caption
    else:
        gap = gap_label(event.gap)
        caption = texts.NEWS_CAPTION_BEFORE.format(gap=gap_label(event.previous_gap))
    return await _render(
        render_race_card,
        RaceCard(runners, [Gap(gap, True)], caption=caption, badge=_badge(scene.realm)),
    )


async def _enhance_card(nexon: NexonClient, top: Enhanced) -> bytes | None:
    first, color = _ENHANCE_CARDS[top.feat.kind]
    pose = _ENHANCE_SAD if top.feat.kind is FeatKind.DESTROY else _ENHANCE_HAPPY
    star = EnhanceStar(
        name=top.name,
        character=top.character,
        first=first.format(star=top.feat.star),
        color=color,
        item=top.feat.item,
        tail=top.tail,
        image=await pose_image(nexon, top.image_url, *pose),
    )
    return await _render(render_enhance, star, badge=_badge(top.realm))


def _file_name(realm: Realm) -> str:
    """첨부 이름. 두 월드의 소식이 한 메시지에 실려도 그림이 섞이지 않게 월드마다 다르다."""
    return f"news-{realm.name.lower()}.png"


def _embed(title: str, description: str, realm: Realm, now: datetime) -> discord.Embed:
    title = realm_title(title, realm)
    if len(title) > _EMBED_TITLE_LIMIT:
        title = title[: _EMBED_TITLE_LIMIT - 1] + "…"
    embed = discord.Embed(title=title, description=description, color=BRAND_COLOR)
    embed.set_footer(text=append_source(format_footer(now, now)))
    return embed


async def build_message(
    nexon: NexonClient,
    events: Sequence[Event | Enhanced],
    scene: Scene,
    *,
    overnight: bool,
    recovered: bool = False,  # 넥슨 장애가 끝난 뒤의 첫 소식
) -> Message:
    """소식 1건 이상 → 메시지 1개. 맨 앞 소식만 카드로 그리고 나머지는 한 줄씩 쓴다."""
    escaped = {o: safe_name(n) for o, n in scene.names.items()}
    top = events[0]

    def line(event: Event | Enhanced) -> str:
        if isinstance(event, Enhanced):
            return event.line
        return f"**{_LABELS[event.kind]}** {headline(event, escaped)}"

    shown = events[:MAX_EVENTS]
    if (overnight or recovered) and len(events) > 1:
        text = texts.NEWS_RECOVERED if recovered else texts.NEWS_OVERNIGHT
        title = text.format(count=len(events))
        lines = [line(e) for e in shown]
    else:
        if isinstance(top, Enhanced):
            title = top.title
            lines = [top.item, random.choice(_ENHANCE_CHEERS[top.feat.kind])]
        else:
            title = headline(top, escaped)
            lines = [_body(top, scene)]
        if len(shown) > 1:
            lines += ["", *(line(e) for e in shown[1:])]
    if len(events) > MAX_EVENTS:
        lines.append(f"외 {len(events) - MAX_EVENTS}건")

    if isinstance(top, Enhanced):
        card = await _enhance_card(nexon, top)
        compare = compare_id("luck", None)
    else:
        card = await _event_card(nexon, top, scene)
        compare = compare_id("level", scene.realm)
        if card is None:  # 그림 없이도 두 사람의 수치는 보여 준다
            pair = (top.actor, top.others[0])
            numbers = (f"{escaped[o]} {level_label(scene.roster[o])}" for o in pair)
            lines.insert(1, " · ".join(numbers))
    embed = _embed(title, "\n".join(lines), scene.realm, scene.now)
    if card is None:
        return Message(embed, compare=compare)
    name = _file_name(scene.realm)
    embed.set_image(url=f"attachment://{name}")
    return Message(embed, ((name, card),), compare)


def around(roster: Mapping[str, Entry], me: str) -> list[str]:
    """내 위치에 보여 줄 사람 — 바로 아래, 나, 바로 위(뒤 → 앞)."""
    order = ranking(roster)
    i = order.index(me)
    return list(reversed(order[max(i - 1, 0) : i + 2]))


async def build_position(
    nexon: NexonClient, me: str, scene: Scene, weekly: Mapping[str, float]
) -> Message:
    """`내 위치` — 나와 바로 위·아래 친구가 나란히 선 카드. weekly = ocid → 7일 상승폭."""
    cast = around(scene.roster, me)
    mine = cast.index(me)
    place = ranking(scene.roster).index(me) + 1
    lines = []
    if weekly:
        gains = ", ".join(
            f"{safe_name(scene.names[o])} 님은 {weekly[o]:.2f}레벨"
            for o in reversed(cast)
            if o in weekly
        )
        lines.append(texts.NEWS_WEEKLY.format(gains=gains))
    title = texts.NEWS_POSITION.format(name=safe_name(scene.names[me]), place=place)

    poses = {-1: _POSE_BELOW, 0: _POSE_ME, 1: _POSE_ABOVE}
    runners = (
        await _runners(
            nexon,
            scene,
            [(o, poses[i - mine]) for i, o in enumerate(cast)],
            dot=me,
            name=me,
        )
        if all(o in scene.current for o in cast)
        else None
    )
    gaps = [
        round(abs(scene.roster[a].progress - scene.roster[b].progress), 4)
        for a, b in zip(cast, cast[1:], strict=False)
    ]
    card = (
        await _render(
            render_race_card,
            RaceCard(
                runners,
                # 바로 위와의 격차만 강조한다. 둘뿐이면 격차가 하나다.
                [
                    Gap(format_gap(g), len(gaps) == 1 or i == mine)
                    for i, g in enumerate(gaps)
                ],
                badge=_badge(scene.realm),
            ),
        )
        if runners
        else None
    )
    if card is None:
        lines += [
            f"{safe_name(scene.names[o])} {_detail(o, scene)}" for o in reversed(cast)
        ]
        return Message(_embed(title, "\n".join(lines), scene.realm, scene.now))
    embed = _embed(title, "\n".join(lines), scene.realm, scene.now)
    name = _file_name(scene.realm)
    embed.set_image(url=f"attachment://{name}")
    return Message(embed, ((name, card),))


# ── 일일 소식 (#126) ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Person:
    """일일 소식의 주인공 한 명. feats 는 싣는 순서대로(`daily.arrange`)."""

    name: str  # 서버 별명
    nickname: str  # 별명을 카드에 그릴 수 없을 때 대신 쓴다
    image_url: str | None
    feats: Sequence[Feat]
    # 넘친 순위 소식의 상대: ocid → (서버 별명, 캐릭터)
    friends: Mapping[str, tuple[str, str]] = field(default_factory=dict)

    def labels(self, *, drawn: bool = False) -> tuple[list[str], str]:
        """(한 일을 적은 글, 다 적지 못했으면 "외 1건"). 같은 글은 한 번만 적고 센다. drawn = 카드에 그릴 글."""
        counts = Counter(self._label(feat, drawn) for feat in self.feats)
        shown = [
            text if count == 1 else texts.DAILY_TIMES.format(feat=text, count=count)
            for text, count in list(counts.items())[:_MAX_FEATS]
        ]
        rest = sum(list(counts.values())[_MAX_FEATS:])
        return shown, texts.DAILY_FEATS_REST.format(count=rest) if rest else ""

    def line(self) -> str:
        """한 일을 한 줄로."""
        shown, rest = self.labels()
        return " · ".join([*shown, rest] if rest else shown)

    def _label(self, feat: Feat, drawn: bool) -> str:
        if feat.kind not in _RACES:
            return _FEATS[feat.kind](feat.value)
        name, nickname = self.friends[feat.others[0]]
        if drawn:
            canvas = Canvas(1, 1)
            name = canvas.printable(name) or nickname
            name = canvas.fit(name, SIZE_TITLE, True, _FRIEND_WIDTH)
        else:
            name = safe_name(name)
        rest = len(feat.others) - 1
        who = texts.DAILY_WHO_MORE if rest else texts.DAILY_WHO
        return _RACES[feat.kind].format(who=who.format(name=name, count=rest))


async def _daily_card(
    nexon: NexonClient, realm: Realm, people: Sequence[Person], *, rows: bool
) -> bytes | None:
    pose = _WINNER_JUMP if len(people) == 1 and not rows else _STAND_CHEER
    images = await asyncio.gather(
        *(pose_image(nexon, person.image_url, *pose) for person in people)
    )
    stars = []
    for person, image in zip(people, images, strict=True):
        feats, more = person.labels(drawn=True)
        stars.append(Star(person.name, feats, image, person.nickname, more))
    return await _render(render_daily, stars, badge=_badge(realm), rows=rows)


async def build_daily(
    nexon: NexonClient,
    realm: Realm,
    people: Sequence[Person],
    now: datetime,
    *,
    place: int | None = None,
) -> Message:
    """새 기록을 세운 사람들 → 메시지 1개. place = 한 명이 한 가지를 이뤘을 때 친구 중 몇 번째인지.

    하루 상한을 넘친 소식(#128)이 들면 새 기록이 아닌 것도 있어 글과 카드의 모양이 다르다.
    """
    names = [safe_name(person.name) for person in people]
    top, rest = people[0], len(people) - MAX_STARS
    spilled = any(feat.kind in INSTANT for person in people for feat in person.feats)
    if spilled:
        first = texts.DAILY_SPILLED.format(count=len(people))
    elif len(people) > 1:
        first = texts.DAILY_MANY.format(count=len(people))
    elif len(top.feats) > 1:
        first = texts.DAILY_ONE_MANY.format(name=names[0], count=len(top.feats))
    else:
        first = texts.DAILY_ONE.format(name=names[0], feat=top.line())

    second = random.choice(
        texts.DAILY_SPILLED_CHEERS if spilled else texts.DAILY_CHEERS
    )
    if place is not None and place <= len(texts.DAILY_PLACES):
        second = texts.DAILY_PLACES[place - 1]
    elif rest > 0:
        one, more = texts.DAILY_ONE_MORE, texts.DAILY_MORE
        if spilled:
            one, more = texts.DAILY_SPILLED_ONE_MORE, texts.DAILY_SPILLED_MORE
        text = more if rest > 1 else one
        second = text.format(name=names[MAX_STARS], count=rest - 1)

    card = await _daily_card(nexon, realm, people[:MAX_STARS], rows=spilled)
    lines = [first, second]
    if card is None and (len(people) > 1 or spilled):
        lines = [first]
        form = texts.DAILY_SPILLED_LINE if spilled else texts.DAILY_LINE
        for name, person in list(zip(names, people, strict=True))[:_MAX_DAILY_LINES]:
            lines.append(form.format(name=name, feats=person.line()))
        if len(people) > _MAX_DAILY_LINES:
            count = len(people) - _MAX_DAILY_LINES
            lines.append(texts.DAILY_REST.format(count=count))
    elif card is None and len(top.feats) > 1:
        lines.insert(1, top.line())

    embed = _embed(texts.DAILY_TITLE, "\n".join(lines), realm, now)
    compare = compare_id("level", realm)
    if card is None:
        return Message(embed, compare=compare)
    file = _file_name(realm)
    embed.set_image(url=f"attachment://{file}")
    return Message(embed, ((file, card),), compare)
