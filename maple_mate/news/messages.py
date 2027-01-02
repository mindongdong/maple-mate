"""서버 소식 문구·카드 조립 (ADR-0031). 판정 결과(Event)를 `Message` 로 바꾼다.

문장은 `bot/texts.py` 에 있다. 본문으로 보낼지 임베드로 보낼지는 `broadcast.payload` 가 정한다.
"""

from __future__ import annotations

import asyncio
import io
import logging
import random
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from itertools import batched

import discord

from ..bot import drawing, texts
from ..bot.achievement_card import (
    MAX_TOGETHER,
    Winner,
    render_achievement,
    render_achievement_day,
    render_achievement_together,
)
from ..bot.canvas import Canvas, load_character
from ..bot.daily_card import FRIEND, MAX_STARS, Deed, Star, render_daily
from ..bot.embeds import append_source, format_moment, make_embed
from ..bot.enhance_card import (
    EnhanceStar,
    render_destroy,
    render_legend,
    render_success,
)
from ..bot.level_card import Racer
from ..bot.names import safe_name, with_is
from ..bot.news_card import Passing, render_gap, render_overtake
from ..character.motion import pose_image, walk_frames
from ..character.service import format_eok
from ..compare.ids import compare_id, gear_id
from ..nexon.client import NexonClient
from ..registration.realm import Realm, realm_title
from . import enhance
from .daily import GAME, INSTANT, KINDS, POWER_OVERTAKE, Feat
from .enhance import FeatKind
from .game_achievements import BY_ID, Achievement
from .rules import Entry, Event, Kind, ranking
from .service import Current

log = logging.getLogger(__name__)

_MAX_DAILY_NAMES = 5  # 일일 소식의 글에 적는 사람 수. 넘치면 '외 N명'
_MAX_TOLD = 3  # 그 밑에 업적과 역전을 적는 줄 수. 넘치면 마지막 줄은 '모두 N명'
_MAX_FEATS = 3  # 일일 소식에서 한 사람에 적는 일. 넘치면 '외 N건'
_TITLE_LIMIT = 256  # 임베드 제목의 한도. 본문의 첫 줄도 같이 자른다
_CONTENT_LIMIT = 2000

# 장면별 (동작, 표정) — DESIGN.md 의 `자세와 표정`. 앞선 쪽, 뒤처진 쪽. 역전은 멈춘 뒤의 자세다.
_WINNER_JUMP = ("A06", "E09")
_STAND_CHEER = ("A00", "E09")
_STAND_SMILE = ("A00", "E02")
_POSES: dict[Kind, tuple[tuple[str, str], tuple[str, str]]] = {
    Kind.OVERTAKE: (_STAND_CHEER, ("A04", "E03")),
    Kind.RECLAIM: (_STAND_CHEER, ("A07", "E03")),
    Kind.APPROACH: (("A02.1", "E00"), ("A02.1", "E07")),
    Kind.WIDEN: (("A02.1", "E01"), ("A07", "E03")),
}

_HEADLINES = {
    Kind.OVERTAKE: texts.NEWS_OVERTAKE,
    Kind.RECLAIM: texts.NEWS_RECLAIM,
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
# 서 있는 자세와 뛰는 자세. 파괴는 움직이지 않는다
_ENHANCE_HAPPY = (("A10", "E22"), ("A06", "E22"))
_ENHANCE_SAD = (("A33", "E23"),)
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
    FeatKind.STAR.value: lambda value: texts.NEWS_STAR_CARD.format(star=value),
    FeatKind.LEGEND.value: lambda value: texts.NEWS_LEGEND_CARD,
    FeatKind.DESTROY.value: lambda value: texts.NEWS_DESTROY_CARD.format(star=value),
}
# 상대가 있는 일. 전투력 역전(#285)과 하루 상한을 넘친 순위 소식(#128)
_RACES = {
    POWER_OVERTAKE: texts.DAILY_POWER,
    Kind.OVERTAKE.value: texts.DAILY_OVERTAKE,
    Kind.RECLAIM.value: texts.DAILY_RECLAIM,
    Kind.APPROACH.value: texts.DAILY_APPROACH,
    Kind.WIDEN.value: texts.DAILY_WIDEN,
}


