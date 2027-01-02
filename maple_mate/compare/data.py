"""비교할 사람과 그 값을 모은다. 받은 값은 메모리에 두고, 낡은 것만 넥슨에 다시 묻는다.

값은 `warm` 이 30분마다 미리 받아 두므로 보통은 부르지 않는다. 재시작 직후나 막 참여한 사람만 그 자리에서
받는다. 받지 못한 사람은 이유와 함께 빠진다. 넥슨 장애면 24시간 안에 받은 마지막 값을 대신 쓴다(#119).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, NamedTuple
from weakref import WeakValueDictionary

import discord

from ..bot import status, texts
from ..bot.embeds import Mate
from ..bot.status import Missing
from ..character.item import Worn, choose_worn
from ..character.service import fetch_best_power
from ..dependencies import Deps
from ..error_log import service as error_log
from ..history import luck
from ..history.luck import StillFilling, summarize
from ..history.service import get_history_targets
from ..history.starforce_data import MIN_TRIES
from ..news.rules import Entry
from ..news.service import to_entry
from ..nexon.client import KST, NexonClient
from ..nexon.errors import ErrorClass, NexonAPIError, to_error_log_type
from ..registration.realm import Realm
from ..registration.service import fetch_each
from . import limits, people
from .context import Context, Notice, Player

log = logging.getLogger(__name__)

FRESH = timedelta(minutes=40)  # 이 안에 받은 값은 다시 묻지 않는다
KEEP = timedelta(hours=24)  # 넥슨 장애 때 마지막 값으로 쓸 수 있는 동안
FAILED_FOR = timedelta(seconds=30)  # 실패한 사람을 다시 묻기까지
# 넥슨에 기록이 생기기를 기다리는 사람은 곧바로 다시 물어도 답이 같다.
_WAIT_FOR = dict.fromkeys(
    (Missing.NOT_UPDATED, Missing.NEW_CHARACTER), timedelta(minutes=30)
)
PERSON_LIMIT = 20.0  # 한 사람의 조회를 기다리는 시간(초)
LIMITS = {"luck": 8.0}
# 뒤에서 미리 계산할 때. 봇이 막 떠 표본이 없으면 한 사람의 1년 치에 10초 넘게 걸리기도 한다(#400).
BACKGROUND_LIMITS = {"luck": 60.0}
# 앱 키로 더 불러도 소용없는 상태(`NexonClient.app_key_result`)
BLOCKED = {"maintenance", "rejected", "limited"}
_UNKNOWN_OCID = (ErrorClass.INVALID_PARAM, ErrorClass.INVALID_ID)
_STATE_FOR = timedelta(minutes=5)  # 그 상태를 지금의 것으로 보는 동안
PICTURE_LIMIT = 1.5  # 그림을 기다리는 시간(초). 넘으면 실루엣
_CHUNK_LIMIT = 10.0


class Unavailable(Exception):
    """넥슨 장애인데 보여 줄 마지막 값도 없다. text 는 안내."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.text = text


class Nothing(Exception):
    """카드에 설 사람이 아무도 값이 없거나, 누른 사람만 값이 없다. 카드 대신 본인에게만 알린다."""

    def __init__(
        self,
        ctx: Context,
        missing: Sequence[tuple[str, Missing]],
        filling: Sequence[Player] = (),
    ) -> None:
        super().__init__()
        self.ctx = ctx
        self.missing = missing
        self.filling = filling  # missing 가운데 지난 강화를 받는 중인 사람
        self.text = "\n".join(status.missing_lines(missing))

    @property
    def notice(self) -> Notice:
        ctx = self.ctx
        me = [p for p in ctx.players if p.discord_user_id == ctx.me and ctx.shows(p)]
        embed = status.empty(self.text, mate=Mate.HELLO)
        return Notice(embed, cast=me, retry=True)


