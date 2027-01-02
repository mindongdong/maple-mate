"""버튼의 custom_id 를 만들고 읽는다 (ADR-0034).

누른 사람과 서버는 담지 않는다. 클릭에서 읽는다. 읽을 때 모르는 값은 None 이다 — 없어진 버튼으로 본다.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from datetime import UTC, datetime
from math import ceil

from ..registration.realm import Realm

_FIELDS = ("power", "level", "luck")
_SCREENS = (
    *("compare", "rank", "graph", "pair", "item", "info", "gear", "brag", "share"),
)
GRAPH_DAYS = (7, 30)  # 경험치 그래프의 기간
_RETRY = "retry"
_NEWS = "news"  # 그래프를 소식에서 열었다
_WORLDS = {"main": Realm.MAIN, "chal": Realm.CHALLENGERS, "-": None}
_WORLD_CODES = {world: code for code, world in _WORLDS.items()}

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_PAGE = re.compile(r"[0-9]{1,3}")
_USERS = re.compile(r"[0-9a-z]{1,13}(\.[0-9a-z]{1,13}){0,3}")
_FEAT, _KEY = re.compile(r"s[0-9]{2}|p|a|b"), re.compile(r"[0-9a-f]{6}")
_SECOND = re.compile(r"[0-9a-z]{1,7}")


def compare_id(field: str, world: Realm | None) -> str:
    """world 가 None 이면 월드를 나누지 않는 분야거나, 누른 사람의 월드로 연다."""
    return f"mm:compare:{field}:{_WORLD_CODES[world]}"


def pair_id(field: str, world: Realm | None, user_ids: Iterable[int]) -> str:
    """`나와 비교` 카드. 두 사람을 담아 누가 눌러도 같은 두 사람이 나온다."""
    return f"mm:pair:{field}:{_WORLD_CODES[world]}:{pack_users(user_ids)}"


def rank_id(field: str, world: Realm | None, page: int) -> str:
    """page 0 은 누른 사람이 있는 쪽."""
    return f"mm:rank:{field}:{_WORLD_CODES[world]}:{page}"


def graph_id(world: Realm | None, days: int, page: int, *, news: bool = False) -> str:
    """경험치 그래프. page 0 은 누른 사람이 있는 쪽. news = 소식에서 열어 돌아갈 카드가 없다."""
    made = f"mm:graph:{_WORLD_CODES[world]}:{days}:{page}"
    return f"{made}:{_NEWS}" if news else made


def item_id(
    screen: str, field: str, world: Realm | None, user_ids: Iterable[int], slot: str
) -> str:
    """screen 은 들어온 화면(`item.SCREENS`), slot 은 `item.SLOTS` 의 키나 `pick`.

    네 명이면 slot 은 11자까지 든다(`retry_id`). 다섯 명은 들지 않아 누른 사람은 담지 않는다.
    """
    users = pack_users(user_ids)
    return f"mm:item:{screen}:{field}:{_WORLD_CODES[world]}:{users}:{slot}"


def info_id(
    screen: str,
    field: str,
    world: Realm | None,
    user_ids: Iterable[int],
    slot: str,
    turn: int | None = None,
) -> str:
    """`자세히`. turn 은 누른 사람을 뺀 유저들에서 몇 번째 친구인지(0부터). 없으면 처음 친구다."""
    users = pack_users(user_ids)
    made = f"mm:info:{screen}:{field}:{_WORLD_CODES[world]}:{users}:{slot}"
    return made if turn is None else f"{made}:{turn}"


def gear_id(world: Realm, user_id: int, feat: str, ocid: str, name: str) -> str:
    """소식과 자랑 카드의 `내 것과 비교`.

    feat 는 한 일: `s22`(22성 성공), `p`(잠재 레전드리), `a`(에디셔널 레전드리), `b`(자랑).
    """
    owner, key = pack_users([user_id]), gear_key(ocid, name)
    return f"mm:gear:{_WORLD_CODES[world]}:{owner}:{feat}:{key}"


def gear_key(ocid: str, name: str) -> str:
    """그 캐릭터의 장비를 이름으로 다시 찾는 여섯 글자. `hash()` 와 달리 재시작해도 같다."""
    return hashlib.blake2b(f"{ocid}{name}".encode(), digest_size=3).hexdigest()


def brag_id(world: Realm, slot: str) -> str:
    """`자랑하기`. 누구의 것인지 담지 않는다 — 언제나 누른 사람의 것이라 남의 장비를 올릴 길이 없다."""
    return f"mm:brag:{_WORLD_CODES[world]}:{slot}"


def share_id(field: str, world: Realm | None) -> str:
    """비교 카드의 `링크로 공유하기`. 자랑처럼 누구의 것인지 담지 않는다."""
    return f"mm:share:c:{field}:{_WORLD_CODES[world]}"


def share_brag_id(world: Realm, slot: str) -> str:
    """아이템 `자세히` 와 자랑한 뒤의 `링크로 공유하기`."""
    return f"mm:share:b:{_WORLD_CODES[world]}:{slot}"


def retry_id(custom_id: str) -> str:
    """`다시 시도`. 여는 화면은 같고 id 만 달라, 같은 화면의 버튼과 한 메시지에 함께 놓인다."""
    screen, values = split(custom_id) or ("", [])
    if screen not in _SCREENS:
        return custom_id
    if screen == "info":
        values = values[:5]  # 처음 친구부터 다시 연다. 차례까지 담으면 100자가 빠듯하다
    return ":".join(["mm", _RETRY, screen, *values])


def is_retry(custom_id: str) -> bool:
    return custom_id.split(":")[:2] == ["mm", _RETRY]


def split(custom_id: str) -> tuple[str, list[str]] | None:
    """`mm:<화면>:<값>…` 이나 `mm:retry:<화면>:<값>…` → (화면, 값들)."""
    prefix, *rest = custom_id.split(":")
    if rest[:1] == [_RETRY]:
        rest = rest[1:]
    return (rest[0], rest[1:]) if prefix == "mm" and rest else None


def read_spot(values: list[str]) -> tuple[str, Realm | None] | None:
    """[분야, 월드] → 값. 개수가 다르거나 표에 없으면 None."""
    match values:
        case [field, world] if field in _FIELDS and world in _WORLDS:
            return field, _WORLDS[world]
    return None


def read_rank(values: list[str]) -> tuple[str, Realm | None, int] | None:
    """[분야, 월드, 쪽] → 값."""
    spot = read_spot(values[:2])
    if spot is None or len(values) != 3 or not _PAGE.fullmatch(values[2]):
        return None
    return *spot, int(values[2])


def read_graph(values: list[str]) -> tuple[Realm | None, int, int, bool] | None:
    """[월드, 기간, 쪽] 이나 [월드, 기간, 쪽, news] → 값. 마지막은 소식에서 열었는지."""
    news = values[3:] == [_NEWS]
    match values[:3] if news else values:
        case [world, days, page] if (
            world in _WORLDS and days in map(str, GRAPH_DAYS) and _PAGE.fullmatch(page)
        ):
            return _WORLDS[world], int(days), int(page), news
    return None


def stamp(values: list[str], at: datetime) -> list[str]:
    """`gear` 의 값 뒤에 소식이 올라온 시각(초)을 붙인다. 이미 있으면 그대로다. at = 누른 메시지가 올라온 시각.

    `다시 시도` 는 소식이 아니라 본인만 보는 답에 달려, 담지 않으면 며칠 지난 소식이 방금 것이 된다.
    소식은 누른 메시지보다 뒤일 수 없다. 적힌 시각이 더 뒤면 메시지의 시각으로 고친다.
    """
    second = ceil(at.timestamp())
    match values:
        case [_, _, _, _]:
            return [*values, _base36(second)]
        case [*rest, late] if (
            len(rest) == 4 and _SECOND.fullmatch(late) and int(late, 36) > second
        ):
            return [*rest, _base36(second)]
    return values


def read_gear(values: list[str]) -> tuple[Realm, int, str, str, datetime] | None:
    """[월드, 유저 ID, 한 일, 해시, 소식의 시각] → 값."""
    if len(values) != 5:
        return None
    code, packed, feat, key, second = values
    world, users = _WORLDS.get(code), unpack_users(packed)
    if (
        world is None
        or users is None
        or len(users) != 1
        or not _FEAT.fullmatch(feat)
        or not _KEY.fullmatch(key)
        or not _SECOND.fullmatch(second)
    ):
        return None
    return world, users[0], feat, key, datetime.fromtimestamp(int(second, 36), UTC)


def read_brag(values: list[str]) -> tuple[Realm, str] | None:
    """[월드, 부위] → 값. 부위가 있는 것인지는 `item.SLOTS` 를 아는 쪽이 본다."""
    if len(values) != 2 or (world := _WORLDS.get(values[0])) is None:
        return None
    return world, values[1]


def pack_users(user_ids: Iterable[int]) -> str:
    """유저 ID 들을 36진수로 줄여 `.` 으로 잇는다 — 네 명이 custom_id 상한 100자에 든다."""
    return ".".join(map(_base36, user_ids))


def unpack_users(text: str) -> list[int] | None:
    if not _USERS.fullmatch(text):
        return None
    return [int(part, 36) for part in text.split(".")]


def _base36(number: int) -> str:
    digits = ""
    while number:
        number, rest = divmod(number, 36)
        digits = _DIGITS[rest] + digits
    return digits
