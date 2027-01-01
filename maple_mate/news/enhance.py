"""강화 소식 판정 (순수 — discord·DB·넥슨 비의존, #125).

강화 이력에서 20성 이상 성공, 유니크에서 오른 레전드리, 20성 이상에서의 파괴를 고른다.
종류마다 마지막으로 본 기록의 시각을 두고 그 뒤의 것만 본다. 넥슨에 들어오는 데 걸리는 시간이
스타포스는 5분, 큐브와 재설정은 30분까지라 하나로 세면 늦게 온 것을 놓친다.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from enum import Enum
from typing import NamedTuple

from ..history.potential_service import (
    ADDITIONAL_KIND,
    CUBE_TYPE,
    RESET_TYPE,
    CubeRecord,
    ResetRecord,
    _from_grade,
    _kind_of,
)
from ..history.service import CACHE_TYPE, KST, StarforceAttempt

MIN_STAR = 20
STAR_SOURCE = CACHE_TYPE
ROLL_DAYS = 7  # 몇 번 만인지 셀 때 보는 날 수. 오늘을 넣는다(#306)
SOURCES = (STAR_SOURCE, CUBE_TYPE, RESET_TYPE)  # 이력의 종류. 표시도 이 이름으로 둔다
ROLLED = (CUBE_TYPE, RESET_TYPE)  # 잠재를 돌린 이력. 몇 번 만인지는 합쳐 센다

Records = Mapping[str, Sequence[StarforceAttempt | CubeRecord | ResetRecord]]


class FeatKind(str, Enum):
    """강화 소식의 종류. 정의 순서 = 싣는 순서."""

    STAR = "star"
    LEGEND = "legend"
    DESTROY = "destroy"


class Rolls(NamedTuple):
    """유니크에서 몇 번 돌려 레전드리가 됐는지(#306)."""

    tries: int
    started: bool  # 유니크가 된 기록까지 봤는지. 아니면 본 기록 안에서의 횟수다


@dataclass(frozen=True)
class Feat:
    """한 아이템에 일어난 일 하나."""

    kind: FeatKind
    character: str
    item: str
    at: datetime
    star: int = 0  # 성공은 강화 뒤, 파괴는 강화 전. 레전드리는 0
    additional: bool = False  # 레전드리: 에디셔널 잠재인지
    # 레전드리: 등급이 오른 바로 그 기록과 몇 번 만인지. 셀 수 없으면 rolls 는 None
    record: CubeRecord | ResetRecord | None = field(
        default=None, compare=False, repr=False
    )
    rolls: Rolls | None = None


class Success(NamedTuple):
    """20성 이상에 성공한 기록 하나."""

    character: str
    item: str
    star: int


def successes(rows: Iterable[StarforceAttempt]) -> list[Success]:
    """받은 기록의 20성 이상 성공 모두. 이미 소식으로 나간 것도 든다(#294)."""
    return [
        Success(row.character_name, row.target_item, row.after_star)
        for row in rows
        if row.result == "성공" and row.after_star >= MIN_STAR
    ]


def dates(now: datetime) -> list[date]:
    """받을 날짜. 이보다 오래된 강화는 늦은 소식이라 버린다."""
    today = now.astimezone(KST).date()
    return [today - timedelta(days=1), today]


def earlier(now: datetime) -> list[date]:
    """몇 번 만인지 셀 때 `dates` 다음으로 볼 날짜. 가까운 날부터다."""
    today = now.astimezone(KST).date()
    return [today - timedelta(days=back) for back in range(2, ROLL_DAYS)]


def order(feat: Feat) -> tuple[int, int, datetime]:
    return list(FeatKind).index(feat.kind), -feat.star, feat.at


def pick(
    records: Records, seen: Mapping[str, datetime], now: datetime
) -> tuple[list[Feat], dict[str, datetime]]:
    """(새 소식, 받은 종류마다 이제 본 시각). seen 에 없는 종류는 첫 확인이라 지금부터 본다.

    지금보다 뒤의 시각이 적힌 기록은 그때가 될 때까지 보지 않는다. 본 시각이 앞서 가면 그 사이의 강화를 놓친다.
    """
    marks: dict[str, datetime] = {}
    new: list[tuple[datetime, int, Feat]] = []
    for source, rows in records.items():
        if source not in seen:
            marks[source] = now
            continue
        times = [(_time(row.date_create), row) for row in rows]
        timed = [(at, row) for at, row in times if at and at <= now]
        marks[source] = max([seen[source], *(at for at, _ in timed)])
        for at, row in timed:
            if at > seen[source] and (feat := _judge(row, at)) is not None:
                # 시각이 같으면 성 수가 높은 쪽이 나중이다
                new.append((at, getattr(row, "before_star", 0), feat))

    # 같은 아이템은 마지막 일만 남긴다 — 곧바로 파괴된 성공을 축하하지 않는다
    last: dict[tuple, Feat] = {}
    for _, _, feat in sorted(new, key=lambda found: found[:2]):
        legend = feat.kind is FeatKind.LEGEND
        last[feat.character, feat.item, legend, feat.additional] = feat
    return list(last.values()), marks


def _time(text: object) -> datetime | None:
    try:
        at = datetime.fromisoformat(text)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=KST)


def _judge(
    row: StarforceAttempt | CubeRecord | ResetRecord, at: datetime
) -> Feat | None:
    if not row.target_item:
        return None
    base = {"character": row.character_name, "item": row.target_item, "at": at}
    if isinstance(row, StarforceAttempt):
        if row.result == "성공" and row.after_star >= MIN_STAR:
            return Feat(FeatKind.STAR, **base, star=row.after_star)
        if row.result == "파괴" and row.before_star >= MIN_STAR:
            return Feat(FeatKind.DESTROY, **base, star=row.before_star)
        return None
    additional = _kind_of(row) == ADDITIONAL_KIND
    before, after = (
        (row.before_add, row.after_add)
        if additional
        else (row.before_pot, row.after_pot)
    )
    if (_from_grade(before), _from_grade(after)) != ("유니크", "레전드리"):
        return None
    return Feat(FeatKind.LEGEND, **base, additional=additional, record=row)