@dataclass(frozen=True)
class Power:
    value: int
    image_url: str | None
    entry: Entry | None
    # 최고 프리셋 계산값인지. 아니면 7일 최고값으로 대신한 것이라 훨씬 낮을 수 있다(ADR-0032)
    estimated: bool = False
    preset: int | None = None  # 계산값이 나온 장비 프리셋. 계산하지 못했으면 None
    preset_at: datetime | None = None  # 그 프리셋을 계산한 시각
    worn: Worn | None = None  # 계산에 쓴 장비. 재료를 일부만 받았거나 비었으면 None


@dataclass(frozen=True)
class Level:
    entry: Entry
    image_url: str | None

    @property
    def value(self) -> float:
        return self.entry.progress


@dataclass(frozen=True)
class Luck:
    value: int  # 100 − `상위 N%` 의 N. 클수록 운이 좋다
    tries: int  # 운을 낸 강화 횟수
    wins: int  # 그 가운데 성공한 횟수
    image_url: str | None = None  # 카드에 설 사람만 `with_images` 가 채운다


class Got(NamedTuple):
    value: Any  # Power, Level, Luck, Worn. 받지 못했으면 Missing
    at: datetime


@dataclass(frozen=True)
class Loaded:
    values: Mapping[Player, Any]
    missing: Sequence[tuple[str, Missing]]  # (서버 별명, 이유)
    as_of: datetime  # 가장 오래된 값의 시각
    outage: str | None = None  # 마지막 값을 썼으면 넥슨 장애 안내
    filling: Sequence[Player] = ()  # missing 가운데 지난 강화를 받는 중인 사람
    percent: int | None = None  # 그런 사람이 하나일 때 받은 만큼

    @property
    def stale(self) -> datetime | None:
        """마지막 값을 썼으면 카드에 적을 시각."""
        return self.as_of if self.outage else None


# (분야, `_whose`) → 값. 실패가 마지막 값을 지우지 않게 따로 둔다.
_values: dict[tuple[str, str | int], Got] = {}
_failed: dict[tuple[str, str | int], Got] = {}
# 같은 것을 둘이 함께 받지 않는다 — 호출이 두 배가 되고, 한쪽이 재료 응답을 버린다.
_locks: WeakValueDictionary[str | int, asyncio.Lock] = WeakValueDictionary()


def _whose(kind: str, player: Player) -> str | int:
    """누구의 값인지. 강화 운은 개인 키로 읽은 그 유저의 것이고, 나머지는 공개된 캐릭터의 것이다.

    대표 캐릭터가 같은 두 유저가 있을 수 있어, 강화 운을 ocid 로 찾으면 남의 값이 나온다.
    """
    return player.discord_user_id if kind == "luck" else player.ocid


async def participants(
    deps: Deps, guild: discord.Guild
) -> dict[Realm, Sequence[Player]]:
    """월드 → 지금 이 서버에 있는 참여자."""
    if not guild.chunked:
        await asyncio.wait_for(guild.chunk(), _CHUNK_LIMIT)
    found = await people.participants(deps.session_factory, guild.id)
    luck_off = await people.luck_off(deps.session_factory, guild.id)
    return {
        world: [
            Player(
                **vars(target),
                owner=member.display_name,
                luck_shown=target.discord_user_id not in luck_off,
            )
            for target in targets
            if (member := guild.get_member(target.discord_user_id)) is not None
        ]
        for world, targets in found.items()
    }