# (서버, 종류) → 바로 앞에 쓴 제목. 재시작하면 잊는다
_last_titles: dict[tuple[int, str], str] = {}


def pick_title(guild_id: int, kind: str, titles: Sequence[str]) -> str:
    """titles 에서 이 서버가 바로 앞에 쓴 것을 뺀 하나."""
    last = _last_titles.get((guild_id, kind))
    title = random.choice([title for title in titles if title != last])
    _last_titles[guild_id, kind] = title
    return title


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


@dataclass(frozen=True)
class Message:
    """소식 1개. 모양은 보낼 때 정한다 — 일일 소식은 두 realm 이 함께 실릴지 그때 안다(`broadcast.payload`).

    title·lines 에 넣는 별명과 아이템 이름은 `safe_name` 을 거친 것이다.
    """

    title: str
    lines: tuple[str, ...] = ()
    as_of: datetime | None = None  # 넥슨의 값이 없는 글은 None
    mark: str = texts.NEWS_CONFIRMED  # 시각 뒤의 말. 일어난 때를 알면 빈 글
    # 채널마다 새 File 이 필요해 바이트로 들고 있는다
    files: tuple[tuple[str, bytes], ...] = ()
    compare: str | None = None  # `비교하기` 가 여는 화면의 custom_id
    bundled: bool = False  # 임베드로 보낸다 — 소식이 아닌 안내(#286)
    silent: bool = False  # 알림 소리 없이
    item: str | None = None  # `내 것과 비교` 의 custom_id
    graph: str | None = None  # 주간 경험치 그래프의 `30일 보기` 의 custom_id
    cheer: bool = False  # `축하하기` 를 붙일 소식인지(#304)
    aim: bool = False  # `같이 노릴 업적` 을 붙일 소식인지(#312)

    def to_files(self) -> list[discord.File]:
        return [discord.File(io.BytesIO(data), name) for name, data in self.files]

    @property
    def footer(self) -> str:
        """`2026년 12월 31일 오전 8:00 확인 · NEXON Open API`. 넥슨의 값이 없으면 빈 글."""
        if self.as_of is None:
            return ""
        return append_source(f"{format_moment(self.as_of)} {self.mark}".rstrip())

    def to_content(self) -> str:
        """본문 글. 첫 줄은 굵게, 끝에 작은 시각 줄."""
        end = f"\n-# {self.footer}" if self.footer else ""
        text = "\n".join([f"**{_cut(self.title, _TITLE_LIMIT)}**", *self.lines])
        return _cut(text, _CONTENT_LIMIT - len(end)) + end

    def to_embed(self) -> discord.Embed:
        title = _cut(self.title, _TITLE_LIMIT)
        embed = make_embed(title, "\n".join(self.lines), footer=self.footer or None)
        if self.files:
            embed.set_image(url=f"attachment://{self.files[0][0]}")
        return embed


