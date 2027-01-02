"""서버 소식 확인·발송 잡 (ADR-0031).

15분마다 참여자의 현재 경험치를 직전 확인과 비교해, 소식이 생긴 서버의 채널에 보낸다.
한 건에 메시지 하나이고 시간순으로 올린다. 확인을 쉬는 새벽(01~08시)의 변화는 08:00 첫 확인에서 소리 없이,
넥슨 장애 동안의 변화는 복구 뒤 첫 확인에서 올린다. 같은 확인에서 참여자의 강화 이력도 받아 성공·레전드리·파괴를 보낸다(#125).
메이플 업적도 이때 확인하고 큰 것은 바로, 나머지는 일일 소식에 싣는다(#309, #310).
레벨업, 기록, 전투력 역전은 여기서 보내지 않고, 10시 이후의 첫 확인이 끝에서 일일 소식으로 모아 보낸다(#126).
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from typing import Any

import discord

from ..bot import texts
from ..bot.achievement_card import MAX_TOGETHER
from ..bot.status import Missing
from ..compare import data as compare_data
from ..compare.context import Player
from ..dependencies import Deps
from ..metrics import service as metrics
from ..nexon.client import KST
from ..registration.participants import participant_ids
from ..registration.realm import Realm, is_challengers
from ..registration.service import Target, get_targets
from . import daily, enhance, only_one, service
from .enhance import FeatKind
from .game_achievements import BY_ID, Achievement, Saved
from .messages import (
    Achieved,
    Achiever,
    Enhanced,
    Message,
    Person,
    Scene,
    build_daily,
    build_message,
    day_word,
)
from .rules import (
    CAP_FROM,
    CARDS_PER_DAY,
    DAY_START_HOUR,
    Event,
    Kind,
    days_until_overtake,
    detect,
    news_day,
    ranking,
)

log = logging.getLogger(__name__)

MIN_MEMBERS = 2
FORECAST_GAP = 1.0  # 역전 예보: 1레벨 이내, 14일 안일 때만
FORECAST_DAYS = 14
_CHUNK_TIMEOUT = 30.0
_ONLY_ONE_LIMIT = 5.0  # 하나뿐인지 보려고 모두의 장비를 기다리는 시간(#294, 임시값)
# 서버 → (소식 날, 그날 즉시 소식이 된 업적의 id). 같은 파티라도 넥슨에 반영되는 시각이 달라, 뒤에 잡힌
# 친구에게는 몇 번째인지 말하지 않는다(#310). 재시작으로 잊으면 `두 번째` 가 나오고, 틀린 말은 아니다.
_achieved_today: dict[int, tuple[date, set[str]]] = {}
# 확인한 시각이 같은 소식의 순서. 업적은 다시 역전 뒤, 강화 앞이다
_after_races = daily.INSTANT.index(FeatKind.STAR)
_ORDER = (
    *daily.INSTANT[:_after_races],
    daily.GAME,
    *daily.INSTANT[_after_races:],
)
# 디스코드 오류 코드: 채널 없음, 볼 수 없음, 권한 없음. 다시 보내도 같아 그 채널의 소식을 멈춘다(#131).
_CLOSED_CODES = (10003, 50001, 50013)


def member_names(guild: discord.Guild, user_ids: Sequence[int]) -> dict[int, str]:
    """유저 → 서버 별명. 서버를 떠난 사람은 빠진다."""
    members = ((uid, guild.get_member(uid)) for uid in user_ids)
    return {uid: m.display_name for uid, m in members if m is not None}


async def member_targets(
    deps: Deps, guild: discord.Guild, realm: Realm
) -> tuple[list[Target], dict[str, str]]:
    """(참여자의 그 realm 대표 캐릭터, ocid → 서버 별명)."""
    names = member_names(guild, await participant_ids(deps.session_factory, guild.id))
    if not names:
        return [], {}
    targets = await get_targets(
        deps.session_factory, guild.id, user_ids=list(names), realm=realm
    )
    return targets, {t.ocid: names[t.discord_user_id] for t in targets}


@dataclass(frozen=True)
class RealmPlan:
    """한 서버·한 realm 에서 비교할 사람."""

    realm: Realm
    names: Mapping[str, str]  # ocid → 서버 별명
    targets: Sequence[Target]
    # 넥슨을 기다리는 사이 들어온 사람이 있어 targets 가 모두가 아닌지
    joined: bool = False


@dataclass(frozen=True)
class GuildPlan:
    """소식을 켠 서버 하나. 비교할 사람이 없는 realm 은 realms 에 없다."""

    guild_id: int
    channels: Sequence[tuple[int, int]]
    realms: Sequence[RealmPlan]


@dataclass(frozen=True)
class Check:
    """한 번의 확인에서 모든 서버가 함께 쓰는 값. 같은 캐릭터를 두 번 조회하지 않는다."""

    now: datetime
    current: Mapping[str, service.Current]  # 조회에 성공한 캐릭터만
    week_ago: dict[str, float | None] = field(default_factory=dict)  # 예보용 7일 전 값
    # 서버 → 강화 소식
    enhanced: Mapping[int, Sequence[Enhanced]] = field(default_factory=dict)
    # 유저 → 어제와 오늘의 20성 이상 성공. 이력을 받지 않는 유저는 없고, 받지 못했으면 None
    stars: Mapping[int, Sequence[enhance.Success] | None] = field(default_factory=dict)
    only_one: Counter[int] = field(default_factory=Counter)  # 막은 조건 → 소식 수(#294)
    # 캐릭터 → 이번 확인에서 새로 받기 전의 장비 값. 앞의 소식이 새로 받으면 덮여서 따로 적어 둔다
    worn_before: dict[str, compare_data.Got | None] = field(default_factory=dict)
    # 서버 → 유저 → 새로 이룬 메이플 업적. achieved 는 `still_here` 가 한 서버의 소식으로 바꾼 것이다
    found: Mapping[int, Mapping[int, Sequence[Achievement]]] = field(
        default_factory=dict
    )
    achieved: Sequence[Achieved] = ()
    # 이번에 조회하지 않은 캐릭터의 그림 주소
    pictures: dict[str, str | None] = field(default_factory=dict)


async def _forecast(deps: Deps, event: Event, scene: Scene, check: Check) -> str:
    """추격 소식의 역전 예보. 자료가 없거나 조건 밖이면 빈 문자열."""
    if event.gap > FORECAST_GAP:
        return ""
    chaser, leader = event.actor, event.others[0]
    day = scene.now.date() - timedelta(days=7)
    then = check.week_ago
    for ocid in (chaser, leader):
        if ocid not in then:  # 실패(None)도 다시 부르지 않는다
            then[ocid] = await service.progress_on(deps, ocid, day)
    chaser_then, leader_then = then[chaser], then[leader]
    if chaser_then is None or leader_then is None:
        return ""
    closed_at = datetime.combine(day + timedelta(days=1), time(), tzinfo=KST)
    elapsed = (scene.now - closed_at) / timedelta(days=1)
    closing = (leader_then - chaser_then - event.gap) / elapsed
    days = days_until_overtake(event.gap, closing)
    if days is None or days > FORECAST_DAYS:
        return ""
    return texts.NEWS_FORECAST.format(days=day_word(days))


async def _caption(deps: Deps, event: Event, scene: Scene) -> str:
    """역전 카드의 `역전` 아래 한 줄. 날짜는 두 사람 사이의 순위만 센 것이다."""
    days = event.days
    if event.kind is Kind.OVERTAKE:
        days = await service.days_led(
            deps.session_factory,
            event.others[0],
            event.actor,
            scene.now.date(),
        )
    if days:
        return texts.NEWS_CARD_AFTER.format(days=day_word(days))
    place = ranking(scene.roster).index(event.actor) + 1
    return texts.NEWS_CARD_PLACE.format(place=place)


async def plan_realm(
    deps: Deps, guild: discord.Guild, realm: Realm
) -> RealmPlan | None:
    """비교할 사람을 읽고 나머지의 기억을 지운다. 넥슨은 부르지 않는다. 비교할 사람이 없으면 None."""
    targets, names = await member_targets(deps, guild, realm)
    comparable = len(targets) >= MIN_MEMBERS
    # 비교를 쉬는 동안의 값은 남기지 않는다 — 재개할 때 묵은 변화가 쏟아진다.
    await service.prune(
        deps.session_factory, guild.id, realm, names if comparable else ()
    )
    return RealmPlan(realm, names, targets) if comparable else None


async def _judge_race(
    deps: Deps, guild_id: int, plan: RealmPlan, check: Check
) -> tuple[list[Event], Scene]:
    """직전 값과 비교하고 상태를 저장한다."""
    realm, now = plan.realm, check.now
    prev, pairs = await service.load_state(deps.session_factory, guild_id, realm)
    # 레벨은 내려가지 않는다 — 낮아졌으면 넥슨이 돌려준 옛 값이라 조회 실패로 본다.
    # 저장하면 다음 확인에서 같은 추월이 다시 나온다.
    current = {
        ocid: c
        for ocid in plan.names
        if (c := check.current.get(ocid)) is not None
        and (ocid not in prev or c.entry.level >= prev[ocid].level)
    }
    entries = {ocid: c.entry for ocid, c in current.items()}
    events, changed = detect(prev, entries, pairs, today=news_day(now))
    # 발송이 실패해도 같은 소식을 되풀이하지 않도록 먼저 저장한다.
    await service.save_state(deps.session_factory, guild_id, realm, entries, changed)
    scene = Scene(
        realm=realm,
        names=plan.names,
        current=current,
        roster={**prev, **entries},
        now=now,
        guild_id=guild_id,
    )
    return events, scene


async def check_realm(
    deps: Deps,
    guild_id: int,
    plan: RealmPlan,
    check: Check,
    *,
    enhanced: Sequence[Enhanced] = (),
    achieved: Sequence[Achieved] = (),
    members: int = 0,
) -> list[Message]:
    """순위 소식, 메이플 업적, 강화 소식 → 한 건에 메시지 하나.

    members = 이 월드의 참여 인원. 많은 월드에서 오늘의 카드를 다 썼으면 일일 소식으로 넘긴다(#128).
    """
    now = check.now
    events: list[Event] = []
    scene = Scene(plan.realm, {}, {}, {}, now, guild_id)
    if plan.names:
        events, scene = await _judge_race(deps, guild_id, plan, check)
    news = _arrange(events, enhanced, achieved)
    if members >= CAP_FROM:
        news = await _within_cap(deps, guild_id, plan.realm, news, now)
    messages = []
    for item in news:
        try:
            messages.append(await _message(deps, plan, check, scene, item))
        except Exception:  # 한 건의 오류가 다른 소식을 막지 않는다
            log.exception("소식 만들기 실패 (guild=%s)", guild_id)
    return messages


def _overnight(now: datetime) -> bool:
    """새벽을 쉬고 처음 하는 확인인지."""
    return now.hour == DAY_START_HOUR and now.minute < 15


async def _within_cap(
    deps: Deps,
    guild_id: int,
    realm: Realm,
    news: Sequence[Event | Enhanced | Achieved],
    now: datetime,
) -> list[Event | Enhanced | Achieved]:
    """오늘 카드로 올릴 소식. 넘친 것은 일일 소식의 줄로 남긴다. 밤사이 소식은 모두 합쳐 한 장으로 센다."""
    sf = deps.session_factory

    async def take() -> bool:
        return await service.take_card(
            sf, guild_id, realm, news_day(now), CARDS_PER_DAY
        )

    if not news:
        return []
    if _overnight(now):
        allowed = len(news) if await take() else 0
    else:
        allowed = 0
        while allowed < len(news) and await take():
            allowed += 1
    if over := [feat for item in news[allowed:] for feat in _spilled(realm, item)]:
        await service.add_overflow(sf, guild_id, over, now)
    return list(news[:allowed])


async def _message(
    deps: Deps,
    plan: RealmPlan,
    check: Check,
    scene: Scene,
    news: Event | Enhanced | Achieved,
) -> Message:
    """소식 하나에 그림 주소와 덧붙이는 말을 채워 만든다."""
    if isinstance(news, Enhanced):
        only = ""
        if news.feat.kind is FeatKind.STAR:
            only = await _only_one(deps, plan, check, news)
        image_url = await _picture(deps, news.ocid, check)
        news = replace(news, image_url=image_url, only=only)
    elif isinstance(news, Achieved):
        people = [
            replace(p, image_url=await _picture(deps, p.ocid, check))
            for p in news.people[:MAX_TOGETHER]
        ]
        news = replace(news, people=(*people, *news.people[MAX_TOGETHER:]))
    elif news.kind in (Kind.OVERTAKE, Kind.RECLAIM):
        scene = replace(scene, caption=await _caption(deps, news, scene))
    elif news.kind is Kind.APPROACH:
        scene = replace(scene, forecast=await _forecast(deps, news, scene, check))
    return await build_message(deps.nexon, news, scene, motion=deps.config.card_motion)


async def _only_one(deps: Deps, plan: RealmPlan, check: Check, top: Enhanced) -> str:
    """성공 소식의 하나뿐 한 줄 (#294). 조금이라도 모르면 빈 글이고, 응원이 나간다.

    누구 때문에 말하지 않았는지는 남기지 않는다. 로그에는 조건마다의 수만 적는다.
    """
    slot = ""
    try:
        async with asyncio.timeout(_ONLY_ONE_LIMIT):
            why, slot = await _judge_only_one(deps, plan, check, top)
    except Exception as exc:  # 이 문장 때문에 소식을 막지 않는다
        log.warning("하나뿐 문장을 만들지 못함: %s", type(exc).__name__)
        why = only_one.BROKEN
    check.only_one[why] += 1
    if why:
        return ""
    return texts.NEWS_ONLY_ONE.format(
        count=len(plan.targets), part=slot, star=top.feat.star
    )


async def _judge_only_one(
    deps: Deps, plan: RealmPlan, check: Check, top: Enhanced
) -> tuple[int, str]:
    """(막은 조건의 번호, 부위). 번호가 0 이면 말해도 된다. 주인공부터 받아, 막히면 친구의 장비는 묻지 않는다."""
    feat = top.feat
    if plan.joined or len(plan.targets) < only_one.MIN_FRIENDS:
        return 4, ""
    players = [Player(**vars(target)) for target in plan.targets]
    me = top.user_id, top.ocid
    hero = next((p for p in players if (p.discord_user_id, p.ocid) == me), None)
    if hero is None:
        return 2, ""

    async def gear(player: Player, max_age: timedelta | None = None):
        # 사람이 부른 조회가 아니라, 저장된 캐릭터를 고치지 않는다
        return await compare_data.refresh(
            deps, player, "item", max_age=max_age, background=True
        )

    for player in players:
        if player.ocid not in check.worn_before:
            check.worn_before[player.ocid] = compare_data.remembered("item", player)
    before = check.worn_before[hero.ocid]
    got = await gear(hero, compare_data.age_since("item", feat.at))
    if isinstance(got.value, Missing):
        return 3, ""
    mine = only_one.find_mine(got.value, hero.ocid, feat)
    # 소식 전부터 그 별이었으면, 낀 것은 그대로고 이름이 같은 여벌을 강화했다
    old = before and before.at < feat.at
    if mine is None or (old and only_one.find_mine(before.value, hero.ocid, feat)):
        return 3, ""

    others = [p for p in players if p is not hero]
    theirs = await asyncio.gather(*map(gear, others))
    if any(isinstance(their.value, Missing) for their in theirs):
        return 4, ""
    friends = [
        only_one.Friend(
            player.nickname,
            player.ocid,
            worn.value,
            check.stars.get(player.discord_user_id, ()),
        )
        for player, worn in zip((hero, *others), (got, *theirs), strict=True)
    ]
    why = only_one.blocked(feat, mine, friends[0], friends[1:])
    return why, only_one.slot_of(mine)


def _arrange(
    events: Sequence[Event],
    enhanced: Sequence[Enhanced],
    achieved: Sequence[Achieved],
) -> list[Event | Enhanced | Achieved]:
    def order(news: Event | Enhanced | Achieved) -> int:
        if isinstance(news, Achieved):
            return _ORDER.index(daily.GAME)
        kind = news.feat.kind if isinstance(news, Enhanced) else news.kind
        return _ORDER.index(kind)

    by_star = sorted(enhanced, key=lambda e: enhance.order(e.feat))
    return sorted([*events, *achieved, *by_star], key=order)


def _spilled(realm: Realm, news: Event | Enhanced | Achieved) -> list[daily.Feat]:
    """즉시 카드로 올리지 않는 소식 → 일일 소식의 줄. 하루가 지나면 달라지는 격차는 적지 않는다."""
    if isinstance(news, Achieved):
        return [
            daily.Feat(realm, person.ocid, daily.GAME, id=news.item.id)
            for person in news.people
        ]
    if isinstance(news, Enhanced):
        return [daily.Feat(realm, news.ocid, news.feat.kind.value, news.feat.star)]
    return [daily.Feat(realm, news.actor, news.kind.value, others=news.others)]


async def _picture(deps: Deps, ocid: str, check: Check) -> str | None:
    """카드에 설 캐릭터의 그림 주소. 이번에 조회하지 않은 캐릭터만 넥슨에 한 번 묻는다."""
    if ocid in check.current:
        return check.current[ocid].image_url
    if ocid not in check.pictures:  # 실패(None)도 다시 부르지 않는다
        check.pictures[ocid] = await service.picture_url(deps, ocid)
    return check.pictures[ocid]


async def check_guild(deps: Deps, plan: GuildPlan, check: Check) -> list[Message]:
    """한 서버를 확인한다. 돌려준 소식은 시간순이고 한 건씩 보낸다.

    경험치를 받지 못해 순위를 비교하지 못한 회차에도 이미 받은 강화 소식과 업적은 보낸다. 표시를 옮겨 다음에는
    나오지 않는다. 직전 값은 그대로라 순위의 변화는 복구 뒤에 나온다.
    """
    await _save_for_daily(deps, plan.guild_id, check)
    # 비교할 친구가 있는 월드의 대표 캐릭터. 순위를 비교하지 못한 회차에도 같다
    compared = {ocid for race in plan.realms for ocid in race.names}
    races = {race.realm: race for race in plan.realms}
    messages: list[Message] = []
    for realm in Realm:
        race = races.get(realm)
        mine = [
            replace(e, compared=e.ocid in compared)
            for e in check.enhanced.get(plan.guild_id, ())
            if e.realm is realm
        ]
        own = [a for a in check.achieved if a.item.instant and a.realm is realm]
        if race is None and not mine and not own:
            continue
        try:
            messages += await check_realm(
                deps,
                plan.guild_id,
                race or RealmPlan(realm, {}, ()),
                check,
                enhanced=mine,
                achieved=own,
                members=len(race.targets) if race else 0,
            )
        except Exception:  # 한 서버의 오류가 다른 서버의 소식을 막지 않는다
            log.exception("소식 확인 실패 (guild=%s realm=%s)", plan.guild_id, realm)
    messages.sort(key=lambda message: message.as_of)
    # 밤사이 소식은 소리가 없고, 낮에 여러 건이면 첫 건만 소리가 난다
    quiet = _overnight(check.now)
    return [replace(m, silent=quiet or i > 0) for i, m in enumerate(messages)]


async def _save_for_daily(deps: Deps, guild_id: int, check: Check) -> None:
    """바로 올리지 않는 메이플 업적을 다음 일일 소식의 줄로 남긴다 (#310)."""
    later = [a for a in check.achieved if not a.item.instant]
    if not later:
        return
    feats = [feat for a in later for feat in _spilled(a.realm, a)]
    try:
        await service.add_overflow(deps.session_factory, guild_id, feats, check.now)
    except Exception:  # 업적 때문에 다른 소식을 막지 않는다
        log.exception("메이플 업적 저장 실패 (guild=%s)", guild_id)


# ── 강화 소식 (#125) ────────────────────────────────────────────────────────


async def find_enhanced(
    bot: discord.Client, deps: Deps, plans: Sequence[GuildPlan], now: datetime
) -> tuple[dict[int, list[Enhanced]], Mapping[int, Sequence[enhance.Success] | None]]:
    """서버 → 올릴 강화 소식, 유저 → 20성 이상 성공. 유저마다 한 번 조회하고, 켜고 끈 것은 서버마다 본다."""
    sf = deps.session_factory
    ready = {plan.guild_id for plan in plans}
    names: dict[int, dict[int, str]] = {}
    switches: dict[int, dict[int, service.Switches]] = {}
    for guild_id in await _channels(deps):
        on = await service.enhance_switches(sf, guild_id)
        if guild_id in ready:
            names[guild_id] = member_names(bot.get_guild(guild_id), list(on))
            on = {uid: on[uid] for uid in names[guild_id]}
        switches[guild_id] = on
    # 멤버 목록을 못 받은 서버의 참여자는 조회하지 않지만 표시는 남긴다
    kept = [(uid, on) for by_user in switches.values() for uid, on in by_user.items()]
    await service.prune_marks(
        sf, {uid for uid, _ in kept}, {uid for uid, on in kept if on.enhance}
    )

    users: dict[int, bool] = {}  # 유저 → 큐브와 재설정도 볼지
    for guild_id, by_user in names.items():
        for uid in by_user:
            users[uid] = users.get(uid, False) or switches[guild_id][uid].enhance
    found, stars = await service.fetch_feats(deps, users, now)
    news: dict[int, list[Enhanced]] = {}
    for guild_id, by_user in names.items() if found else ():
        news[guild_id] = [
            Enhanced(
                name=name,
                character=target.nickname,
                ocid=target.ocid,
                realm=Realm.CHALLENGERS if is_challengers(target.world) else Realm.MAIN,
                feat=feat,
                user_id=uid,
            )
            for uid, name in by_user.items()
            for target, feat in found.get(uid, ())
        ]
    return news, stars


# ── 메이플 업적 (#309) ──────────────────────────────────────────────────────


async def find_achieved(
    bot: discord.Client, deps: Deps, plans: Sequence[GuildPlan], now: datetime
) -> dict[int, dict[int, list[Achievement]]]:
    """서버 → 유저 → 새로 이룬 업적. 유저마다 한 번 묻는다.

    소식을 끈 참여자도 몇 번째인지 세려고 묻는다. 소식에서는 `_celebrate` 가 뺀다.
    """
    from ..onboarding import renewal_notice  # 순환 import 회피

    sf = deps.session_factory
    ready = {plan.guild_id for plan in plans}
    kept: set[int] = set()
    asked: dict[int, set[int]] = {}
    # 전부터 참여하던 사람에게 묻는 범위가 는 것을 알리지 않은 서버에서는 켠 사람만 묻는다
    told = await renewal_notice.told(bot, sf)
    # 업적 소식을 닫았으면(`GAME_ACHIEVEMENTS=0`) 모두 끈 것과 같다. 묻지 않고 저장한 것을 지운다
    for guild_id in await _channels(deps) if deps.config.game_achievements else ():
        members = await service.achievement_members(sf, guild_id)
        if guild_id not in ready:
            kept |= (
                members.keys()
            )  # 멤버 목록을 못 받았다. 묻지 않고 저장한 것은 남긴다
            continue
        wanted = [uid for uid, on in members.items() if on or guild_id in told]
        asked[guild_id] = {*member_names(bot.get_guild(guild_id), wanted)}
        kept |= asked[guild_id]
    await service.prune_achievements(sf, kept)
    found = await service.fetch_achievements(deps, set().union(*asked.values()), now)
    return {
        guild_id: {uid: found[uid] for uid in users if uid in found}
        for guild_id, users in asked.items()
    }


async def _seats(
    deps: Deps, guild_id: int, user_ids: Collection[int]
) -> dict[int, tuple[Realm, Target]]:
    """유저 → 업적 소식에 설 대표 캐릭터. 업적의 월드는 알 수 없어 본서버가 먼저다. 캐릭터가 없으면 빠진다."""
    seats: dict[int, tuple[Realm, Target]] = {}
    for realm in Realm:
        for target in await get_targets(
            deps.session_factory, guild_id, user_ids=sorted(user_ids), realm=realm
        ):
            seats.setdefault(target.discord_user_id, (realm, target))
    return seats


async def _achievers(
    deps: Deps, guild: discord.Guild
) -> tuple[dict[int, str], set[int]]:
    """(업적 소식을 켜고 지금 서버에 있는 참여자 → 서버 별명, 끈 사람까지 지금 서버에 있는 참여자)."""
    if not deps.config.game_achievements:
        return {}, set()
    members = await service.achievement_members(deps.session_factory, guild.id)
    here = member_names(guild, list(members))
    return {uid: name for uid, name in here.items() if members[uid]}, {*here}


async def _celebrate(
    deps: Deps,
    guild: discord.Guild,
    found: Mapping[int, Sequence[Achievement]],
    now: datetime,
) -> list[Achieved]:
    """이번에 새로 이룬 업적 → 한 서버의 소식. 모두의 상태를 저장한 뒤에 부른다 (#310)."""
    if not found:
        return []
    names, everyone = await _achievers(deps, guild)
    seats = await _seats(deps, guild.id, found.keys() & names.keys())
    groups: dict[tuple[str, Realm, int], list[Achiever]] = {}
    for uid, (realm, target) in seats.items():
        for item in found[uid]:
            # 1인 격파는 나란히 세우지 않고 한 사람씩 올린다
            key = item.id, realm, uid if item.alone else 0
            person = Achiever(names[uid], target.nickname, target.ocid)
            groups.setdefault(key, []).append(person)
    if not groups:
        return []

    saved = await service.load_achievements(deps.session_factory, everyone)
    # 이번 확인에서 이룬 사람 수. 소식을 끈 사람도 센다
    times = Counter(item.id for uid in found.keys() & everyone for item in found[uid])
    day, told = _achieved_today.get(guild.id, (None, set()))
    if day != news_day(now):
        told = set()
    news = [
        Achieved(
            BY_ID[item_id],
            realm,
            tuple(people),
            _place(item_id, everyone, saved)
            if times[item_id] == 1 and item_id not in told
            else 0,
        )
        for (item_id, realm, _), people in groups.items()
    ]
    _achieved_today[guild.id] = news_day(now), told | times.keys()
    # 목록의 뒤가 대체로 더 큰 일이다. 맨 앞이 카드가 된다
    order = list(BY_ID)
    return sorted(news, key=lambda a: -order.index(a.item.id))


def _place(item_id: str, everyone: Collection[int], saved: Mapping[int, Saved]) -> int:
    """이 서버의 참여자 중 몇 번째로 이뤘는지. 업적 소식을 끈 사람도 이름 없이 센다. 말하지 않을 때는 0.

    참여자가 세 명보다 적으면 끈 사람이 누구인지 드러나 말하지 않는다. 네 번째부터와, 기준을 아직 못 잡은
    참여자가 있을 때도 같다. 그 사람이 먼저 이뤘을 수 있다.
    """
    known = (uid in saved and saved[uid].accounts for uid in everyone)
    if len(everyone) < 3 or not all(known):
        return 0
    place = sum(saved[uid].states.get(item_id, False) for uid in everyone)
    return place if place <= len(texts.NEWS_GAME_PLACES) else 0


async def still_here(
    bot: discord.Client, deps: Deps, plan: GuildPlan, check: Check
) -> tuple[GuildPlan, Check] | None:
    """넥슨을 기다리는 사이 참여를 취소했거나 서버를 떠났거나 소식을 끈 사람을 이번 회차에서 뺀다(#131).

    보내기 직전에 부른다. 그 사이 들어온 사람은 다음 회차부터다. 멤버 목록을 볼 수 없으면 None.
    """
    guild = bot.get_guild(plan.guild_id)
    if guild is None or not await _members_ready(guild):
        return None
    realms = []
    for before in plan.realms:
        now = await plan_realm(deps, guild, before.realm)
        if now is None:
            continue
        names = {ocid: n for ocid, n in now.names.items() if ocid in before.names}
        targets = [t for t in now.targets if t.ocid in names]
        joined = len(targets) < len(now.targets)
        realms.append(RealmPlan(before.realm, names, targets, joined))

    enhanced = check.enhanced.get(guild.id, ())
    if enhanced:
        on = await service.enhance_switches(deps.session_factory, guild.id)
        here = member_names(guild, list(on))
        enhanced = [
            e
            for e in enhanced
            if e.user_id in here and on[e.user_id].allow(e.feat.kind)
        ]
    achieved: Sequence[Achieved] = ()
    try:
        found = check.found.get(guild.id, {})
        achieved = await _celebrate(deps, guild, found, check.now)
    except Exception:  # 업적 때문에 다른 소식을 막지 않는다
        log.exception("메이플 업적 소식 실패 (guild=%s)", guild.id)
    check = replace(check, enhanced={guild.id: enhanced}, achieved=achieved)
    return replace(plan, realms=realms), check


# ── 발송 ────────────────────────────────────────────────────────────────────


async def _send(
    bot: discord.Client,
    deps: Deps,
    channels: Sequence[tuple[int, int]],
    messages: Sequence[Message],
    *,
    apart: bool = False,
) -> int:
    """보낸 수. apart 면 한 건씩, 아니면 한 메시지에 담는다.

    보낼 수 없는 채널은 멈추고, 일시 오류면 이번만 건너뛴다. 다시 보내지는 않는다.
    """
    posts = [[message] for message in messages] if apart else [messages]
    sent = 0
    for guild_id, channel_id in channels:
        for post in posts:
            try:
                if not await _post(bot, channel_id, post):
                    log.info("소식을 멈춤 (guild=%s channel=%s)", guild_id, channel_id)
                    await service.stop_channel(
                        deps.session_factory, guild_id, channel_id
                    )
                    break
                sent += 1
            except Exception as exc:  # 한 건의 오류가 다른 소식과 채널을 막지 않는다
                log.warning(
                    "소식 발송 실패 (channel=%s): %s",
                    channel_id,
                    exc
                    if isinstance(exc, discord.HTTPException)
                    else type(exc).__name__,
                )
    if sent:
        await metrics.count(deps.session_factory, metrics.Item.NEWS_SENT, sent)
    return sent


def payload(messages: Sequence[Message]) -> dict[str, Any]:
    """소식 메시지의 모양(`channel.send` 의 인자). 본문, 첨부, 버튼, 알림 소리를 모두 여기서 정한다.

    본문 글과 큰 첨부 그림이고, 두 월드의 일일 소식이 함께거나 소식이 아닌 안내면 임베드다.
    """
    from .commands import message_view  # 순환 import 회피

    top = messages[0]
    alone = len(messages) == 1 and not top.bundled
    if not alone:
        shape = {"embeds": [message.to_embed() for message in messages]}
    else:
        # 별명에 든 주소가 미리보기로 펼쳐지지 않게 한다. 첨부 그림은 그대로 보인다
        shape = {"content": top.to_content(), "suppress_embeds": True}
    return shape | {
        "files": [file for message in messages for file in message.to_files()],
        "view": message_view(
            top.compare,
            top.item,
            top.graph,
            aim=any(message.aim for message in messages),
            cheer=alone and top.cheer,
        ),
        "allowed_mentions": discord.AllowedMentions.none(),
        "silent": all(message.silent for message in messages),
    }


async def _post(
    bot: discord.Client, channel_id: int, messages: Sequence[Message]
) -> bool:
    """채널에 올렸으면 True, 채널이 없거나 권한이 없으면 False. 그 밖의 오류는 예외 그대로."""
    try:
        channel = bot.get_channel(channel_id) or await bot.fetch_channel(channel_id)
        if not _can_post(channel):
            return False
        await channel.send(**payload(messages))
    except (discord.NotFound, discord.Forbidden) as exc:
        if exc.code in _CLOSED_CODES:
            return False
        raise
    return True


def _can_post(channel: discord.abc.Messageable) -> bool:
    """필요한 권한이 다 있는지. 링크 첨부만 없으면 오류 없이 글이 비어 나가므로 보내기 전에 본다."""
    from ..settings.server import SEND_PERMISSIONS, missing_permissions  # 순환 import

    me = getattr(getattr(channel, "guild", None), "me", None)
    if me is None:  # 봇의 역할을 아직 모른다. 보내 보면 안다
        return True
    needed = set(SEND_PERMISSIONS)
    if isinstance(channel, discord.Thread):  # 스레드는 다른 권한으로 쓴다
        needed.discard("send_messages")
    return not missing_permissions(channel, me, needed)


async def _members_ready(guild: discord.Guild) -> bool:
    """멤버 목록이 갖춰졌는지. 없으면 한 번 받아 온다 — 비어 있으면 전원이 떠난 것처럼 보인다."""
    if getattr(
        guild, "unavailable", False
    ):  # 디스코드 장애. 오류로 채널을 멈추지 않게 쉰다
        return False
    if guild.chunked:
        return True
    try:
        await asyncio.wait_for(guild.chunk(), _CHUNK_TIMEOUT)
    except (discord.DiscordException, TimeoutError) as exc:
        log.warning("멤버 목록 수신 실패 — 소식 건너뜀 (guild=%s): %s", guild.id, exc)
        return False
    return True


async def _remove_boards(bot: discord.Client, deps: Deps) -> None:
    """채널에 남은 옛 참여 현황판을 지운다 — 나중에 참여를 취소한 사람의 이름도 계속 보인다."""
    for channel_id, message_id in await service.boards(deps.session_factory):
        channel = bot.get_partial_messageable(channel_id)
        try:
            await channel.get_partial_message(message_id).delete()
        except Exception as exc:
            log.warning("옛 현황판 삭제 실패 (channel=%s): %s", channel_id, exc)
            if getattr(exc, "status", None) not in (400, 403, 404):
                continue  # 일시 오류 — 다음 확인 때 다시 지운다
        await service.forget_board(deps.session_factory, channel_id, message_id)


async def _channels(deps: Deps) -> dict[int, list[tuple[int, int]]]:
    """소식을 켠 서버 → 보낼 채널."""
    by_guild: dict[int, list[tuple[int, int]]] = {}
    for guild_id, channel_id in await service.enabled_channels(deps.session_factory):
        by_guild.setdefault(guild_id, []).append((guild_id, channel_id))
    return by_guild


async def collect(bot: discord.Client, deps: Deps) -> list[GuildPlan]:
    """소식을 켠 서버마다 비교할 사람을 모은다. 넥슨은 부르지 않는다."""
    plans: list[GuildPlan] = []
    for guild_id, channels in (await _channels(deps)).items():
        guild = bot.get_guild(guild_id)
        if guild is None or not await _members_ready(guild):
            continue
        realms: list[RealmPlan] = []
        for realm in Realm:
            try:
                if (plan := await plan_realm(deps, guild, realm)) is not None:
                    realms.append(plan)
            except Exception:  # 한 서버의 오류가 다른 서버의 소식을 막지 않는다
                log.exception(
                    "소식 대상 읽기 실패 (guild=%s realm=%s)", guild_id, realm
                )
        plans.append(GuildPlan(guild_id, channels, realms))
    return plans


# ── 일일 소식 (#126) ────────────────────────────────────────────────────────


async def run_daily(
    bot: discord.Client, deps: Deps, check: Check, asked: Collection[str]
) -> None:
    """새로 이룬 레벨과 기록, 전투력 역전을 서버마다 한 메시지로 보낸다.

    asked = 이번 확인에서 이미 조회한 캐릭터. 비교 상대가 없어 빠진 캐릭터만 더 조회한다.
    """
    sf = deps.session_factory
    channels = await _channels(deps)
    # 멤버 목록을 보지 않는다 — 못 받은 서버의 참여자가 빠지면 그 최고값이 지워진다.
    teams = {
        (guild_id, realm): await get_targets(sf, guild_id, realm=realm)
        for guild_id in channels
        for realm in Realm
    }
    targets = {t.ocid: t for team in teams.values() for t in team}
    rest = [t for ocid, t in targets.items() if ocid not in asked]
    current = {**check.current, **await service.fetch_current(deps, rest)}
    found = [t for ocid, t in targets.items() if ocid in current]
    if targets and not found:
        log.warning("일일 소식 미룸: 아무의 기본 정보도 받지 못함")
        return  # 넥슨 장애. 오늘 표시를 남기지 않아 다음 확인에서 다시 한다

    weekly = {ocid for ocid, t in targets.items() if is_challengers(t.world)}
    bests = {
        ocid: _rename(best, daily.WEEKLY_POWER, "power") if ocid in weekly else best
        for ocid, best in (await service.load_bests(sf, targets)).items()
    }
    values = await _daily_values(deps, found, current, bests)
    feats: dict[int, list[daily.Feat]] = {}
    for (guild_id, realm), team in teams.items():
        for ocid in (t.ocid for t in team if t.ocid in values):
            new = daily.judge(bests.get(ocid, {}), values[ocid])
            feats.setdefault(guild_id, []).extend(
                daily.Feat(realm, ocid, kind, value) for kind, value in new.items()
            )
        feats.setdefault(guild_id, []).extend(_overtakes(realm, team, bests, values))
    # 발송이 실패하거나 봇이 다시 떠도 같은 소식을 되풀이하지 않도록 먼저 저장한다.
    saved = {
        ocid: _rename(got, "power", daily.WEEKLY_POWER) if ocid in weekly else got
        for ocid, got in values.items()
    }
    await service.save_daily(sf, check.now, saved, feats, keep=targets)

    for ocid, got in values.items():
        best = bests.setdefault(ocid, {})
        best.update(
            {kind: max(value, best.get(kind, 0)) for kind, value in got.items()}
        )
    sent = 0
    for guild_id, places in channels.items():
        try:
            guild = bot.get_guild(guild_id)
            if guild is None or not await _members_ready(guild):
                continue  # 줄이 남아 다음 일일 소식에 합쳐진다
            messages = await _daily_messages(deps, guild, current, bests, check.now)
            if messages:
                sent += await _send(bot, deps, places, messages)
        except Exception:  # 한 서버의 오류가 다른 서버의 소식을 막지 않는다
            log.exception("일일 소식 실패 (guild=%s)", guild_id)
    log.info("일일 소식: 캐릭터 %d · 발송 %d", len(values), sent)


def _rename(values: Mapping[str, int], old: str, new: str) -> dict[str, int]:
    """종류 old 의 이름을 new 로. 원래 있던 new 는 다른 월드에서 잰 값이라 버린다."""
    return {new if k == old else k: v for k, v in values.items() if k != new}


def _overtakes(
    realm: Realm,
    team: Sequence[Target],
    bests: Mapping[str, Mapping[str, int]],
    values: Mapping[str, Mapping[str, int]],
) -> list[daily.Feat]:
    """한 서버·한 월드의 전투력 역전 (#285). bests 는 이번 값을 반영하기 전의 최고값이다."""
    before = {
        t.ocid: b["power"] for t in team if "power" in (b := bests.get(t.ocid, {}))
    }
    after = {
        o: max(old, values.get(o, {}).get("power", 0)) for o, old in before.items()
    }
    return [
        daily.Feat(realm, ocid, daily.POWER_OVERTAKE, others=others)
        for ocid, others in daily.power_overtakes(before, after).items()
    ]


async def _daily_values(
    deps: Deps,
    targets: Sequence[Target],
    current: Mapping[str, service.Current],
    bests: Mapping[str, Mapping[str, int]],
) -> dict[str, dict[str, int]]:
    """ocid → 종류 → 이번 값. 못 받은 종류는 없다. bests 는 이번 값을 반영하기 전의 최고값이다."""
    values = {t.ocid: {"level": current[t.ocid].entry.level} for t in targets}
    # 챌린저스에는 유니온이 없다.
    mains = [t for t in targets if not is_challengers(t.world)]
    for ocid, union in (await service.fetch_unions(deps, mains)).items():
        values[ocid]["union"] = union
    for target in targets:
        # `/비교` 가 미리 받아 둔 값이 있으면 넥슨을 부르지 않는다. 두 화면의 숫자도 같다.
        got = await compare_data.refresh(deps, Player(**vars(target)), "power")
        if not isinstance(got.value, compare_data.Power):
            continue
        # 계산하지 못해 7일 최고값으로 대신한 값은 첫 최고값으로 쓰지 않는다. 계산이 돌아온 날 강해지지 않은
        # 사람의 소식이 나온다. 최고값이 이미 있으면 함께 본다. 빼면 `/비교` 에서 앞선 친구를 앞질렀다고 한다.
        # 챌린저스는 늘 7일 최고값이라 그대로 쓴다.
        if (
            got.value.estimated
            or is_challengers(target.world)
            or "power" in bests.get(target.ocid, {})
        ):
            values[target.ocid]["power"] = got.value.value
    return values


async def _daily_messages(
    deps: Deps,
    guild: discord.Guild,
    current: Mapping[str, service.Current],
    bests: Mapping[str, Mapping[str, int]],
    now: datetime,
) -> list[Message]:
    """서버의 보낼 줄을 꺼내 realm 마다 메시지 하나로. 지금 참여 중이 아닌 사람의 줄은 버린다."""
    feats = await service.take_pending(deps.session_factory, guild.id)
    feats = await _settle_achievements(deps, guild, feats)
    messages: list[Message] = []
    for realm in Realm:
        own = [feat for feat in feats if feat.realm is realm]
        if not own:
            continue
        team, names = await member_targets(deps, guild, realm)
        own = await _settle(deps, guild.id, own, team)
        own = _still_ahead(own, names, bests)
        nicknames = {t.ocid: t.nickname for t in team}
        stars = daily.arrange(feat for feat in own if feat.ocid in names)
        if not stars:
            continue
        people = [
            Person(
                names[ocid],
                nicknames[ocid],
                current[ocid].image_url if ocid in current else None,
                done,
                {o: (names[o], nicknames[o]) for feat in done for o in feat.others},
            )
            for ocid, done in stars
        ]
        place = None
        if len(people) == 1 and len(people[0].feats) == 1 and len(names) > 1:
            [feat] = people[0].feats
            if feat.kind in daily.KINDS:
                place = daily.place(bests, names, feat)
        messages.append(
            await build_daily(
                deps.nexon,
                realm,
                people,
                now,
                guild_id=guild.id,
                place=place,
                motion=deps.config.card_motion,
            )
        )
    return messages


async def _settle_achievements(
    deps: Deps, guild: discord.Guild, feats: Sequence[daily.Feat]
) -> list[daily.Feat]:
    """메이플 업적의 줄을 그 사람의 지금 대표 캐릭터 자리로 옮긴다. 월드도 다시 정한다 (#310).

    그 사이 업적 소식을 껐거나 서버를 떠난 사람의 것과 목록에서 없어진 업적은 버린다.
    """
    lines = [f for f in feats if f.kind == daily.GAME and f.id in BY_ID]
    settled = [f for f in feats if f.kind != daily.GAME]
    if not lines:
        return settled
    names, _ = await _achievers(deps, guild)
    seats = await _seats(deps, guild.id, names.keys())
    owners = await service.owners(deps.session_factory, seats, {f.ocid for f in lines})
    moved = []
    for line in lines:
        if line.ocid in owners:
            realm, target = seats[owners[line.ocid]]
            moved.append(replace(line, realm=realm, ocid=target.ocid))
    return settled + list(dict.fromkeys(moved))  # 같은 업적은 한 번만


def _still_ahead(
    feats: Sequence[daily.Feat],
    names: Collection[str],
    bests: Mapping[str, Mapping[str, int]],
) -> list[daily.Feat]:
    """전투력 역전의 상대를 지금 참여 중이고 여전히 뒤에 있는 사람으로 줄인다. 남지 않는 줄은 버린다.

    못 보내 하루 묵은 줄은 그사이 상대가 다시 앞질렀을 수 있다.
    """

    def power(ocid: str) -> int:
        return bests.get(ocid, {}).get("power", 0)

    kept = []
    for feat in feats:
        if feat.kind == daily.POWER_OVERTAKE:
            mine = power(feat.ocid)
            left = [o for o in feat.others if o in names and power(o) < mine]
            if not left:
                continue
            feat = replace(feat, others=tuple(left))
        kept.append(feat)
    return kept


async def _settle(
    deps: Deps, guild_id: int, feats: Sequence[daily.Feat], team: Sequence[Target]
) -> list[daily.Feat]:
    """상한을 넘친 소식(#128)을 그 사람의 대표 캐릭터 자리로 옮긴다.

    그 사이 참여를 취소했거나 서버를 떠난 사람, 캐릭터를 뺀 사람, 그 종류를 끈 사람의 것은 버린다.
    """
    spilled = [feat for feat in feats if feat.kind in daily.INSTANT]
    if not spilled:
        return list(feats)
    sf = deps.session_factory
    seats = {t.discord_user_id: t.ocid for t in team}
    ocids = {ocid for feat in spilled for ocid in (feat.ocid, *feat.others)}
    owners = await service.owners(sf, seats, ocids)
    switches = await service.enhance_switches(sf, guild_id)

    settled = [feat for feat in feats if feat.kind not in daily.INSTANT]
    for feat in spilled:
        uid = owners.get(feat.ocid)
        if uid is None:
            continue
        others = tuple(seats[owners[ocid]] for ocid in feat.others if ocid in owners)
        if feat.kind in FeatKind:
            if uid not in switches or not switches[uid].allow(FeatKind(feat.kind)):
                continue
        elif not others:
            continue
        settled.append(replace(feat, ocid=seats[uid], others=others))
    return settled


async def run_news_job(bot: discord.Client, deps: Deps) -> None:
    """볼 사람을 모아 캐릭터마다 한 번 조회하고, 서버마다 판정해 보낸다 (#130)."""
    from ..onboarding import renewal_notice, share_notice  # 순환 import 회피

    if renewal_notice.settled():  # 지운 것은 되돌려도 돌아오지 않는다 (#355)
        await _remove_boards(bot, deps)
    await renewal_notice.run(bot, deps)
    await share_notice.run(bot, deps)
    now = datetime.now(KST)
    plans = await collect(bot, deps)
    targets = [t for plan in plans for realm in plan.realms for t in realm.targets]
    current = await service.fetch_current(deps, targets)
    try:
        enhanced, stars = await find_enhanced(bot, deps, plans, now)
    except Exception:  # 강화 소식 때문에 순위 소식을 막지 않는다
        log.exception("강화 소식 확인 실패")
        enhanced, stars = {}, {}
    try:
        found = await find_achieved(bot, deps, plans, now)
    except Exception:  # 업적 때문에 다른 소식을 막지 않는다
        log.exception("메이플 업적 확인 실패")
        found = {}
    check = Check(now, current, enhanced=enhanced, stars=stars, found=found)
    sent = 0
    for plan in plans:
        try:
            still = await still_here(bot, deps, plan, check)
        except Exception:  # 다음 회차에 다시 본다
            log.exception("소식 대상 다시 읽기 실패 (guild=%s)", plan.guild_id)
            continue
        if still and (messages := await check_guild(deps, *still)):
            sent += await _send(bot, deps, plan.channels, messages, apart=True)
    if plans:
        log.info(
            "소식 확인: 서버 %d · 캐릭터 %d · 발송 %d",
            len(plans),
            len(check.current),
            sent,
        )
    if check.only_one:  # 0 은 문장이 나온 수, 나머지는 막은 조건의 번호
        counts = " · ".join(f"{why}={n}" for why, n in sorted(check.only_one.items()))
        log.info("하나뿐 문장: %s", counts)
    if daily.due(now, await service.last_daily(deps.session_factory)):
        await run_daily(bot, deps, check, {t.ocid for t in targets})
