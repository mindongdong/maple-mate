"""공유 링크의 저장과 지우기 (#367, ADR-0038). 디스코드를 모른다.

링크가 살아 있는지는 DB 가 정하고, 페이지는 저장소의 `info.json` 이 있어야 열린다. 닫는 쪽은 자기 트랜잭션에서
`close` 를 부르고, 닫은 것이 있으면 커밋한 뒤 `clear_soon` 을 부른다. 참여와 스위치를 먼저 바꾸고 그다음에 `close` 를 부른다 —
거꾸로면 그 사이에 만든 링크를 놓친다(`_agreed`). 코드는 로그에 남기지 않는다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Collection
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import (
    ColumnElement,
    delete,
    func,
    insert,
    or_,
    select,
    tuple_,
    update,
)
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..config import SHARE_CLOSE, SHARE_ON
from ..dependencies import Deps
from ..news.models import NewsMember
from ..nexon.client import KST
from ..registration.models import UserCharacter
from ..registration.realm import Realm
from .models import ShareLink
from .storage import NoAnswer, Storage, StorageError

if TYPE_CHECKING:  # 그림은 비교를 거쳐 이 파일을 부르는 `news.service` 를 부른다
    from .picture import Share

log = logging.getLogger(__name__)

SessionFactory = async_sessionmaker[AsyncSession]

KEEP = timedelta(
    days=30
)  # 링크가 열려 있는 기간. 넥슨은 받은 값을 30일 안에 갱신하라고 한다
UPLOAD_WAIT = 60.0  # 올리기를 그만두는 시간(초)
# 이만큼 지나면 그 링크의 파일을 올리고 있는 곳이 없다. 만들다 멈춘 링크를 닫고, 닫은 행을 지운다.
SETTLED = timedelta(minutes=10)
EVERY = timedelta(minutes=10)
FIRST = timedelta(minutes=1)  # 봇이 뜨고 첫 확인까지
BATCH = 200  # 한 번에 지우는 링크. 나머지는 다음 차례에 이어서 지운다
GIVE_UP = 3  # 이만큼 이어서 답이 없으면 저장소가 멈춘 것으로 보고 다음에 한다

INFO, CARD, PREVIEW = "info.json", "card.png", "preview.png"
INFO_VERSION = 1  # `info.json` 의 모양. 사이트가 보고 읽는다

LUCK = "luck"  # `compare.fields.luck.KEY`. 부르면 순환 import 다
BRAG = "brag"  # 아이템 자랑

# 아직 끝나지 않은 링크. 만드는 중인 것도 든다
_OPEN = (ShareLink.closed_at.is_(None), ShareLink.expires_at > func.now())

# 닫은 링크가 생겼을 때 할 일. 봇이 켜질 때 `clear` 를 넣는다
on_closed: Callable[[], Awaitable[None]] | None = None
_clearing: set[asyncio.Task[None]] = set()
# `BATCH` 를 채웠을 때 마지막으로 본 (닫은 시각, 코드). 다음에는 그 뒤부터 본다. 처음부터면 None
_after: tuple[datetime, str] | None = None


def is_on(deps: Deps) -> bool:
    """새 링크를 만들 수 있는지. 아니면 버튼도, 동의 화면과 내 설정의 칸도 없다."""
    return deps.config.share_links == SHARE_ON


async def shown_in(session_factory: SessionFactory, guild_id: int) -> set[int]:
    """이 서버에서 친구의 링크에 이름이 나오는 참여자. 안내 전인 사람과 끈 사람은 없다."""
    async with session_factory() as session:
        return set(
            await session.scalars(
                select(NewsMember.discord_user_id).where(
                    NewsMember.guild_id == guild_id, NewsMember.share_shown.is_(True)
                )
            )
        )


# ── 닫기 ────────────────────────────────────────────────────────────────────


def made_by(user_id: int) -> ColumnElement[bool]:
    return ShareLink.discord_user_id == user_id


def showing(user_id: int) -> ColumnElement[bool]:
    """남이 만들었고 이 사람의 이름이 보이는 링크."""
    return ShareLink.friend_ids.contains([user_id])


def involving(user_id: int) -> ColumnElement[bool]:
    return or_(made_by(user_id), showing(user_id))


async def close(session: AsyncSession, *which: ColumnElement[bool]) -> int:
    """조건에 모두 맞는 열린 링크를 닫고 그 수를 준다. 커밋은 부른 쪽이 한다."""
    result = await session.execute(
        update(ShareLink)
        .where(ShareLink.closed_at.is_(None), *which)
        .values(
            guild_id=None,
            discord_user_id=None,
            field=None,
            realm=None,
            slot=None,
            friend_ids=None,
            closed_at=func.now(),
        )
    )
    return result.rowcount or 0


async def remove(
    session_factory: SessionFactory,
    user_id: int,
    codes: Collection[str] | None = None,
) -> int:
    """만든 사람이 지운다. 지운 수. 남의 코드와 이미 닫힌 코드는 지나친다. codes 가 없으면 내 것을 모두 지운다."""
    which = [made_by(user_id)]
    if codes is not None:
        which.append(ShareLink.code.in_(codes))
    async with session_factory() as session:
        closed = await close(session, *which)
        await session.commit()
    if closed:
        clear_soon()
    return closed


async def opened(session_factory: SessionFactory, user_id: int) -> list[ShareLink]:
    """이 사람이 만든 열린 링크. 어느 서버에서 만들었든 새것부터. 아직 만드는 중인 것은 뺀다."""
    async with session_factory() as session:
        return list(
            await session.scalars(
                select(ShareLink)
                .where(
                    made_by(user_id),
                    *_OPEN,
                    ShareLink.expires_at > ShareLink.created_at + SETTLED,
                )
                .order_by(ShareLink.created_at.desc(), ShareLink.code)
            )
        )


async def count_open(session_factory: SessionFactory, user_id: int) -> int:
    """이 사람이 열어 둔 링크 수. 만드는 중인 것도 센다."""
    async with session_factory() as session:
        return await session.scalar(
            select(func.count()).select_from(ShareLink).where(made_by(user_id), *_OPEN)
        )


async def is_open(session_factory: SessionFactory, code: str) -> bool:
    async with session_factory() as session:
        found = await session.scalar(
            select(ShareLink.code).where(ShareLink.code == code, *_OPEN)
        )
    return found is not None


# ── 만들기 ──────────────────────────────────────────────────────────────────


async def create(
    deps: Deps,
    share: Share,
    *,
    guild_id: int,
    user_id: int,
    field: str,
    realm: Realm,
    slot: str | None = None,
    as_of: datetime,
) -> str | None:
    """링크를 만들고 코드를 준다. 만들 수 없으면 None 이고 그 링크는 열리지 않는다. as_of 는 값의 시각.

    이름이 나오는 사람마다 그림의 캐릭터가 적혀 있어야 한다. 없으면 뺀 캐릭터인지 확인할 수 없어 만들지 않는다.

    올리는 사이에 그만둔 사람을 놓치지 않게 행부터 넣는다. 그 뒤에 그만두면 `close` 가 이 행을 닫고, 그 전에
    그만뒀으면 `_agreed` 에서 드러난다. 끝으로 행이 아직 열려 있을 때만 기간을 30일로 늘린다.
    """
    storage = deps.share_storage
    if not is_on(deps) or storage is None:
        return None
    if not {user_id, *share.friends} <= {user for user, _ in share.characters}:
        return None
    sf, code = deps.session_factory, secrets.token_urlsafe(16)
    row = insert(ShareLink).values(
        code=code,
        guild_id=guild_id,
        discord_user_id=user_id,
        field=field,
        realm=realm.value,
        slot=slot,
        friend_ids=list(share.friends),
        expires_at=func.now() + SETTLED,
    )
    async with sf() as session:
        created_at = await session.scalar(row.returning(ShareLink.created_at))
        await session.commit()
    expires_at = created_at + KEEP
    made = False
    try:
        async with asyncio.timeout(UPLOAD_WAIT):
            await storage.put(_path(code, CARD), share.card, "image/png")
            await storage.put(_path(code, PREVIEW), share.preview, "image/png")
            if await _agreed(sf, share, guild_id, user_id, field):
                info = _info(share, as_of, expires_at)
                await storage.put(_path(code, INFO), info, "application/json")
                made = await _finish(sf, code, expires_at)
    except (StorageError, TimeoutError) as exc:
        log.warning("공유 링크를 만들지 못함: %s", str(exc) or type(exc).__name__)
    finally:
        if not made:
            async with sf() as session:
                await close(session, ShareLink.code == code)
                await session.commit()
            # 이미 닫혀 있었어도 부른다. 닫은 쪽이 파일을 지운 뒤에 `info.json` 이 올라갔을 수 있다
            clear_soon()
    return code if made else None


def _path(code: str, file: str) -> str:
    return f"s/{code}/{file}"


def _info(share: Share, as_of: datetime, expires_at: datetime) -> bytes:
    """페이지의 글. 링크를 아는 누구나 읽는다. 유저와 캐릭터의 ID 는 넣지 않는다."""
    info = {
        "version": INFO_VERSION,
        "title": share.title,
        "description": share.description,
        "alt": share.alt,
        "hidden": share.hidden,
        "as_of": as_of.astimezone(KST).isoformat(timespec="seconds"),
        "expires_at": expires_at.astimezone(KST).isoformat(timespec="seconds"),
    }
    return json.dumps(info, ensure_ascii=False).encode()


async def _agreed(
    session_factory: SessionFactory,
    share: Share,
    guild_id: int,
    user_id: int,
    field: str,
) -> bool:
    """만든 사람과 이름이 보이는 친구가 모두 아직 참여 중이고, 그림의 캐릭터를 빼지 않았고, 친구는 이름을,
    강화 운이면 강화 운도 켜 두었는지.

    지금 바꾸는 중인 참여(잠긴 행)는 그만두는 것으로 본다. 캐릭터의 행은 매일 갱신도 잠그므로 끝나기를 기다렸다가
    본다. 캐릭터부터 잠가야 키 삭제와 서로 막히지 않는다(참여를 쥔 채로는 아무것도 기다리지 않는다).
    """
    drawn, people = {*share.characters}, {user_id, *share.friends}
    character = (UserCharacter.discord_user_id, UserCharacter.ocid)
    asked = [
        NewsMember.guild_id == guild_id,
        NewsMember.discord_user_id.in_(people),
        or_(NewsMember.discord_user_id == user_id, NewsMember.share_shown.is_(True)),
    ]
    if field == LUCK:
        asked.append(NewsMember.luck_shown)
    async with session_factory() as session:
        kept = await session.execute(
            select(*character)
            .where(tuple_(*character).in_(drawn), UserCharacter.excluded.is_(False))
            .with_for_update(read=True)
        )
        if {tuple(row) for row in kept} != drawn:
            return False
        found = await session.scalars(
            select(NewsMember.discord_user_id)
            .where(*asked)
            .with_for_update(read=True, skip_locked=True)
        )
        return set(found) == people


async def _finish(
    session_factory: SessionFactory, code: str, expires_at: datetime
) -> bool:
    """그사이 닫히지 않았으면 기간을 늘린다. 닫는 중이면 끝나기를 기다렸다가 본다."""
    async with session_factory() as session:
        result = await session.execute(
            update(ShareLink)
            .where(ShareLink.code == code, ShareLink.closed_at.is_(None))
            .values(expires_at=expires_at)
        )
        await session.commit()
    return result.rowcount == 1


# ── 지우기 ──────────────────────────────────────────────────────────────────


def clear_soon() -> None:
    """닫은 링크의 파일을 뒤에서 지운다. 기다리지 않는다. 지우지 못한 것은 `sweep` 이 다시 지운다."""
    if on_closed is not None:
        task = asyncio.create_task(_clear_quietly(on_closed))
        _clearing.add(task)
        task.add_done_callback(_clearing.discard)


async def _clear_quietly(work: Callable[[], Awaitable[None]]) -> None:
    try:
        await work()
    except StorageError as exc:
        log.warning("%s", exc)
    except Exception as exc:  # 오류의 원문에는 DB 의 주소가 있어 이름만 남긴다
        log.warning("공유 링크 정리를 미룸: %s", type(exc).__name__)


async def sweep(deps: Deps) -> None:
    """기간이 지난 링크를 닫고, 닫힌 링크를 모두 지운다. `SHARE_LINKS=close` 면 열린 링크를 모두 닫는다."""
    which = [ShareLink.expires_at <= func.now()]
    if deps.config.share_links == SHARE_CLOSE:
        which = []
    async with deps.session_factory() as session:
        await close(session, *which)
        await session.commit()
    await clear(deps)


async def clear(deps: Deps) -> None:
    """닫힌 링크의 파일을 지운다. 지우지 못한 것이 있으면 나머지를 마친 뒤 `StorageError` 를 낸다.

    한 번에 `BATCH` 개까지 먼저 닫은 것부터 보고, 더 있으면 다음 번에 그 뒤부터 잇는다. 그래서 지워지지 않는 것이
    앞에 있어도 뒤의 것까지 차례가 온다. 저장소를 부르는 동안에는 DB 의 연결을 쥐지 않는다.

    행은 닫은 지 `SETTLED` 가 지난 뒤에만 지운다. 그 전에는 만들던 곳이 파일을 더 올릴 수 있다.
    """
    global _after
    at = (ShareLink.closed_at, ShareLink.code)
    closed = (
        select(*at, (ShareLink.closed_at <= func.now() - SETTLED).label("settled"))
        .where(ShareLink.closed_at.is_not(None))
        .order_by(*at)
        .limit(BATCH)
    )
    async with deps.session_factory() as session:
        links = []
        if _after is not None:
            later = closed.where(tuple_(*at) > tuple_(*_after))
            links = (await session.execute(later)).all()
        links = links or (await session.execute(closed)).all()
    _after = (links[-1].closed_at, links[-1].code) if len(links) == BATCH else None
    if not links:
        return
    if deps.share_storage is None:
        raise StorageError(
            f"저장소의 변수가 없어 공유 링크 {len(links)}개를 지우지 못함"
        )
    cleared, why = await _delete_files(deps.share_storage, [row.code for row in links])
    gone = [row.code for row in links if row.settled and row.code in cleared]
    if gone:
        async with deps.session_factory() as session:
            await session.execute(delete(ShareLink).where(ShareLink.code.in_(gone)))
            await session.commit()
    if why:
        raise StorageError(
            f"공유 링크 {len(links) - len(cleared)}개의 파일을 지우지 못해 다음에 다시 지움: "
            + ", ".join(sorted(why))
        )


async def _delete_files(
    storage: Storage, codes: Collection[str]
) -> tuple[Collection[str], set[str]]:
    """(파일을 모두 지운 코드, 지우지 못한 까닭). 없으면 열리지 않는 `info.json` 을 모든 링크에서 먼저 지운다.

    하나가 안 되면 그 링크만 그만두고 나머지는 계속한다. 답이 `GIVE_UP` 번 이어서 없으면 모두 다음으로 미룬다.
    """
    why: set[str] = set()
    silent = 0
    for file in (INFO, CARD, PREVIEW):
        left = []
        for code in codes:
            try:
                await storage.delete(_path(code, file))
            except StorageError as exc:
                why.add(str(exc))
                silent = silent + 1 if isinstance(exc, NoAnswer) else 0
                if silent == GIVE_UP:
                    return (), why
            else:
                silent = 0
                left.append(code)
        codes = left
    return codes, why