@dataclass(frozen=True)
class Scene:
    """한 서버·한 realm 의 이번 확인 결과. names = ocid → 서버 별명."""

    realm: Realm
    names: Mapping[str, str]
    current: Mapping[str, Current]
    roster: Mapping[str, Entry]  # 조회에 실패한 사람까지 포함한 순위 기준
    now: datetime
    guild_id: int = 0
    # 소식 하나에 쓰는 덧붙임. 자료가 없으면 비운다.
    caption: str = ""  # 카드의 `역전` 아래 한 줄("67일 만에")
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
    compared: bool = False  # 이 월드의 `/비교` 에 서는 캐릭터이고 견줄 친구가 있는지
    only: str = ""  # 친구들이 낀 것 중 하나뿐이라는 한 줄(#294). 말할 수 없으면 비운다

    @property
    def tail(self) -> str:
        if self.feat.kind is not FeatKind.LEGEND:
            return ""
        return texts.NEWS_ADDITIONAL if self.feat.additional else texts.NEWS_POTENTIAL

    @property
    def item(self) -> str:
        return safe_name(self.feat.item) + self.tail

    @property
    def item_id(self) -> str | None:
        """`내 것과 비교` 의 custom_id. 부캐와 파괴된 아이템은 보여 줄 자리가 없다."""
        feat = self.feat
        if not self.compared or feat.kind is FeatKind.DESTROY:
            return None
        did = f"s{feat.star}"
        if feat.kind is FeatKind.LEGEND:
            did = "a" if feat.additional else "p"
        return gear_id(self.realm, self.user_id, did, self.ocid, feat.item)

    def title(self, guild_id: int) -> str:
        """아이템은 아래 줄에 둔다 — 이름에 조사가 붙지 않고, 휴대폰에서 제목이 한 줄이다."""
        kind = self.feat.kind
        title = pick_title(guild_id, kind.value, _ENHANCE_TITLES[kind])
        return title.format(name=safe_name(self.name), star=self.feat.star)

    @property
    def tries(self) -> str:
        """레전드리가 몇 번 만인지. 언제 유니크가 됐는지 모르면 빈 글이다."""
        rolls = self.feat.rolls
        if rolls is None or not rolls.started:
            return ""
        if rolls.tries == 1:
            return texts.NEWS_TRIES_ONCE
        return texts.NEWS_TRIES.format(count=rolls.tries)

    @property
    def second(self) -> str:
        """아이템 아래의 말. 하나뿐이거나 몇 번 만인지 셀 수 있으면 그것, 아니면 응원."""
        if self.only:
            return self.only
        rolls = self.feat.rolls
        if self.tries:
            return texts.NEWS_LEGEND_ROLLS.format(tries=self.tries)
        if rolls is not None and rolls.tries > 1:
            return texts.NEWS_LEGEND_SEEN.format(count=rolls.tries)
        return random.choice(_ENHANCE_CHEERS[self.feat.kind])


@dataclass(frozen=True)
class Achiever:
    """메이플 업적을 이룬 한 사람. 업적은 계정의 것이라 글에는 별명만 쓴다."""

    name: str  # 서버 별명
    character: str  # 카드에 설 대표 캐릭터
    ocid: str
    image_url: str | None = None  # 카드에 설 때만 채운다


@dataclass(frozen=True)
class Achieved:
    """한 서버에 올릴 메이플 업적 하나 (#310). 같은 확인에서 함께 이룬 친구는 people 에 모은다."""

    item: Achievement
    realm: Realm
    people: tuple[Achiever, ...]
    place: int = 0  # 이 서버에서 몇 번째인지. 말하지 않으면 0

    @property
    def names(self) -> str:
        return ", ".join(safe_name(person.name) for person in self.people)

    def _placed(self, form: str) -> str:
        if not self.place:
            return ""
        return form.format(place=texts.NEWS_GAME_PLACES[self.place - 1])

    @property
    def place_word(self) -> str:
        """카드의 끝줄."""
        return self._placed(texts.NEWS_GAME_PLACE_CARD)

    @property
    def second(self) -> str:
        said = self._placed(texts.NEWS_GAME_PLACE)
        return said or random.choice(texts.NEWS_GAME_CHEERS)


def _game_title(guild_id: int, names: str, item: Achievement) -> str:
    title = pick_title(guild_id, GAME, texts.NEWS_GAME)
    return title.format(
        name=names, said=item.said, feat=item.feat, feat_is=with_is(item.feat)
    )


def _game_name(item: Achievement) -> str:
    """게임 안의 이름. 카드를 그리지 못했을 때만 글에 넣는다."""
    return texts.NEWS_GAME_NAME.format(name=safe_name(item.name))