async def load(
    ctx: Context,
    kind: str,
    per: float,
    *,
    guest: Player | None = None,
    since: Mapping[Player, datetime] | None = None,
    without_me: bool = False,
) -> Loaded:
    """이 월드 참여자들의 값. 넥슨에 물어야 할 때만 유저별 간격 per 를 센다.

    guest = `ctx.players` 에 없지만 함께 보여 줄 나. 값이 없으면 막지 않고 이유만 남긴다.
    without_me = 내 값이 없어도 막지 않고 이유만 남긴다.
    since = 그 사람은 이 시각 뒤에 받은 값만 쓴다. 넥슨 장애면 그 전의 마지막 값도 표시와 함께 쓴다.

    볼 값이 없으면 Unavailable(넥슨 장애)이나 Nothing 을 올린다.
    """
    ages = {p: age_since(kind, at) for p, at in (since or {}).items()}
    players = [*ctx.players, guest] if guest else ctx.players
    known = {p: _known(kind, p, ages.get(p)) for p in players}
    stale = [p for p, got in known.items() if got is None]
    if stale:
        limits.spend(ctx.interaction, kind, per)
        fetched = await asyncio.gather(
            *(refresh(ctx.deps, p, kind, max_age=ages.get(p)) for p in stale)
        )
        known.update(zip(stale, fetched, strict=True))
    last: dict[Player, Got] = {}
    if outage := _outage(ctx, known, guest):
        failed = [p for p, g in known.items() if g.value is Missing.UNAVAILABLE]
        last = {p: g for p in failed if (g := remembered(kind, p))}
        known |= last
    got = {p: g for p, g in known.items() if not isinstance(g.value, Missing)}
    left_out = [p for p in known if p not in got and (p == guest or ctx.shows(p))]
    blocking = [p for p in left_out if p != guest]
    if any(ctx.shows(p) for p in got if p != guest):
        me = None if without_me else ctx.me
        blocking = [p for p in blocking if p.discord_user_id == me]
    if blocking:
        reasons = [(p.owner, known[p].value) for p in blocking]
        if outage and all(why is Missing.UNAVAILABLE for _, why in reasons):
            raise Unavailable(outage)
        raise Nothing(ctx, reasons, _filling(blocking, known))
    return Loaded(
        values={p: g.value for p, g in got.items()},
        missing=[(p.owner, known[p].value) for p in left_out],
        as_of=min(g.at for g in got.values()),
        outage=outage if last else None,
        filling=_filling(left_out, known),
    )


def _filling(players: Sequence[Player], known: Mapping[Player, Got]) -> list[Player]:
    return [p for p in players if known[p].value is Missing.LOADING]


def age_since(kind: str, at: datetime) -> timedelta:
    """at 뒤에 받은 값만 남는 나이. 1초보다 작으면 방금 받은 값도 못 쓴다."""
    age = min(FRESH, datetime.now(KST) - at)
    return max(age, timedelta(seconds=1))


def _outage(
    ctx: Context, known: Mapping[Player, Got], guest: Player | None
) -> str | None:
    """넥슨 장애면 안내, 아니면 None. 앱 키가 막혔거나 카드에 설 사람을 모두 조회하지 못한 때다."""
    failed = {
        p: g.value is Missing.UNAVAILABLE for p, g in known.items() if ctx.shows(p)
    }
    nobody = all(bad for p, bad in failed.items() if p != guest)
    state, at = ctx.deps.nexon.app_key_result or ("ok", None)
    if at and datetime.now(KST) - at >= _STATE_FOR:
        state = "ok"
    if nobody or (any(failed.values()) and state in BLOCKED):
        if state == "maintenance":
            return texts.COMPARE_MAINTENANCE
        return texts.COMPARE_UNAVAILABLE
    return None


def left_out(ctx: Context, kind: str) -> dict[Player, Missing]:
    """값을 받지 못해 이 월드의 카드에서 빠진 참여자와 이유. 이미 물은 것만 보고 넥슨에 묻지 않는다."""
    known = {
        p: got
        for p in ctx.players
        if (got := _known(kind, p) or _failed.get((kind, _whose(kind, p))))
    }
    outage = _outage(ctx, known, None)  # 장애면 마지막 값으로 선다
    return {
        p: got.value
        for p, got in known.items()
        if isinstance(got.value, Missing)
        and not (outage and got.value is Missing.UNAVAILABLE and remembered(kind, p))
    }


def knows(kind: str, player: Player) -> bool:
    """이 사람의 값이나 값이 없는 이유를 이미 아는지. 받는 중인 것은 아직 모르는 것이다. 넥슨에 묻지 않는다."""
    got = _known(kind, player)
    return got is not None and got.value is not Missing.LOADING


