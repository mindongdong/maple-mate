"""일일 소식 판정 (순수 — discord·DB·넥슨 비의존, #126).

캐릭터마다 지금까지의 최고값과 비교한다. 직전 값이 아니라서, 하루를 거르거나 값이 내려갔다 다시 올라도
같은 소식이 또 나오거나 빠지지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime

from ..registration.realm import Realm
from .achievements import RULES, level_reached, reached
from .enhance import FeatKind
from .rules import Kind

HOUR = 10
KINDS = ("level", "power", "union")  # 싣는 순서
# 즉시 소식을 싣는 순서. 맨 앞이 카드가 된다 — 축하할 일이 먼저, 파괴는 끝.
# 하루 상한을 넘치면(#128) 일일 소식에서 KINDS 뒤에 이 순서로 잇는다.
INSTANT = (
    Kind.OVERTAKE,
    Kind.RECLAIM,
    FeatKind.STAR,
    FeatKind.LEGEND,
    Kind.APPROACH,
    Kind.WIDEN,
    FeatKind.DESTROY,
)


@dataclass(frozen=True)
class Feat:
    """한 캐릭터의 일 하나. value 는 레벨, 넘은 기준값, 강화의 성 수다."""

    realm: Realm
    ocid: str
    kind: str
    value: int = 0
    others: tuple[str, ...] = ()  # 넘친 순위 소식의 상대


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
    """(ocid, 한 일)의 목록. 한 사람은 한 자리이고, 사람의 순서는 각자의 첫 번째 일로 정한다.

    여러 번 넘친 같은 종류의 순위 소식은 상대를 모아 하나로 잇는다.
    """

    def order(feat: Feat) -> tuple[int, int, str]:
        return (KINDS + INSTANT).index(feat.kind), -feat.value, feat.ocid

    people: dict[str, list[Feat]] = {}
    for feat in sorted(feats, key=order):
        done = people.setdefault(feat.ocid, [])
        if feat.others and done and done[-1].kind == feat.kind:
            others = dict.fromkeys(done.pop().others + feat.others)
            feat = replace(feat, others=tuple(others))
        done.append(feat)
    return list(people.items())


def place(
    bests: Mapping[str, Mapping[str, int]], ocids: Iterable[str], feat: Feat
) -> int:
    """ocids 중 이 값에 도달한 사람 수 = 방금 해낸 사람이 몇 번째인지."""
    return sum(bests.get(o, {}).get(feat.kind, 0) >= feat.value for o in ocids)