def day_word(days: int) -> str:
    return _DAY_WORDS.get(days, f"{days}일")


def format_gap(gap: float) -> str:
    """격차 표기 — 0.1레벨보다 작으면 소수 둘째 자리까지, 그보다 작으면 말로."""
    gap += 1e-9  # 288.95 - 288.85 는 0.0999… 다. 같은 차이는 같은 글이 된다
    if gap < 0.005:
        return "거의 동률"
    text = f"{gap:.1f}" if round(gap, 2) >= 0.1 else f"{gap:.2f}"
    return f"{text.removesuffix('.0')}레벨"


def percent(entry: Entry) -> int:
    return min(int((entry.progress - entry.level) * 100 + 1e-6), 99)


def level_label(entry: Entry) -> str:
    return f"Lv.{entry.level} ({percent(entry)}%)"


def headline(event: Event, scene: Scene) -> str:
    names = {ocid: safe_name(name) for ocid, name in scene.names.items()}
    title = pick_title(scene.guild_id, event.kind.value, _HEADLINES[event.kind])
    return title.format(
        actor=names[event.actor],
        others=" · ".join(names[ocid] for ocid in event.others),
        place=ranking(scene.roster).index(event.actor) + 1,
        days=day_word(event.days),
        gap=format_gap(event.gap),
    )


def _body(event: Event, scene: Scene) -> str:
    """제목 아래에 덧붙이는 말."""
    other = safe_name(scene.names[event.others[0]])
    cheer = random.choice(_CHEERS[event.kind]).format(other=other)
    return f"{scene.forecast}. {cheer}" if scene.forecast else cheer


def _racer(ocid: str, scene: Scene, image: bytes) -> Racer:
    entry = scene.roster[ocid]
    place = ranking(scene.roster).index(ocid) + 1
    return Racer(
        scene.current[ocid].nickname,
        scene.names[ocid],
        entry.level,
        entry.progress - entry.level,
        rank=place,
        image=image,
    )


async def _passing(
    nexon: NexonClient, behind: str | None, ahead: str | None, *, wanted: bool
) -> Passing | None:
    """앞지르는 동안의 그림 여섯 장. 움직이지 않는 카드면 받지 않는다."""
    if not wanted:
        return None
    before, jump, walk = await asyncio.gather(
        pose_image(nexon, behind, *_STAND_SMILE),
        pose_image(nexon, ahead, *_WINNER_JUMP),
        walk_frames(nexon, ahead, _WINNER_JUMP[1]),
    )
    return Passing(before, walk, jump)


async def _render(draw: Callable[..., bytes], *args, **kwargs) -> bytes | None:
    try:
        with drawing.patient():
            return await drawing.draw(draw, *args, **kwargs)
    except Exception:  # 그림 때문에 소식을 버리지 않는다
        log.warning("소식 카드 렌더 실패 — 글로 보냄", exc_info=True)
        return None


def _badge(realm: Realm) -> str | None:
    return realm.value if realm is Realm.CHALLENGERS else None


async def _event_card(
    nexon: NexonClient, event: Event, scene: Scene, *, motion: bool
) -> bytes | None:
    """두 사람의 카드. 멈춘 뒤의 그림을 하나라도 못 받거나 깨졌으면 None."""
    pair = (event.others[0], event.actor)  # 뒤 → 앞
    if event.kind is Kind.APPROACH:
        pair = pair[::-1]
    urls = [scene.current[ocid].image_url for ocid in pair]
    poses = reversed(_POSES[event.kind])
    overtook = event.kind in (Kind.OVERTAKE, Kind.RECLAIM)
    *images, passing = await asyncio.gather(
        *(pose_image(nexon, url, *pose) for url, pose in zip(urls, poses, strict=True)),
        _passing(nexon, *urls, wanted=overtook and motion),
    )
    lost = sum(load_character(image) is None for image in images)
    if lost:
        log.warning("소식 카드 그림 %d/%d장 없음 — 글로 보냄", lost, len(images))
        return None
    behind, ahead = (
        _racer(ocid, scene, image) for ocid, image in zip(pair, images, strict=True)
    )
    challengers = scene.realm is Realm.CHALLENGERS
    if overtook:
        return await _render(
            render_overtake,
            behind,
            ahead,
            passing,
            again=event.kind is Kind.RECLAIM,
            note=scene.caption,
            motion=motion,
            challengers=challengers,
        )
    title = {
        Kind.APPROACH: texts.NEWS_CARD_APPROACH,
        Kind.WIDEN: texts.NEWS_CARD_WIDEN,
    }[event.kind]
    gaps = format_gap(event.previous_gap), format_gap(event.gap)
    return await _render(
        render_gap, behind, ahead, title, *gaps, challengers=challengers
    )