def remembered(kind: str, player: Player) -> Got | None:
    """24시간 안에 받은 마지막 값. 넥슨에 묻지 않는다."""
    got = _values.get((kind, _whose(kind, player)))
    if got is None or isinstance(got.value, Missing):
        return None
    return got if datetime.now(KST) - got.at < KEEP else None


async def with_images(
    ctx: Context, loaded: Loaded, players: Sequence[Player]
) -> Loaded:
    """강화 운의 값에 이 사람들의 그림 주소를 채운다."""

    async def pictured(player: Player) -> Luck:
        url = await image_url(ctx.deps, player)
        return replace(loaded.values[player], image_url=url)

    found = await asyncio.gather(*map(pictured, players))
    values = {**loaded.values, **dict(zip(players, found, strict=True))}
    return replace(loaded, values=values)


async def image_url(deps: Deps, player: Player) -> str | None:
    """그림 주소는 레벨과 함께 온다. 지금 받지 못하면 마지막에 받은 주소를 쓴다."""
    got = await picture(refresh(deps, player, "level"), None)
    if got is None or isinstance(got.value, Missing):
        got = remembered("level", player)
    return got and got.value.image_url


async def refresh(
    deps: Deps,
    player: Player,
    kind: str,
    *,
    max_age: timedelta | None = None,
    background: bool = False,
) -> Got:
    """한 사람의 값을 받는다. 기다리는 사이 다른 조회가 받아 두었으면 그 값을 쓴다.

    background = 아무도 부르지 않은 미리 받기. 방금 실패했거나 받는 중이던 사람도 다시 받고, 저장된 캐릭터는
    고치지 않는다.
    """
    whose = _whose(kind, player)
    lock = _locks.setdefault(whose, asyncio.Lock())
    limit = None if background else LIMITS.get(kind, PERSON_LIMIT)
    try:
        async with asyncio.timeout(limit):
            await lock.acquire()
    except TimeoutError:  # 뒤에서 오래 계산하는 중이다. 화면은 기다리지 않는다
        if kind != "luck":
            return Got(Missing.UNAVAILABLE, datetime.now(KST))
        return _late(deps, player)
    try:
        known = _known(kind, player, max_age)
        again = known and (_is_failure(known) or known.value is Missing.LOADING)
        if known and not (background and again):
            return known
        try:
            value = await _fetch(deps, player, kind, background)
        except TimeoutError:
            return _late(deps, player)
        got = Got(value, datetime.now(KST))
        if _locks.get(whose) is not lock:  # 받는 동안 `forget` 했다
            return got
        if _is_failure(got):
            _failed[kind, whose] = got
        else:
            _keep(kind, whose, got)
        # 전투력을 받으면 레벨과 장비도 함께 온다.
        if isinstance(value, Power):
            if value.entry:
                level = Level(value.entry, value.image_url)
                _keep("level", player.ocid, Got(level, got.at))
            if value.worn:
                _keep("item", player.ocid, Got(value.worn, got.at))
        return got
    finally:
        lock.release()


def _late(deps: Deps, player: Player) -> Got:
    """강화 운을 기다리는 시간이 지났다.

    넥슨이 답하지 않으면 장애다. 막 뜬 봇은 견줄 표본부터 만드느라 계산이 길다. 그것은 불러올 수 없는 것이 아니라
    조금 뒤면 나온다. 그래도 마지막 값이 있으면 그것을 보인다.
    """
    user_id = player.discord_user_id
    counting = user_id not in luck.asking and remembered("luck", player) is None
    soon = counting and deps.config.luck_backfill
    why = Missing.LOADING if soon else Missing.UNAVAILABLE
    got = _failed["luck", user_id] = Got(why, datetime.now(KST))
    return got


