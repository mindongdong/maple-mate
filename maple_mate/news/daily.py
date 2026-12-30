"""일일 소식 판정 (순수 — discord·DB·넥슨 비의존, #126).

캐릭터마다 지금까지의 최고값과 비교한다. 직전 값이 아니라서, 하루를 거르거나 값이 내려갔다 다시 올라도
같은 소식이 또 나오거나 빠지지 않는다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import date, datetime

from ..registration.realm import Realm
from .achievements import RULES, reached
from .enhance import FeatKind
from .rules import Kind

HOUR = 10
KINDS = ("level", "power", "union")  # 캐릭터마다 최고값을 저장하는 종류
# 챌린저스 전투력의 최고값을 저장하는 이름. 7일 최고값이라 본서버의 계산값과 섞이면 안 된다 (#285)
WEEKLY_POWER = "weekly_power"
POWER_OVERTAKE = "power_overtake"  # 전투력 역전 (#285)
JUDGED = (POWER_OVERTAKE, *KINDS)  # 10시 판정이 만드는 줄. 싣는 순서
GAME = "game"  # 메이플 업적 (#310). 한 사람에게 여러 줄이 있을 수 있다
# 즉시 소식을 싣는 순서. 맨 앞이 카드가 된다 — 축하할 일이 먼저, 파괴는 끝.
# 하루 상한을 넘치면(#128) 일일 소식에서 새 기록과 업적 뒤에 이 순서로 잇는다.
INSTANT = (
    Kind.OVERTAKE,
    Kind.RECLAIM,
    FeatKind.STAR,
    FeatKind.LEGEND,
    Kind.APPROACH,
    Kind.WIDEN,
    FeatKind.DESTROY,
)
LISTED = (*JUDGED, GAME, *INSTANT)  # 일일 소식에 싣는 순서


@dataclass(frozen=True)
class Feat:
    """한 캐릭터의 일 하나. value 는 레벨, 넘은 기준값, 강화의 성 수다."""

    realm: Realm
    ocid: str
    kind: str
    value: int = 0
    others: tuple[str, ...] = ()  # 전투력 역전과 넘친 순위 소식의 상대
    id: str = ""  # 메이플 업적의 id. 이때 value 는 0 이다


def due(now: datetime, last: date | None) -> bool:
    """오늘 판정할 차례인지. 10시에 꺼져 있었으면 그날 켜진 뒤에 하고, 자정을 넘기면 다음 10시에 합친다."""
    return now.hour >= HOUR and last != now.date()


def judge(best: Mapping[str, int], now: Mapping[str, int]) -> dict[str, int]:
    """종류 → 새로 이룬 값. 최고값이 없는 종류는 첫 확인이라 만들지 않고, 이번에 못 받은 종류는 건너뛴다."""
    found = {}
    for kind, value in now.items():
        feat = reached(RULES[kind], best.get(kind), value)
        if feat is not None:
            found[kind] = feat
    return found


def power_overtakes(
    before: Mapping[str, int], after: Mapping[str, int]
) -> dict[str, tuple[str, ...]]:
    """ocid → 이번에 앞지른 상대, 전투력이 높은 순서로. 한 서버의 한 월드마다 부른다 (#285).

    before, after = 이번 값을 반영하기 전과 뒤의 최고값. before 에 없는 사람은 첫 확인이라 견주지 않는다.
    최고값은 내려가지 않으므로, 상대가 약해져서 바뀐 순위는 나오지 않는다.
    """
    found = {}
    for me, old in before.items():
        passed = [o for o in before if old <= before[o] and after[me] > after[o]]
        if passed:
            found[me] = tuple(sorted(passed, key=lambda o: (-after[o], o)))
    return found


def arrange(feats: Iterable[Feat]) -> list[tuple[str, list[Feat]]]:
    """(ocid, 한 일)의 목록. 한 사람은 한 자리이고, 사람의 순서는 각자의 첫 번째 일로 정한다.

    상대가 있는 같은 종류의 줄이 여럿이면(넘친 순위 소식, 못 보낸 전투력 역전) 상대를 모아 하나로 잇는다.
    """

    def order(feat: Feat) -> tuple[int, int, str]:
        return LISTED.index(feat.kind), -feat.value, feat.ocid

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