async def _enhance_card(
    nexon: NexonClient, top: Enhanced, *, motion: bool
) -> bytes | None:
    feat, badge = top.feat, _badge(top.realm)
    poses = _ENHANCE_SAD if feat.kind is FeatKind.DESTROY else _ENHANCE_HAPPY
    images = await asyncio.gather(
        *(pose_image(nexon, top.image_url, *pose) for pose in poses)
    )
    star = EnhanceStar(top.name, top.character, feat.item, *images)
    if feat.kind is FeatKind.DESTROY:
        return await _render(render_destroy, star, feat.star, badge=badge)
    if feat.kind is FeatKind.LEGEND:
        return await _render(
            render_legend, star, top.tail, tries=top.tries, badge=badge, motion=motion
        )
    return await _render(render_success, star, feat.star, badge=badge, motion=motion)


async def _winner(
    nexon: NexonClient, name: str, character: str, image_url: str | None
) -> Winner:
    poses = (_STAND_CHEER, _WINNER_JUMP)
    images = await asyncio.gather(
        *(pose_image(nexon, image_url, *pose) for pose in poses)
    )
    return Winner(name, character, *images)


async def _achieved_card(
    nexon: NexonClient, top: Achieved, *, motion: bool
) -> bytes | None:
    winners = await asyncio.gather(
        *(
            _winner(nexon, person.name, person.character, person.image_url)
            for person in top.people[:MAX_TOGETHER]
        )
    )
    said = (top.item.what, top.item.how, top.item.name)
    marks = {"badge": _badge(top.realm), "motion": motion}
    if len(winners) > 1:
        return await _render(render_achievement_together, winners, *said, **marks)
    return await _render(
        render_achievement, *winners, *said, place=top.place_word, **marks
    )


def _cheers(news: Event | Enhanced | Achieved) -> bool:
    """친구들이 축하할 소식인지. 파괴, 추격, 벌리기는 아니다."""
    if isinstance(news, Enhanced):
        return news.feat.kind is not FeatKind.DESTROY
    return isinstance(news, Achieved) or news.kind in (Kind.OVERTAKE, Kind.RECLAIM)


def _files(realm: Realm, card: bytes | None) -> tuple[tuple[str, bytes], ...]:
    """첨부. 일일 소식은 두 월드의 그림이 한 메시지에 실려도 섞이지 않게 이름이 월드마다 다르다."""
    return () if card is None else ((f"news-{realm.name.lower()}.webp", card),)


