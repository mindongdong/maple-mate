"""넥슨 스케줄러에 남은 주간·월간 보스 (#415). 순수 함수다. 값은 스케줄러 홈이 받아 둔 것이다."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ..scheduler.category_filter import BUCKET_BOSS
from ..scheduler.service import CYCLE_MONTHLY, CYCLE_WEEKLY, Homework, by_bucket
from .rules import BOSSES, Boss


@dataclass(frozen=True)
class Left:
    """남은 보스 하나. level 은 캐릭터마다 난이도가 다르면 없다. names = 남긴 캐릭터."""

    boss: Boss
    level: str | None
    names: tuple[str, ...]


def bosses_left(homeworks: Iterable[Homework], excluded: frozenset[str]) -> list[Left]:
    """등록했고 아직 끝내지 않은 보스, 메뉴의 순서로. excluded = 스케줄러에서 숨긴 묶음."""
    found: dict[str, list[tuple[str, str]]] = {}
    for hw in homeworks:
        for item in by_bucket(hw, excluded).get(BUCKET_BOSS, []):
            boss, level = _boss(item.name), item.difficulty.lower()
            if item.done or item.cycle not in (CYCLE_WEEKLY, CYCLE_MONTHLY):
                continue
            if boss and level in boss.levels:
                found.setdefault(boss.key, []).append((level, hw.character_name))
    left = []
    for boss in BOSSES.values():
        if given := found.get(boss.key):
            levels = {level for level, _ in given}
            names = tuple(dict.fromkeys(name for _, name in given))
            left.append(Left(boss, levels.pop() if len(levels) == 1 else None, names))
    return left


def _boss(name: str) -> Boss | None:
    """스케줄러의 이름 → 보스. 스케줄러는 `선택받은 세렌` 처럼 앞에 말을 더 붙이기도 한다."""
    name = name.replace(" ", "")
    return next(
        (b for b in BOSSES.values() if name.endswith(b.name.replace(" ", ""))), None
    )
