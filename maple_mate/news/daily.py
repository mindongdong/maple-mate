"""일일 소식 판정 (순수 — discord·DB·넥슨 비의존, #126).

캐릭터마다 지금까지의 최고값과 비교한다. 직전 값이 아니라서, 하루를 거르거나 값이 내려갔다 다시 올라도
같은 소식이 또 나오거나 빠지지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime

from ..registration.realm import Realm
from .achievements import RULES, level_reached, reached

HOUR = 10
KINDS = ("level", "power", "union")  # 싣는 순서


@dataclass(frozen=True)
class Feat:
    """한 캐릭터가 새로 이룬 일 하나. value 는 레벨이거나 넘은 기준값이다."""

    realm: Realm
    ocid: str
    kind: str
    value: int


def due(now: datetime, last: date | None) -> bool:
    """오늘 판정할 차례인지. 10시에 꺼져 있었으면 그날 켜진 뒤에 하고, 자정을 넘기면 다음 10시에 합친다."""
    return now.hour >= HOUR and last != now.date()


def judge(
    best: Mapping[str, int], now: Mapping[str, int], level_from: int
) -> dict[str, int]:
    """종류 → 새로 이룬 값. 최고값이 없는 종류는 첫 확인이라 만들지 않고, 이번에 못 받은 종류는 건너뛴다."""
    found = {}
    for kind, value in now.items():
        old = best.get(kind)
        if kind != "level":
            feat = reached(RULES[kind], old, value)
        elif old is not None and value > old and value >= level_from:
            feat = value  # 레벨업
        else:
            feat = level_reached(old, value, level_from)
        if feat is not None:
            found[kind] = feat
    return found


def arrange(feats: Iterable[Feat]) -> list[tuple[str, list[Feat]]]:
    """(ocid, 한 일)의 목록. 한 사람은 한 자리이고, 사람의 순서는 각자의 첫 번째 일로 정한다."""

    def order(feat: Feat) -> tuple[int, int, str]:
        return KINDS.index(feat.kind), -feat.value, feat.ocid

    people: dict[str, list[Feat]] = {}
    for feat in sorted(feats, key=order):
        people.setdefault(feat.ocid, []).append(feat)
    return list(people.items())


def place(
    bests: Mapping[str, Mapping[str, int]], ocids: Iterable[str], feat: Feat
) -> int:
    """ocids 중 이 값에 도달한 사람 수 = 방금 해낸 사람이 몇 번째인지."""
    return sum(bests.get(o, {}).get(feat.kind, 0) >= feat.value for o in ocids)