async def build_message(
    nexon: NexonClient,
    news: Event | Enhanced | Achieved,
    scene: Scene,
    *,
    motion: bool = True,  # `Config.card_motion`. 끄면 움직이는 카드도 멈춘 그림으로
) -> Message:
    """소식 1건 → 메시지 1개. 강화는 일어난 시각을, 나머지는 봇이 확인한 시각을 적는다."""
    if isinstance(news, Enhanced):
        title, lines = news.title(scene.guild_id), [news.item, news.second]
        card = await _enhance_card(nexon, news, motion=motion)
        compare = compare_id("luck", None)
    elif isinstance(news, Achieved):
        title = _game_title(scene.guild_id, news.names, news.item)
        lines = [news.second]
        card = await _achieved_card(nexon, news, motion=motion)
        compare = compare_id("power", scene.realm)
        if card is None:
            lines.insert(0, _game_name(news.item))
    else:
        title, lines = headline(news, scene), [_body(news, scene)]
        card = await _event_card(nexon, news, scene, motion=motion)
        compare = compare_id("level", scene.realm)
        if card is None:  # 그림 없이도 두 사람의 수치는 보여 준다
            numbers = (
                f"{safe_name(scene.names[o])} {level_label(scene.roster[o])}"
                for o in (news.actor, news.others[0])
            )
            lines.append(" · ".join(numbers))
    happened = news.feat.at if isinstance(news, Enhanced) else None
    return Message(
        realm_title(title, scene.realm),
        tuple(lines),
        happened or scene.now,
        "" if happened else texts.NEWS_CONFIRMED,
        files=_files(scene.realm, card),
        compare=compare,
        item=news.item_id if isinstance(news, Enhanced) else None,
        cheer=_cheers(news),
        aim=isinstance(news, Achieved) and not news.item.alone,
    )


# ── 일일 소식 (#126) ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Person:
    """일일 소식의 주인공 한 명. feats 는 싣는 순서대로(`daily.arrange`)."""

    name: str  # 서버 별명
    nickname: str  # 별명을 카드에 그릴 수 없을 때 대신 쓴다
    image_url: str | None
    feats: Sequence[Feat]
    # 전투력 역전과 넘친 순위 소식의 상대: ocid → (서버 별명, 캐릭터)
    friends: Mapping[str, tuple[str, str]] = field(default_factory=dict)

    def deeds(self, *, drawn: bool = False) -> tuple[list[Deed], int]:
        """(한 일, 다 담지 못한 일의 수). 같은 일은 한 번만 적고 센다. drawn = 카드에 그릴 것."""
        counts = Counter(self._deed(feat, drawn) for feat in self.feats)
        shown = [
            deed
            if count == 1
            else replace(
                deed,
                text=texts.DAILY_TIMES.format(feat=deed.text, count=count),
                count=count,
            )
            for deed, count in list(counts.items())[:_MAX_FEATS]
        ]
        return shown, sum(list(counts.values())[_MAX_FEATS:])

    def line(self) -> str:
        """한 일을 한 줄로."""
        shown, rest = self.deeds()
        done = [str(deed) for deed in shown]
        if rest:
            done.append(texts.DAILY_FEATS_REST.format(count=rest))
        return " · ".join(done)

    @property
    def achievements(self) -> list[Achievement]:
        return [BY_ID[feat.id] for feat in self.feats if feat.kind == GAME]

    def split(self) -> tuple[list[Deed], int]:
        """나란히 선 카드의 한 일. 칸이 좁아 업적은 `하드 스우` 와 `1인 격파` 두 줄로 나눈다."""
        halves = {item.feat: (item.what, item.how) for item in self.achievements}
        shown, more = self.deeds(drawn=True)
        lines: list[Deed] = []
        for deed in shown:
            half = halves.get(deed.text)
            lines += [Deed(text) for text in half] if half else [deed]
        return lines, more

    def _deed(self, feat: Feat, drawn: bool) -> Deed:
        if feat.kind in _RACES:
            who = _who(feat, FRIEND)
            passed = feat.kind == POWER_OVERTAKE
            return Deed(
                _RACES[feat.kind].format(who=who),
                self._friend(feat, drawn),
                brief=texts.DAILY_POWER_BRIEF.format(who=who) if passed else "",
            )
        if feat.kind == GAME:
            return Deed(BY_ID[feat.id].feat)
        return Deed(
            _FEATS[feat.kind](feat.value),
            reached=feat.kind in KINDS,
            level=feat.value if feat.kind == "level" else 0,
        )

    def _friend(self, feat: Feat, drawn: bool) -> str:
        name, nickname = self.friends[feat.others[0]]
        return (Canvas(1, 1).printable(name) or nickname) if drawn else safe_name(name)

    def who(self, feat: Feat) -> str:
        """상대를 적은 글: "서준 님", "서준 님 외 1명"."""
        return _who(feat, self._friend(feat, False))


