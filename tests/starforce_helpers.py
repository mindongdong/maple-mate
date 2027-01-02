"""지어낸 스타포스 기록 (#400). 모양과 글자는 `docs/api/history.md` 에 적힌 실제 응답과 같다."""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import datetime, timedelta

from maple_mate.history.starforce_data import STARFORCE_PROB

BEFORE, AFTER = "2026-03-10", "2026-09-10"  # 2026-03-19 개편 전과 뒤의 날


def record(
    before: int,
    result: str = "성공",
    *,
    item: str = "지어낸 모자",
    at: int = 0,
    day: str = AFTER,
    **fields: object,
) -> dict:
    """day 의 at 초에 before 에서 누른 기록. 파괴된 기록의 after 는 before 와 같다."""
    when = datetime.fromisoformat(f"{day}T00:00:00+09:00") + timedelta(seconds=at)
    return {
        "item_upgrade_result": result,
        "before_starforce_count": before,
        "after_starforce_count": before + (result == "성공"),
        "starcatch_result": "실패/해제" if day < "2026-03-19" else None,
        "superior_item_flag": "슈페리얼 장비 미해당",
        "destroy_defence": "파괴 방지 미적용",
        "upgrade_item": "",
        "character_name": "지어낸 캐릭터",
        "target_item": item,
        "date_create": when.isoformat(),
        "starforce_event_list": [],
    } | fields


def _climb(
    rng: random.Random,
    item: str,
    goal: int,
    *,
    day: str,
    catch: float,
    guard: float,
    keep: bool,
) -> list[dict]:
    """10성에서 goal 까지 오른 기록. catch 는 스타캐치를 맞힌 비율, guard 는 15~17성에서 파괴 방지를 쓴 비율."""
    star, made = 10, []
    while star < goal:
        caught = day >= "2026-03-19" or rng.random() < catch
        guarded = 15 <= star <= 17 and rng.random() < guard
        up, stay, destroy = STARFORCE_PROB[star]
        if caught:
            rest = (1 - up * 1.05) / (1 - up)
            up, stay, destroy = up * 1.05, stay * rest, destroy * rest
        if guarded:
            stay, destroy = stay + destroy, 0.0
        roll, fields = rng.random(), {}
        if caught and day < "2026-03-19":
            fields["starcatch_result"] = "지어낸 성공 글자"  # 실제 글자는 확인 전이다
        if guarded:
            fields["destroy_defence"] = "파괴 방지 적용"
        if roll < up:
            result, after = "성공", star + 1
        elif roll < up + stay:
            result, after = "실패(유지)", star
        else:
            result, after = "파괴", min(star, 22) if keep else 12
        made.append(record(star, result, item=item, day=day, **fields))
        star = after
    return made


def player(
    rng: random.Random,
    goals: Sequence[int],
    *,
    names: int = 20,
    copies: int = 1,
    mix: bool = False,
    day: str = AFTER,
    catch: float = 0.0,
    guard: float = 0.0,
    keep: bool = False,
    prefix: str = "",
) -> list[dict]:
    """한 사람의 기록. 이름이 같은 장비가 copies 개씩이고, mix 면 모든 장비를 번갈아 누른다."""
    climbs = [
        _climb(
            rng,
            f"{prefix}장비{name}",
            rng.choice(goals),
            day=day,
            catch=catch,
            guard=guard,
            keep=keep,
        )
        for name in range(names)
        for _ in range(copies)
    ]
    if not mix:
        made = [one for climb in climbs for one in climb]
    else:
        made = []
        while left := [climb for climb in climbs if climb]:
            made.append(rng.choice(left).pop(0))
    start = datetime.fromisoformat(f"{day}T00:00:00+09:00")
    for at, one in enumerate(made):
        one["date_create"] = (start + timedelta(seconds=at)).isoformat()
    return made
