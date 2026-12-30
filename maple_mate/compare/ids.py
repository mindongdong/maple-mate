"""버튼의 custom_id 를 만들고 읽는다 (ADR-0034).

누른 사람과 서버는 담지 않는다. 클릭에서 읽는다. 읽을 때 모르는 값은 None 이다 — 없어진 버튼으로 본다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from ..registration.realm import Realm

_FIELDS = ("power", "level", "luck")
_SCREENS = ("compare", "rank", "pair", "item", "info")
_RETRY = "retry"
_WORLDS = {"main": Realm.MAIN, "chal": Realm.CHALLENGERS, "-": None}
_WORLD_CODES = {world: code for code, world in _WORLDS.items()}

_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"
_PAGE = re.compile(r"[0-9]{1,3}")
_USERS = re.compile(r"[0-9a-z]{1,13}(\.[0-9a-z]{1,13}){0,3}")


def compare_id(field: str, world: Realm | None) -> str:
    """world 가 None 이면 월드를 나누지 않는 분야거나, 누른 사람의 월드로 연다."""
    return f"mm:compare:{field}:{_WORLD_CODES[world]}"


def pair_id(field: str, world: Realm | None, user_ids: Iterable[int]) -> str:
    """`나와 비교` 카드. 두 사람을 담아 누가 눌러도 같은 두 사람이 나온다."""
    return f"mm:pair:{field}:{_WORLD_CODES[world]}:{pack_users(user_ids)}"


def rank_id(field: str, world: Realm | None, page: int) -> str:
    """page 0 은 누른 사람이 있는 쪽."""
    return f"mm:rank:{field}:{_WORLD_CODES[world]}:{page}"


def item_id(
    screen: str, field: str, world: Realm | None, user_ids: Iterable[int], slot: str
) -> str:
    """screen 은 돌아갈 화면(`compare`, `pair`), slot 은 `item.SLOTS` 의 키나 `pick`.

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
