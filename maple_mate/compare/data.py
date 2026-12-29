"""비교할 사람과 그 값을 모은다. 받은 값은 메모리에 두고, 낡은 것만 넥슨에 다시 묻는다.

값은 `warm` 이 30분마다 미리 받아 두므로 보통은 부르지 않는다. 재시작 직후나 막 참여한 사람만 그 자리에서
받는다. 받지 못한 사람은 이유와 함께 빠진다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, NamedTuple
from weakref import WeakValueDictionary

import discord

from ..bot.cooldowns import SPEC_PER
from ..bot.status import Missing
from ..character.equipment_slots import SLOT_CHOICES
from ..character.item import ItemSlotView, find_slot_item, parse_item
from ..character.service import fetch_best_power
from ..dependencies import Deps
from ..news.rules import Entry
from ..news.service import to_entry
from ..nexon.client import KST
from ..nexon.errors import ErrorClass, NexonAPIError
from ..registration.realm import Realm
from ..registration.service import fetch_each
from . import limits, people
from .context import Context, Player

log = logging.getLogger(__name__)

FRESH = timedelta(minutes=40)  # 이 안에 받은 값은 다시 묻지 않는다
KEEP = timedelta(hours=24)  # 넥슨 장애 때 마지막 값으로 쓸 수 있는 동안
FAILED_FOR = timedelta(seconds=SPEC_PER)  # 실패한 사람을 다시 묻기까지
PERSON_LIMIT = 20.0  # 한 사람의 조회를 기다리는 시간(초)
PICTURE_LIMIT = 1.5  # 그림을 기다리는 시간(초). 넘으면 실루엣
_CHUNK_LIMIT = 10.0


class Unavailable(Exception):
    """아무의 값도 받지 못했다."""


@dataclass(frozen=True)
class Power:
    value: int
    image_url: str | None
    entry: Entry | None


@dataclass(frozen=True)
class Level:
    entry: Entry
    image_url: str | None

    @property
    def value(self) -> float:
        return self.entry.progress


Worn = Mapping[str, ItemSlotView]  # 부위 → 지금 낀 장비. 끼지 않은 부위는 없다


class Got(NamedTuple):
    value: Any  # Power, Level, Worn. 받지 못했으면 Missing
    at: datetime


@dataclass(frozen=True)
class Loaded:
    values: Mapping[Player, Any]
    missing: Sequence[tuple[str, Missing]]  # (서버 별명, 이유)
    as_of: datetime  # 가장 오래된 값의 시각


# (분야, ocid) → 값. 실패가 마지막 값을 지우지 않게 따로 둔다.
_values: dict[tuple[str, str], Got] = {}
_failed: dict[tuple[str, str], Got] = {}
# 같은 캐릭터를 둘이 함께 받지 않는다 — 호출이 두 배가 되고, 한쪽이 재료 응답을 버린다.
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


async def participants(
    deps: Deps, guild: discord.Guild
) -> dict[Realm, Sequence[Player]]:
    """월드 → 지금 이 서버에 있는 참여자."""
    if not guild.chunked:
        await asyncio.wait_for(guild.chunk(), _CHUNK_LIMIT)
    found = await people.participants(deps.session_factory, guild.id)
    return {
        world: [
            Player(**vars(target), owner=member.display_name)
            for target in targets
            if (member := guild.get_member(target.discord_user_id)) is not None
        ]
        for world, targets in found.items()
    }


async def load(ctx: Context, kind: str, per: float) -> Loaded:
    """이 월드 참여자들의 값. 넥슨에 물어야 할 때만 유저별 간격 per 를 센다."""
    known = {p: _known(kind, p.ocid) for p in ctx.players}
    stale = [p for p, got in known.items() if got is None]
    if stale:
        limits.spend(ctx.interaction, kind, per)
        fetched = await asyncio.gather(*(refresh(ctx.deps, p, kind) for p in stale))
        known.update(zip(stale, fetched, strict=True))
    got = {p: g for p, g in known.items() if not isinstance(g.value, Missing)}
    if not any(map(ctx.shows, got)):
        raise Unavailable
    return Loaded(
        values={p: g.value for p, g in got.items()},
        missing=[
            (p.owner, g.value)
            for p, g in known.items()
            if p not in got and ctx.shows(p)
        ],
        as_of=min(g.at for g in got.values()),
    )


async def refresh(
    deps: Deps, player: Player, kind: str, *, max_age: timedelta = FRESH
) -> Got:
    """한 사람의 값을 받는다. 기다리는 사이 다른 조회가 받아 두었으면 그 값을 쓴다."""
    key = kind, player.ocid
    lock = _locks.setdefault(player.ocid, asyncio.Lock())
    async with lock:
        if known := _known(kind, player.ocid, max_age):
            return known
        value = await _fetch(deps, player, kind)
        got = Got(value, datetime.now(KST))
        (_failed if isinstance(value, Missing) else _values)[key] = got
        # 전투력을 받으면 레벨도 함께 온다.
        if isinstance(value, Power) and value.entry:
            level = Level(value.entry, value.image_url)
            _values["level", player.ocid] = Got(level, got.at)
        return got


def forget_old() -> None:
    now = datetime.now(KST)
    for store, keep in ((_values, KEEP), (_failed, FAILED_FOR)):
        for key in [key for key, got in store.items() if now - got.at >= keep]:
            del store[key]


async def picture[T](waiting: Awaitable[T], instead: T) -> T:
    """그림을 잠깐만 기다린다. 늦으면 instead."""
    try:
        return await asyncio.wait_for(waiting, PICTURE_LIMIT)
    except TimeoutError:
        return instead


def _known(kind: str, ocid: str, max_age: timedelta = FRESH) -> Got | None:
    now = datetime.now(KST)
    for store, limit in ((_values, max_age), (_failed, FAILED_FOR)):
        got = store.get((kind, ocid))
        if got and now - got.at < limit:
            return got
    return None


async def _fetch(
    deps: Deps, player: Player, kind: str
) -> Power | Level | Worn | Missing:
    async def fetch(ocid: str) -> Power | Level | Worn | Missing:
        try:
            return await _FETCH[kind](deps, ocid)
        except NexonAPIError as exc:
            if exc.error_class is ErrorClass.DATA_NOT_READY:
                return Missing.NOT_UPDATED
            raise

    try:
        async with asyncio.timeout(PERSON_LIMIT):
            [outcome] = await fetch_each(
                targets=[player],
                nexon=deps.nexon,
                session_factory=deps.session_factory,
                command="비교",
                fetch=fetch,
            )
    except TimeoutError:
        log.warning("비교 값 조회 시간 초과 (%s, %s)", kind, player.ocid)
        return Missing.UNAVAILABLE
    except Exception:  # 한 사람의 이상한 응답이 모두의 카드를 막지 않는다
        log.warning("비교 값을 읽지 못함 (%s, %s)", kind, player.ocid, exc_info=True)
        return Missing.UNAVAILABLE
    return outcome.data if outcome.ok else Missing.UNAVAILABLE


async def _power(deps: Deps, ocid: str) -> Power | Missing:
    nexon = deps.nexon
    nexon.forget(ocid)  # 다른 화면이 받아 둔 옛 응답과 섞이지 않게
    try:
        best = await fetch_best_power(
            nexon, ocid, datetime.now(KST).date(), cache=deps.combat_power_cache
        )
        basic = await nexon.character_basic(ocid)  # 계산하며 받은 응답을 다시 쓴다
    finally:
        nexon.forget(ocid)  # 재료 응답이 한 명에 약 0.7MB
    if best.value is None:
        return Missing.UNAVAILABLE
    return Power(best.value, basic.get("character_image"), to_entry(basic))


async def _level(deps: Deps, ocid: str) -> Level | Missing:
    basic = await deps.nexon.character_basic(ocid, fresh=True)
    entry = to_entry(basic)
    if entry is None:
        return Missing.UNAVAILABLE
    return Level(entry, basic.get("character_image"))


async def _worn(deps: Deps, ocid: str) -> Worn:
    nexon = deps.nexon
    nexon.forget(ocid)
    try:
        equipment = await nexon.character_item_equipment(ocid)
    finally:
        nexon.forget(ocid)  # 응답이 한 명에 약 0.7MB
    return {
        slot: parse_item(raw, slot)
        for slot in SLOT_CHOICES
        if (raw := find_slot_item(equipment, slot)) is not None
    }


_FETCH = {"power": _power, "level": _level, "item": _worn}
