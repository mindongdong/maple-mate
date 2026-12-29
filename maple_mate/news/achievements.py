"""업적 판정 (순수 — discord·DB·넥슨 비의존, #127). 기준값은 `achievements.toml` 에만 있다.

`best` 는 그 캐릭터의 지금까지 최고값이다. 직전 값이 아니라서, 내려갔다 다시 올라도
같은 업적이 또 나오지 않는다.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path

KINDS = {"level", "union", "power"}


@dataclass(frozen=True)
class Rule:
    """업적 한 종류의 기준값. step 이 있으면 마지막 값 뒤로 그 간격마다 이어진다."""

    values: tuple[int, ...]
    step: int | None = None


def load(path: Path) -> dict[str, Rule]:
    """설정 파일 → 종류별 기준. 종류나 값이 잘못됐으면 ValueError."""
    tables = tomllib.loads(path.read_text(encoding="utf-8"))
    if set(tables) != KINDS:
        raise ValueError(f"업적 종류는 {sorted(KINDS)} 여야 한다: {sorted(tables)}")
    return {kind: _rule(kind, table) for kind, table in tables.items()}


def _rule(kind: str, table: object) -> Rule:
    match table:
        case {"values": [int(), *_] as values} if len(table) == 1:
            rule = Rule(tuple(values))
        case {"start": int(start), "step": int(step)} if len(table) == 2 and step > 0:
            rule = Rule((start,), step)
        case _:
            raise ValueError(f"읽을 수 없는 업적 기준: {kind}: {table}")
    if not all(isinstance(value, int) for value in rule.values) or not all(
        low < high for low, high in pairwise((0, *rule.values))
    ):
        raise ValueError(f"업적 기준은 0보다 큰 정수의 오름차순이어야 한다: {kind}")
    return rule


def reached(rule: Rule, best: int | None, now: int) -> int | None:
    """이번에 처음 넘은 기준 중 가장 높은 것. 첫 확인(best 없음)이면 None."""
    passed = [value for value in rule.values if value <= now]
    if best is None or not passed:
        return None
    top = passed[-1]
    if rule.step:
        top += (now - top) // rule.step * rule.step
    return top if top > best else None


def level_reached(best: int | None, level: int, level_from: int) -> int | None:
    """레벨 업적. level_from(레벨업 소식이 나가는 레벨)부터는 그 소식이 대신한다."""
    return None if level >= level_from else reached(RULES["level"], best, level)


RULES = load(Path(__file__).with_name("achievements.toml"))
