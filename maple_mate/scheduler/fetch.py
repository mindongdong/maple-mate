"""스케줄러 화면에 쓸 값을 넥슨에서 받는다 (ADR-0036).

캐릭터 수만큼 부르므로 한꺼번에 걸어 개인 키의 호출 간격만 기다린다. 방금 받은 값은 메모리에 두고, 화면을
옮길 때는 다시 묻지 않는다.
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

MAX_CHARACTERS = 25  # 디스코드 선택 메뉴의 상한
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


@dataclass(frozen=True)
class Loaded:
    characters: tuple[Fetched, ...]  # 레벨이 높은 순. 조회 대상이 아닌 캐릭터는 없다
    failed: tuple[str, ...]  # 못 받은 캐릭터의 이름
    at: datetime
    source: tuple = field(repr=False)  # 부를 때의 (키 암호문, 캐릭터들)
    # (ocid, 표정) → 얼굴 그림. 받지 못했으면 None
    pictures: dict[tuple[str, str], bytes | None] = field(default_factory=dict)


_loaded: dict[int, Loaded] = {}  # 유저마다 마지막으로 받은 것
_locks: WeakValueDictionary[int, asyncio.Lock] = WeakValueDictionary()


async def load(deps: Deps, user_id: int, *, fresh: bool = False) -> Loaded:
    """뺀 것을 제외하고 레벨이 높은 25개의 값. fresh = 방금 받은 값이 있어도 다시 받는다."""
    key, characters, _ = await service.resolve_self_characters(
        deps.session_factory, user_id
    )
    source = key, characters[:MAX_CHARACTERS]
    lock = _locks.setdefault(user_id, asyncio.Lock())
    async with lock:  # 연달아 눌러도 한 번만 부른다
        now = datetime.now(KST)
        for user in [u for u, got in _loaded.items() if now - got.at >= FRESH]:
            del _loaded[user]
        known = _loaded.get(user_id)
        if known is None or known.source != source or fresh:
            known = _loaded[user_id] = await _fetch(deps, user_id, source)
        return known


async def faces(
    deps: Deps, got: Loaded, emotions: Mapping[str, str]
) -> dict[str, bytes | None]:
    """ocid 마다 서 있는 그림. emotions = ocid → 표정."""

    async def face(character: Fetched) -> None:
        key = character.ocid, emotions[character.ocid]
        if key not in got.pictures:
            got.pictures[key] = await pose_image(
                deps.nexon, character.image_url, "A00", key[1]
            )

    await asyncio.gather(*(face(c) for c in got.characters if c.ocid in emotions))
    return {ocid: got.pictures[ocid, emotion] for ocid, emotion in emotions.items()}


async def _fetch(deps: Deps, user_id: int, source: tuple) -> Loaded:
    key, wanted = source
    homeworks, urls = await asyncio.gather(
        _homeworks(deps, user_id, key, wanted),
        asyncio.gather(*(_image_url(deps.nexon, ocid) for ocid, _ in wanted)),
    )
    characters, failed = [], []
    for (ocid, name), homework, url in zip(wanted, homeworks, urls, strict=True):
        if isinstance(homework, Homework):
            characters.append(Fetched(ocid, homework, url))
        elif homework is not None:
            failed.append(name)
            # 넥슨이 준 글은 남기지 않는다
            reason = getattr(homework, "code", None) or type(homework).__name__
            log.warning("스케줄러 조회 실패 (ocid=%s): %s", ocid, reason)
    return Loaded(tuple(characters), tuple(failed), datetime.now(KST), source)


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