def _keep(kind: str, whose: str | int, got: Got) -> None:
    """앞선 실패는 지운다 — 나중에 이 값이 `since` 보다 낡으면 그 실패가 답이 된다."""
    _values[kind, whose] = got
    _failed.pop((kind, whose), None)


def forget(user_id: int) -> None:
    """키를 지우거나 바꿨을 때. 앞 키로 읽은 강화 운을 잊는다. 지금 받고 있는 값도 남지 않는다."""
    for kept in (_values, _failed):
        kept.pop(("luck", user_id), None)
    _locks.pop(user_id, None)


def forget_old() -> None:
    now = datetime.now(KST)
    for key in [key for key, got in _values.items() if now - got.at >= KEEP]:
        del _values[key]
    for key in [key for key, got in _failed.items() if now - got.at >= _again(got)]:
        del _failed[key]


def _is_failure(got: Got) -> bool:
    """강화 기록이 없거나 적은 것, 지난 기록을 받는 중인 것은 실패가 아니라 답이다."""
    answers = (Missing.LOADING, Missing.NO_HISTORY, Missing.FEW_TRIES)
    return isinstance(got.value, Missing) and got.value not in answers


def _again(failure: Got) -> timedelta:
    """이 실패를 기억하는 동안. 그 사이에는 누가 눌러도 넥슨에 다시 묻지 않는다."""
    return _WAIT_FOR.get(failure.value, FAILED_FOR)


async def picture[T](waiting: Awaitable[T], instead: T) -> T:
    """그림을 잠깐만 기다린다. 늦으면 instead."""
    try:
        return await asyncio.wait_for(waiting, PICTURE_LIMIT)
    except TimeoutError:
        return instead


def _known(kind: str, player: Player, max_age: timedelta | None = None) -> Got | None:
    now, key = datetime.now(KST), (kind, _whose(kind, player))
    got, failure = _values.get(key), _failed.get(key)
    if got and now - got.at < (max_age or FRESH):
        return got
    if failure and now - failure.at < _again(failure):
        return failure
    return None


async def _fetch(
    deps: Deps, player: Player, kind: str, background: bool
) -> Power | Level | Luck | Worn | Missing:
    async def fetch(ocid: str) -> Power | Level | Worn | Missing:
        try:
            return await _FETCH[kind](deps, ocid)
        except NexonAPIError as exc:
            if exc.error_class is ErrorClass.DATA_NOT_READY:
                return Missing.NOT_UPDATED
            # `fetch_each` 는 넥슨이 모르는 ocid 를 다시 찾아 저장된 것을 바꾼다. 사람이 부른 조회에서만 한다.
            if background and exc.error_class in _UNKNOWN_OCID:
                return Missing.UNAVAILABLE
            raise

    seconds = BACKGROUND_LIMITS if background else LIMITS
    try:
        async with asyncio.timeout(seconds.get(kind, PERSON_LIMIT)):
            if kind == "luck":
                return await _luck(deps, player)
            [outcome] = await fetch_each(
                targets=[player],
                nexon=deps.nexon,
                cipher=deps.cipher,
                session_factory=deps.session_factory,
                command="비교",
                fetch=fetch,
            )
    except TimeoutError:
        log.warning("비교 값 조회 시간 초과 (%s, %s)", kind, player.ocid)
        if kind == "luck" and not background:
            raise
        return Missing.UNAVAILABLE
    except Exception:  # 한 사람의 이상한 응답이 모두의 카드를 막지 않는다
        log.warning("비교 값을 읽지 못함 (%s, %s)", kind, player.ocid, exc_info=True)
        return Missing.UNAVAILABLE
    return outcome.data if outcome.ok else Missing.UNAVAILABLE