def _who(feat: Feat, name: str) -> str:
    rest = len(feat.others) - 1
    who = texts.DAILY_WHO_MORE if rest else texts.DAILY_WHO
    return who.format(name=name, count=rest)


async def _daily_card(
    nexon: NexonClient,
    realm: Realm,
    people: Sequence[Person],
    *,
    rows: bool,
    motion: bool,
) -> bytes | None:
    kinds = {feat.kind for feat in people[0].feats}
    # 전투력 역전은 상대 이름부터 줄이는 일일 소식 카드가 그린다
    alone = len(people) == 1 and not rows
    if alone and GAME in kinds and POWER_OVERTAKE not in kinds:
        return await _achievement_day(nexon, realm, people[0], motion=motion)
    shown = people[:MAX_STARS]
    # 네 명부터와 얼굴 줄은 움직이지 않는다
    moves = motion and not rows and len(shown) <= 3
    poses = (_STAND_CHEER, _WINNER_JUMP) if moves else (_STAND_CHEER,)
    pictures = await asyncio.gather(
        *(
            pose_image(nexon, person.image_url, *pose)
            for person in shown
            for pose in poses
        )
    )
    stars = []
    for person, images in zip(shown, batched(pictures, len(poses)), strict=True):
        apart = 1 < len(shown) <= MAX_TOGETHER and not rows
        deeds, more = person.split() if apart else person.deeds(drawn=True)
        stars.append(Star(person.name, person.nickname, deeds, *images, more=more))
    return await _render(
        render_daily,
        stars,
        total=len(people),
        badge=_badge(realm),
        rows=rows,
        motion=motion,
    )


async def _achievement_day(
    nexon: NexonClient, realm: Realm, person: Person, *, motion: bool
) -> bytes | None:
    """한 사람뿐이고 메이플 업적이 있는 날의 카드. 게임 안의 이름도 적는다."""
    winner = await _winner(nexon, person.name, person.nickname, person.image_url)
    deeds, more = person.deeds(drawn=True)
    names = {item.feat: item.name for item in person.achievements}
    feats = [(str(deed), names.get(str(deed), "")) for deed in deeds]
    rest = texts.DAILY_FEATS_REST.format(count=more) if more else ""
    badge = _badge(realm)
    return await _render(
        render_achievement_day, winner, feats, rest=rest, badge=badge, motion=motion
    )


def _long(person: Person) -> Person:
    """카드에서 잘릴 수 있는 일만 남긴 사람 — 메이플 업적과 전투력 역전."""
    feats = [feat for feat in person.feats if feat.kind in (GAME, POWER_OVERTAKE)]
    return replace(person, feats=feats)


def _told(people: Sequence[Person], *, spilled: bool) -> list[str]:
    """한 사람에 한 줄. 넘치면 '외 N명'."""
    form = texts.DAILY_SPILLED_LINE if spilled else texts.DAILY_LINE
    lines = [
        form.format(name=safe_name(person.name), feats=person.line())
        for person in people[:_MAX_DAILY_NAMES]
    ]
    if (rest := len(people) - _MAX_DAILY_NAMES) > 0:
        lines.append(texts.DAILY_REST.format(count=rest))
    return lines


def _told_long(people: Sequence[Person], *, spilled: bool) -> list[str]:
    """여럿이 선 카드는 긴 글의 끝을 줄여, 그런 일을 이룬 사람을 글로도 적는다."""
    told = [person for person in map(_long, people) if person.feats]
    shown = told if len(told) <= _MAX_TOLD else told[: _MAX_TOLD - 1]
    lines = _told(shown, spilled=spilled)
    if len(told) > len(shown):
        lines.append(texts.DAILY_ALSO.format(count=len(told)))
    return lines


