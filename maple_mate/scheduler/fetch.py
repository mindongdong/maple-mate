"""스케줄러 화면에 쓸 값을 넥슨에서 받는다 (ADR-0036).

캐릭터 수만큼 부르므로 한꺼번에 걸어 개인 키의 호출 간격만 기다린다. 방금 받은 값은 메모리에 두고, 화면을
옮길 때는 다시 묻지 않는다. 캐릭터마다 오늘 마지막으로 받은 값도 메모리에 두었다가 넥슨 장애 때 쓴다(#186).
키나 캐릭터를 바꾸는 곳은 `forget` 을 부른다.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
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


_loaded: dict[int, Loaded] = {}  # 유저마다 마지막으로 받은 것
_today: dict[int, dict[str, Fetched]] = {}  # 유저 → ocid → 마지막으로 받은 값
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


def forget(user_id: int) -> None:
    """키를 지우거나 바꿨을 때, 캐릭터를 빼거나 넣었을 때. 지금 받고 있는 값도 남지 않는다."""
    for kept in (_loaded, _today, _locks):
        kept.pop(user_id, None)


def forget_old() -> None:
    """자정이 지난 값을 지운다. 일일 항목이 초기화돼 맞지 않는다."""
    today = datetime.now(KST).date()
    for user_id, values in list(_today.items()):
        kept = {ocid: c for ocid, c in values.items() if c.at.date() == today}
        if kept:
            _today[user_id] = kept
        else:
            del _today[user_id]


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
        _homeworks(deps, user_id, key, wanted),
        asyncio.gather(*(_image_url(deps.nexon, ocid) for ocid, _ in wanted)),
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
    deps: Deps, user_id: int, key: str | None, wanted: Sequence[tuple[str, str]]
) -> list[Homework | Exception | None]:
    """캐릭터마다 받은 값이나 오류. 넥슨이 조회 대상이 아니라고 답한 캐릭터는 None.

    죽은 키라는 답이 오면 아직 부르지 않은 캐릭터는 부르지 않고, 모두 그 오류로 본다.
    """
    if not wanted:
        return []
    api_key = deps.cipher.decrypt(key)

    async def ask(ocid: str, name: str) -> Homework | Exception | None:
        try:
            async with (
                watch(deps.session_factory, user_id, key),
                asyncio.timeout(CHARACTER_LIMIT),
            ):
                data = await deps.nexon.scheduler_character_state(api_key, ocid)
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
            asked = [group.create_task(ask(*character)) for character in wanted]
    except ExceptionGroup as dead:
        return [dead.exceptions[0]] * len(wanted)
    return [task.result() for task in asked]


async def _image_url(nexon: NexonClient, ocid: str) -> str | None:
    try:
        async with asyncio.timeout(PICTURE_LIMIT):
            return (await nexon.character_basic(ocid)).get("character_image")
    except Exception as exc:  # 그림이 없어도 화면은 나온다
        log.debug("스케줄러 얼굴 생략 (ocid=%s): %s", ocid, type(exc).__name__)
        return None