async def _power(deps: Deps, ocid: str) -> Power | Missing:
    nexon = deps.nexon
    today = datetime.now(KST).date()
    nexon.forget(ocid)  # 다른 화면이 받아 둔 옛 응답과 섞이지 않게
    try:
        best = await fetch_best_power(nexon, ocid, today, cache=deps.combat_power_cache)
        basic = await nexon.character_basic(ocid)  # 계산하며 받은 응답을 다시 쓴다
        # 일부만 받았으면 응답을 이미 버려서, 장비를 보려면 넥슨을 또 부른다.
        complete = best.value is not None and best.complete
        worn = await _worn_again(nexon, ocid, best.preset) if complete else None
    finally:
        nexon.forget(ocid)  # 재료 응답이 한 명에 약 0.7MB
    if best.value is None:
        born = str(basic.get("character_date_create") or "")[:10]
        if born >= (today - timedelta(days=1)).isoformat():
            return Missing.NEW_CHARACTER
        return Missing.UNAVAILABLE
    image, entry = basic.get("character_image"), to_entry(basic)
    power = Power(best.value, image, entry, best.estimated)
    if complete:
        at = datetime.now(KST) if best.preset else None
        return replace(power, preset=best.preset, preset_at=at, worn=worn)
    if last := _computed(ocid):  # 한 번 덜 받은 것으로 보여 줄 세팅이 바뀌지 않게
        return replace(power, preset=last.preset, preset_at=last.preset_at)
    return power


async def _worn_again(nexon: NexonClient, ocid: str, preset: int | None) -> Worn | None:
    """전투력을 계산하며 받은 장비 응답을 다시 쓴다(넥슨 호출 0번). 장비 때문에 전투력을 잃지 않는다."""
    try:
        return choose_worn(await nexon.character_item_equipment(ocid), preset)
    except Exception:
        log.warning("장비를 읽지 못함 (%s)", ocid, exc_info=True)
        return None


def _computed(ocid: str) -> Power | None:
    """24시간 안에 프리셋을 계산한 전투력."""
    got = _values.get(("power", ocid))
    at = got and got.value.preset_at
    return got.value if at and datetime.now(KST) - at < KEEP else None


async def _level(deps: Deps, ocid: str) -> Level | Missing:
    basic = await deps.nexon.character_basic(ocid, fresh=True)
    entry = to_entry(basic)
    if entry is None:
        return Missing.UNAVAILABLE
    return Level(entry, basic.get("character_image"))


async def _luck(deps: Deps, player: Player) -> Luck | Missing:
    """개인 키로 읽는다. 아직 이 서버의 참여자인 사람만 읽고, 로그에는 오류의 종류만 남긴다."""
    try:
        targets = await get_history_targets(
            deps.session_factory, player.guild_id, [player.discord_user_id]
        )
        if not targets:
            return Missing.UNAVAILABLE
        target = replace(targets[0], ocid=player.ocid)
        summary = await summarize(deps, target, datetime.now(KST))
    except StillFilling:
        return Missing.LOADING
    except NexonAPIError as exc:
        if error_type := to_error_log_type(exc.error_class):
            await error_log.record(
                deps.session_factory,
                error_type=error_type,
                command="비교",
                guild_id=player.guild_id,
                discord_user_id=player.discord_user_id,
                target_ocid=player.ocid,
                detail=exc.code,
            )
        return Missing.UNAVAILABLE
    except Exception as exc:  # DB 오류의 원문에는 계정 식별자와 기록이 들어 있다
        log.warning("강화 기록을 읽지 못함 (%s, %s)", player.ocid, type(exc).__name__)
        return Missing.UNAVAILABLE
    if summary is None:
        return Missing.NO_HISTORY
    if summary.tries < MIN_TRIES:
        return Missing.FEW_TRIES
    return Luck(100 - summary.top, summary.tries, summary.wins)


async def _worn(deps: Deps, ocid: str) -> Worn | Missing:
    nexon = deps.nexon
    nexon.forget(ocid)
    try:
        equipment = await nexon.character_item_equipment(ocid)
    finally:
        nexon.forget(ocid)  # 응답이 한 명에 약 0.7MB
    last = _computed(ocid)
    return choose_worn(equipment, last and last.preset) or Missing.NOT_UPDATED


_FETCH = {"power": _power, "level": _level, "item": _worn}
