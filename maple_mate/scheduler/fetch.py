"""스케줄러 화면에 쓸 값을 넥슨에서 받는다 (ADR-0036).

캐릭터 수만큼 부르므로 한꺼번에 걸어 개인 키의 호출 간격만 기다린다. 방금 받은 값은 메모리에 두고, 화면을
옮길 때는 다시 묻지 않는다. 캐릭터마다 오늘 마지막으로 받은 값도 메모리에 두었다가 넥슨 장애 때 쓴다(#186).
지난 날짜의 값(`load_past`, #191)은 DB 에 저장하지 않고 메모리에 자정까지 둔다. 키나 캐릭터를 바꾸는 곳은 `forget` 을 부른다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from weakref import WeakValueDictionary

from ..bot.cooldowns import SPEC_PER
from ..character.motion import pose_image
from ..dependencies import Deps
from ..nexon.client import KST, NexonClient
from ..nexon.errors import ErrorClass, is_dead_key
from ..registration.key_state import watch
from . import service
from .service import Homework

log = logging.getLogger(__name__)

FRESH = timedelta(seconds=SPEC_PER)  # 이 안에 받은 값은 다시 묻지 않는다
CHARACTER_LIMIT = 20.0  # 한 캐릭터의 답을 기다리는 시간(초)
PICTURE_LIMIT = 4.0  # 그림 주소를 기다리는 시간(초). 넘으면 실루엣
# 스케줄러 API 가 열린 뒤 접속한 적이 없거나 다른 넥슨 계정의 캐릭터(OPENAPI00003·00004)
_NOT_COVERED = (ErrorClass.INVALID_ID, ErrorClass.INVALID_PARAM)

# ── 지난 날짜 (#191) ────────────────────────────────────────────────────────
TOO_OLD = timedelta(days=14)  # 넥슨은 이만큼 앞의 날짜를 거부한다. 13일 전까지 준다
CHARACTERS_A_DAY = 10  # 한 사람이 하루에 지난 기록을 받는 캐릭터
# 못 받은 날을 다시 묻는 것까지 센 하루 몫. 하루 1,000번인 개인 키를 소식과 강화 운도 쓴다
CALLS_A_DAY = 150
# 어제의 값이 0시에 바로 확정되는지 모른다. 이 시각(시) 전에 받은 어제의 값은 잠깐만 둔다. 둘 다 임시값이다
SETTLED_HOUR = 6
UNSETTLED_FOR = timedelta(minutes=10)


@dataclass(frozen=True)
class Fetched:
    ocid: str
    homework: Homework
    image_url: str | None
    at: datetime  # 넥슨에 물은 시각


@dataclass(frozen=True)
class Loaded:
    characters: tuple[Fetched, ...]  # 레벨이 높은 순. 조회 대상이 아닌 캐릭터는 없다
    failed: tuple[str, ...]  # 못 받은 캐릭터의 이름, 레벨이 높은 순
    at: datetime  # 받은 시각. 받는 사이에 자정이 지났으면 물은 시각
    source: tuple = field(repr=False)  # 부를 때의 (키 암호문, 캐릭터들)
    # (ocid, 표정) → 서 있는 그림. 받지 못했으면 None
    pictures: dict[tuple[str, str], bytes | None] = field(default_factory=dict)
    last: tuple[Fetched, ...] = ()  # 못 받은 캐릭터 가운데 오늘 받아 둔 값이 있는 것
    hidden: int = 0  # 스케줄러에서만 빼서 묻지 않은 캐릭터의 수


@dataclass(frozen=True)
class Past:
    name: str  # 저장된 닉네임
    values: dict[date, Homework]  # 오래된 날부터. 못 받은 날은 없다


class TooMany(Exception):
    """지난 기록의 하루 몫을 다 썼다. characters = 캐릭터의 몫인지. 아니면 부르는 수의 몫이다."""

    def __init__(self, *, characters: bool) -> None:
        super().__init__()
        self.characters = characters


_loaded: dict[int, Loaded] = {}  # 유저마다 마지막으로 받은 것
_today: dict[int, dict[str, Fetched]] = {}  # 유저 → ocid → 마지막으로 받은 값
# 유저 → (ocid, 지난 날짜) → (값, 물은 시각)
_past: dict[int, dict[tuple[str, date], tuple[Homework, datetime]]] = {}
# 유저 → (센 날, 캐릭터마다 지난 날짜를 부른 수)
_asked: dict[int, tuple[date, Counter[str]]] = {}
_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


async def load(deps: Deps, user_id: int, *, fresh: bool = False) -> Loaded:
    """레벨이 높은 25개에서 스케줄러에서만 뺀 것을 제외한 값. fresh = 방금 받은 값이 있어도 다시 받는다."""
    lock = _locks.setdefault(user_id, asyncio.Lock())
    async with lock:  # 연달아 눌러도 한 번만 부른다
        key, characters, _, hidden = await service.resolve_self_characters(
            deps.session_factory, user_id
        )
        source = key, characters
        now = datetime.now(KST)
        for user, got in list(_loaded.items()):
            if now - got.at >= FRESH or got.at.date() != now.date():
                del _loaded[user]
        known = _loaded.get(user_id)
        if known is None or known.source != source or fresh:
            known = replace(await _fetch(deps, user_id, source), hidden=hidden)
            if _locks.get(user_id) is lock:  # 받는 동안 `forget` 하지 않았다
                _loaded[user_id] = known
                values = _today.setdefault(user_id, {})
                values.update((c.ocid, c) for c in known.characters)
        return known


def kept(user_id: int) -> list[Homework]:
    """오늘 받아 둔 캐릭터마다의 마지막 값. 넥슨을 부르지 않는다. 받은 적이 없으면 비어 있다."""
    today, values = datetime.now(KST).date(), _today.get(user_id, {})
    return [c.homework for c in values.values() if c.at.date() == today]


def latest(user_id: int, ocid: str) -> Fetched | None:
    """오늘 마지막으로 받아 둔 값. 넥슨을 부르지 않는다."""
    kept = _today.get(user_id, {}).get(ocid)
    same_day = kept and kept.at.date() == datetime.now(KST).date()
    return kept if same_day else None


def to_ask(user_id: int, ocid: str, days: Sequence[date]) -> list[date]:
    """days 가운데 받아 둔 값이 없어 넥슨에 물을 날."""
    now, kept = datetime.now(KST), _past.get(user_id, {})

    def usable(day: date) -> bool:
        if (ocid, day) not in kept:
            return False
        _, at = kept[ocid, day]
        fresh = _settled(day, at) or now - at < UNSETTLED_FOR
        return at.date() == now.date() and fresh

    return [day for day in days if not usable(day)]


def _settled(day: date, at: datetime) -> bool:
    """at 에 물은 day 의 값이 더 바뀌지 않는지."""
    return at.hour >= SETTLED_HOUR or day < at.date() - timedelta(days=1)


async def load_past(
    deps: Deps, user_id: int, ocid: str, days: Sequence[date]
) -> Past | None:
    """한 캐릭터의 지난 날짜들. 스케줄러에 나오는 내 캐릭터가 아니면 None. 하루 몫을 다 썼으면 TooMany."""
    lock = _locks.setdefault(user_id, asyncio.Lock())
    async with lock:
        key, characters, _, _ = await service.resolve_self_characters(
            deps.session_factory, user_id
        )
        name = dict(characters).get(ocid)
        if name is None:
            return None
        now, kept = datetime.now(KST), _past.get(user_id, {})
        need = to_ask(user_id, ocid, days)
        got = {day: kept[ocid, day][0] for day in days if day not in need}
        if need:
            _count(user_id, ocid, len(need), now.date())
            wanted = [(ocid, name, day) for day in need]
            answers = await _homeworks(deps, user_id, key, wanted)
            # 조회 대상이 아니라는 날은 기록이 없는 날이다. 어제가 막 끝났으면 값이 아직 없는 것일 수 있다
            fresh = {
                day: answer or service.parse_homework({})
                for day, answer in zip(need, answers, strict=True)
                if not isinstance(answer, Exception) and (answer or _settled(day, now))
            }
            if lost := len(need) - len(fresh):
                log.warning("지난 기록 조회 실패 (ocid=%s): %d일", ocid, lost)
            got |= fresh
            if _locks.get(user_id) is lock:  # 받는 동안 `forget` 하지 않았다
                values = _past.setdefault(user_id, {})
                values.update(((ocid, day), (hw, now)) for day, hw in fresh.items())
        return Past(name, {day: got[day] for day in days if day in got})


def _count(user_id: int, ocid: str, calls: int, today: date) -> None:
    """오늘 부를 수를 더한다. 몫을 넘으면 더하지 않고 TooMany."""
    day, asked = _asked.get(user_id, (today, Counter()))
    if day != today:
        asked = Counter()
    full = ocid not in asked and len(asked) >= CHARACTERS_A_DAY
    if full or asked.total() + calls > CALLS_A_DAY:
        raise TooMany(characters=full)
    asked[ocid] += calls
    _asked[user_id] = today, asked


def forget(user_id: int, *, same_key: bool = False) -> None:
    """키를 지우거나 바꿨을 때, 캐릭터를 빼거나 넣었을 때. 지금 받고 있는 값도 남지 않는다.

    same_key = 캐릭터만 바꿨는지. 같은 키로 계속 부르니 지난 기록의 하루 몫은 그대로 센다.
    """
    for kept in (_loaded, _today, _past, _locks):
        kept.pop(user_id, None)
    if not same_key:
        _asked.pop(user_id, None)


def forget_old() -> None:
    """자정이 지난 값을 지운다. 일일 항목이 초기화돼 맞지 않는다."""
    today = datetime.now(KST).date()
    for user_id, values in list(_today.items()):
        kept = {ocid: c for ocid, c in values.items() if c.at.date() == today}
        if kept:
            _today[user_id] = kept
        else:
            del _today[user_id]
    for user_id, values in list(_past.items()):
        kept = {key: value for key, value in values.items() if value[1].date() == today}
        if kept:
            _past[user_id] = kept
        else:
            del _past[user_id]
    for user_id, (day, _) in list(_asked.items()):
        if day != today:
            del _asked[user_id]


async def faces(
    deps: Deps, got: Loaded, emotions: Mapping[str, str]
) -> dict[str, bytes | None]:
    """ocid 마다 서 있는 그림. 얼굴과 전신을 모두 여기서 잘라 쓴다. emotions = ocid → 표정."""

    async def face(character: Fetched) -> None:
        key = character.ocid, emotions[character.ocid]
        if key not in got.pictures:
            got.pictures[key] = await pose_image(
                deps.nexon, character.image_url, "A00", key[1]
            )

    shown = [c for c in (*got.characters, *got.last) if c.ocid in emotions]
    await asyncio.gather(*map(face, shown))
    return {ocid: got.pictures[ocid, emotion] for ocid, emotion in emotions.items()}


async def _fetch(deps: Deps, user_id: int, source: tuple) -> Loaded:
    key, wanted = source
    asked = datetime.now(KST)
    homeworks, urls = await asyncio.gather(
        _homeworks(deps, user_id, key, [(*who, None) for who in wanted]),
        asyncio.gather(*(image_url(deps.nexon, ocid) for ocid, _ in wanted)),
    )
    now, known = datetime.now(KST), _today.get(user_id, {})
    characters, failed, last = [], [], []
    for (ocid, name), homework, url in zip(wanted, homeworks, urls, strict=True):
        if isinstance(homework, Homework):
            characters.append(Fetched(ocid, homework, url, asked))
        elif homework is not None:
            failed.append(name)
            if ocid in known and known[ocid].at.date() == now.date():
                last.append(known[ocid])
            # 넥슨이 준 글은 남기지 않는다
            reason = getattr(homework, "code", None) or type(homework).__name__
            log.warning("스케줄러 조회 실패 (ocid=%s): %s", ocid, reason)
    # 받는 사이에 자정이 지났으면 물은 날의 값이다. 다음에 열 때 새로 묻는다
    at = now if now.date() == asked.date() else asked
    return Loaded(tuple(characters), tuple(failed), at, source, last=tuple(last))


async def _homeworks(
    deps: Deps,
    user_id: int,
    key: str | None,
    wanted: Sequence[tuple[str, str, date | None]],
) -> list[Homework | Exception | None]:
    """(ocid, 이름, 지난 날짜)마다 받은 값이나 오류. 날짜가 None 이면 오늘이다. 넥슨이 조회 대상이 아니라고 답했으면 None.

    죽은 키라는 답이 오면 아직 부르지 않은 것은 부르지 않고, 모두 그 오류로 본다.
    """
    if not wanted:
        return []
    api_key = deps.cipher.decrypt(key)

    async def ask(
        ocid: str, name: str, day: date | None
    ) -> Homework | Exception | None:
        try:
            async with (
                watch(deps.session_factory, user_id, key),
                asyncio.timeout(_time_left(day)),
            ):
                data = await deps.nexon.scheduler_character_state(
                    api_key, ocid, *([day.isoformat()] if day else [])
                )
            homework = service.parse_homework(data)
        except Exception as exc:
            if is_dead_key(exc):
                raise
            if getattr(exc, "error_class", None) in _NOT_COVERED:
                return None
            return exc
        return replace(homework, character_name=homework.character_name or name)

    try:
        async with asyncio.TaskGroup() as group:
            asked = [group.create_task(ask(*what)) for what in wanted]
    except ExceptionGroup as dead:
        return [dead.exceptions[0]] * len(wanted)
    return [task.result() for task in asked]


def _time_left(day: date | None) -> float:
    """답을 기다릴 시간(초). day 가 14일 전이 되는 자정까지만 기다린다. 이미 지났으면 TimeoutError.

    차례를 기다리거나 다시 묻는 사이에 자정이 지나도 그 날짜를 부르지 않는다.
    """
    if day is None:
        return CHARACTER_LIMIT
    closes = datetime.combine(day + TOO_OLD, time(), KST)
    left = (closes - datetime.now(KST)).total_seconds()
    if left <= 0:
        raise TimeoutError
    return min(CHARACTER_LIMIT, left)


async def image_url(nexon: NexonClient, ocid: str) -> str | None:
    try:
        async with asyncio.timeout(PICTURE_LIMIT):
            return (await nexon.character_basic(ocid)).get("character_image")
    except Exception as exc:  # 그림이 없어도 화면은 나온다
        log.debug("스케줄러 얼굴 생략 (ocid=%s): %s", ocid, type(exc).__name__)
        return None
