"""메이플 업적 판정 (순수 — discord·DB·넥슨 비의존, #308). 목록은 `game_achievements.toml` 에만 있다.

넥슨은 지금까지 이룬 업적의 이름만 주고 시각과 등급은 주지 않는다. 그래서 새로 이룬 것은 저장해 둔
상태와 견줘 찾는다. 레벨·유니온·전투력의 `기록` 은 `achievements.py` 다.
"""

from __future__ import annotations

import tomllib
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

_GRADES = {"노멀", "레어", "에픽", "유니크", "레전드리"}
# 이 말로 적힌 업적은 혼자 해낸 일이다. 같은 확인에서 이룬 친구와 한 카드에 세우지 않는다
_ALONE = "1인 격파"
_FIELDS = {"name", "what", "how", "said", "grade"}
# 한 사람이 한 번의 확인에서 이만큼의 묶음을 새로 이룬 것으로 나오면 기준이 틀렸던 것으로 본다.
# 한 메시지에 담는 소식 수(5)보다 하나 많다.
FLOOD = 6
AIMS = 3  # `같이 노릴 업적` 에 적는 줄


@dataclass(frozen=True)
class Achievement:
    id: str
    group: str  # 한 번의 확인에서 하나만 올리는 단위
    name: str  # 게임 안의 이름
    what: str  # 하드 세렌
    how: str  # 1인 격파
    said: str  # 하드 세렌 1인 격파에 성공했어요
    grade: str
    tier: int = (
        0  # 첫 격파의 난도. 클수록 어렵고, 0 이면 `같이 노릴 업적` 에 나오지 않는다
    )

    @property
    def instant(self) -> bool:
        """이룬 직후 카드로 올리는지. 아니면 일일 소식이다."""
        return self.grade == "레전드리"

    @property
    def alone(self) -> bool:
        return self.how == _ALONE

    @property
    def feat(self) -> str:
        """하드 세렌 1인 격파"""
        return f"{self.what} {self.how}"


def to_id(name: str) -> str:
    """이름에서 공백과 문장부호를 뺀 것. 응답과 목록의 이름은 이것으로 견준다."""
    return "".join(c for c in unicodedata.normalize("NFC", name) if c.isalnum())


def load(path: Path) -> tuple[Achievement, ...]:
    """목록 파일 → 업적. 칸이나 등급, 단계가 잘못됐거나 id 가 겹치면 ValueError."""
    listed: dict[str, Achievement] = {}
    for group in tomllib.loads(path.read_text(encoding="utf-8"))["group"]:
        for step in group["steps"]:
            known = step.keys() - {"tier"} == _FIELDS and step["grade"] in _GRADES
            if not known or not isinstance(step.get("tier", 0), int):
                raise ValueError(f"읽을 수 없는 업적: {step}")
            item = Achievement(id=to_id(step["name"]), group=group["name"], **step)
            if not item.id or item.id in listed:
                raise ValueError(f"id 가 비었거나 겹치는 업적: {step}")
            listed[item.id] = item
    return tuple(listed.values())


def names_by_account(data: object) -> list[list[str]]:
    """넥슨 응답 → 메이플 계정마다 이룬 업적의 이름. 모양이 틀린 항목은 건너뛴다."""
    return [
        [
            item["achievement_name"]
            for item in _dicts(account, "achievement_achieve")
            if isinstance(item.get("achievement_name"), str)
        ]
        for account in _dicts(data, "account_list")
    ]


def _dicts(parent: object, key: str) -> list[dict]:
    items = parent.get(key) if isinstance(parent, dict) else None
    if not isinstance(items, list):
        return []
    return [item for item in items if isinstance(item, dict)]


def names(data: object) -> set[str]:
    """넥슨 응답 → 모든 메이플 계정이 이룬 업적의 이름."""
    return {name for listed in names_by_account(data) for name in listed}


def check(
    states: Mapping[str, bool], names: Iterable[str]
) -> tuple[list[Achievement], dict[str, bool]]:
    """저장된 상태(id → 이뤘는지)와 이룬 이름 → (소식이 될 업적, 새 상태).

    상태에 없는 id 는 처음 보는 것이라 적기만 한다. 한번 이룬 것은 응답에서 사라져도 되돌리지 않는다.
    """
    done = {to_id(name) for name in names}
    now = {
        item.id: states.get(item.id) is True or item.id in done for item in ACHIEVEMENTS
    }
    # 같은 묶음은 뒤의 것이 앞의 것을 덮는다. 처음부터 혼자 잡으면 1인 격파만 남는다.
    new = {
        item.group: item
        for item in ACHIEVEMENTS
        if states.get(item.id) is False and now[item.id]
    }
    return list(new.values()), now


@dataclass(frozen=True)
class Saved:
    """한 사람의 기준. accounts = 업적이 온 메이플 계정 수, 0 이면 아직 믿지 않는다."""

    accounts: int = 0
    states: Mapping[str, bool] = field(default_factory=dict)
    at: datetime | None = field(default=None, compare=False)  # 저장해 둔 것의 확인 시각


def compare(saved: Saved, data: object) -> tuple[list[Achievement], Saved] | None:
    """저장된 기준과 넥슨 응답 → (소식이 될 업적, 새 기준). 업적이 하나도 오지 않았으면 None (#309).

    일부만 온 응답이 기준이 되면 다음 확인에서 옛 업적이 새것으로 보인다. 그래서 처음이거나, 메이플 계정이
    늘었거나, 한꺼번에 너무 많이 나오면 소식 없이 적기만 하고, 새로 나오는 것이 없는 확인이 한 번 지나야 믿는다.
    """
    listed = [names for names in names_by_account(data) if names]
    if not listed:
        return None
    new, states = check(saved.states, (name for names in listed for name in names))
    if len(listed) <= saved.accounts and len(new) < FLOOD:
        return new, Saved(saved.accounts, states)
    settled = saved.states and not new
    return [], Saved(len(listed) if settled else 0, states)


def aims(states: Mapping[str, bool]) -> list[Achievement]:
    """보스마다 다음으로 이룰 첫 격파 하나씩, 쉬운 것부터 (#312). states 는 누른 사람의 것이다.

    낮은 난도를 건너뛰고 높은 난도를 잡은 사람에게 낮은 난도를 권하지 않는다.
    """
    found: dict[str, Achievement] = {}
    for item in ACHIEVEMENTS:
        done = states.get(item.id)
        if done:
            found.pop(item.group, None)
        elif done is False and item.tier:
            found.setdefault(item.group, item)
    return sorted(found.values(), key=lambda item: item.tier)[:AIMS]


ACHIEVEMENTS = load(Path(__file__).with_name("game_achievements.toml"))
BY_ID = {item.id: item for item in ACHIEVEMENTS}