async def build_daily(
    nexon: NexonClient,
    realm: Realm,
    people: Sequence[Person],
    now: datetime,
    *,
    guild_id: int = 0,
    place: int | None = None,
    motion: bool = True,  # `Config.card_motion`. 끄면 움직이는 카드도 멈춘 그림으로
) -> Message:
    """새 기록을 세운 사람들 → 메시지 1개. place = 한 명이 한 가지를 이뤘을 때 친구 중 몇 번째인지.

    하루 상한을 넘친 소식(#128)이 들면 새 기록이 아닌 것도 있어 글과 카드의 모양이 다르다.
    """
    names = [safe_name(person.name) for person in people]
    top = people[0]
    kinds = {feat.kind for person in people for feat in person.feats}
    spilled = not kinds.isdisjoint(INSTANT)
    # 한 사람이 전투력 역전 하나만 이룬 날 (#285)
    overtook = len(people) == 1 and kinds == {POWER_OVERTAKE}
    # 한 사람이 메이플 업적 하나만 이룬 날 (#310)
    achieved = top.achievements[0] if len(people) == 1 and kinds == {GAME} else None
    if spilled:
        title = texts.DAILY_SPILLED.format(count=len(people))
    elif len(people) > 1:
        title = pick_title(guild_id, "many", texts.DAILY_MANY)
        title = title.format(count=len(people))
    elif len(top.feats) > 1:
        title = texts.DAILY_ONE_MANY.format(name=names[0], count=len(top.feats))
    elif overtook:
        title = pick_title(guild_id, POWER_OVERTAKE, texts.DAILY_POWER_OVERTAKE)
        title = title.format(name=names[0], who=top.who(top.feats[0]))
    elif achieved:
        title = _game_title(guild_id, names[0], achieved)
    else:
        title = pick_title(guild_id, "one", texts.DAILY_ONE)
        feat = top.line()
        title = title.format(name=names[0], feat=feat, feat_is=with_is(feat))

    rest = len(people) - _MAX_DAILY_NAMES
    if len(people) > 1:  # 디스코드 검색에 걸리게 이름을 적는다
        who = texts.DAILY_WHO_MORE if rest > 0 else texts.DAILY_WHO
        second = texts.DAILY_SPILLED_NAMES if spilled else texts.DAILY_NAMES
        second = second.format(
            who=who.format(name=", ".join(names[:_MAX_DAILY_NAMES]), count=rest)
        )
    elif place is not None and place <= len(texts.DAILY_PLACES):
        second = texts.DAILY_PLACES[place - 1]
    elif overtook:
        other, _ = top.friends[top.feats[0].others[0]]
        cheer = random.choice(texts.DAILY_POWER_CHEERS)
        second = cheer.format(other=safe_name(other))
    elif achieved:
        second = random.choice(texts.NEWS_GAME_CHEERS)
    else:
        second = random.choice(
            texts.DAILY_SPILLED_CHEERS if spilled else texts.DAILY_CHEERS
        )

    card = await _daily_card(nexon, realm, people, rows=spilled, motion=motion)
    lines = [second]
    if card is None and (len(people) > 1 or spilled):
        lines = _told(people, spilled=spilled)
    elif len(people) > 1:
        lines += _told_long(people, spilled=spilled)
    elif card is None and len(top.feats) > 1:
        lines.insert(0, top.line())
    elif card is None and achieved:
        lines.insert(0, _game_name(achieved))

    field = "power" if POWER_OVERTAKE in kinds or kinds == {GAME} else "level"
    return Message(
        realm_title(title, realm),
        tuple(lines),
        now,
        files=_files(realm, card),
        compare=compare_id(field, realm),
        silent=True,
        cheer=not spilled,
        # 1인 격파는 혼자 해낸 일이라 같이 가자는 말로 잇지 않는다
        aim=any(not item.alone for person in people for item in person.achievements),
    )
