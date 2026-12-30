"""전투력 계산 확인 — 익셉셔널 강화와 아스트라 아워글라스를 셀 때와 세지 않을 때의 비율(실제 ÷ 계산값, #315).

이름, ocid, 키는 찍지 않는다. `지금 식` 은 combat_power.py 그대로다(익셉셔널은 세고 아워글라스는 세지 않는다).
나머지 둘은 재료를 바꿔 같은 코드에 넣는다. 2026-12-30에 잰 결과와 정한 것은 ADR-0032에 있다.

    uv run python -m scripts.check_combat_ratio names.txt --limit 80

names.txt 는 캐릭터 이름을 한 줄에 하나씩 적은 파일이다(레포 밖에 둔다). 네 묶음을 20명씩 적는다. 키는
NEXON_APP_KEY 에서 읽고, 네트워크가 키를 넣어 주는 환경이면 없어도 된다. 한 명에 약 16번 부른다(개발 단계 키는
하루 1,000번이라 60명씩 이틀에 나눈다).

- 익셉셔널: `지금 식` 의 중앙값이 `익셉셔널을 세지 않음` 보다 `나머지` 에 가까우면 세는 것이 맞다.
- 아워글라스: `지금 식` 의 중앙값이 `대검만 낀 제로` 와 같으면 세지 않는 것이 맞다. `아워글라스까지 셈` 이 더
  가까우면 게임이 바뀐 것이다.
- 차이가 `±` (중앙값의 오차)보다 작으면 가를 수 없다. 사람을 늘린다.
- 마지막 줄의 배수는 자가 점검에만 쓰이고 구한 전투력에서는 상쇄된다. 제로가 점검 범위를 벗어날 때 고친다.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import re
import statistics
import sys
from collections import Counter
from dataclasses import replace
from pathlib import Path

from maple_mate.character import combat_power as cp
from maple_mate.character.service import _fetch_power_materials
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.registration.realm import is_challengers

MIN_THROTTLE = 0.2  # 개발 단계 키의 한도는 초당 5번
CALLS_PER_PERSON = 16
HOURGLASS = "아워글라스"
GROUPS = (
    "익셉셔널을 낀 사람(제로 제외)",
    "아워글라스를 낀 제로",
    "대검만 낀 제로",
    "나머지",
)
VARIANTS = ("익셉셔널을 세지 않음", "지금 식", "아워글라스까지 셈")


class _Probe(float):
    """자가 점검의 아래 한계 자리에 넣어, 코드가 구한 비율을 그대로 받아 적는다."""

    def __new__(cls, seen: list[float]):
        self = super().__new__(cls, 0.0)
        self.seen = seen
        return self

    def __le__(self, ratio: object) -> bool:
        self.seen.append(ratio)
        return True


def ratio_of(m: cp.PowerMaterials) -> float:
    """길드 스킬까지 넣은 비율. 세트 개수가 어긋나는 등 계산할 수 없으면 EstimateError."""
    seen: list[float] = []
    kept = cp._RATIO_RANGE, cp._GUILD_MISSING_RATIO
    cp._RATIO_RANGE, cp._GUILD_MISSING_RATIO = (_Probe(seen), float("inf")), 0.0
    try:
        cp.estimate_best_power(m)
    finally:
        cp._RATIO_RANGE, cp._GUILD_MISSING_RATIO = kept
    return seen[-1]


def worn(m: cp.PowerMaterials) -> list[dict]:
    return m.equipment.get("item_equipment") or []


def has_exceptional(item: dict) -> bool:
    option = item.get("item_exceptional_option") or {}
    keys = ("str", "dex", "int", "luk", "max_hp", "attack_power", "magic_power")
    return any(int(option.get(key) or 0) for key in keys)


def is_hourglass(m: cp.PowerMaterials, item: dict) -> bool:
    return (
        m.job == "제로"
        and item["item_equipment_slot"] == "보조무기"
        and item["item_equipment_part"] != "대검"
    )


def group_of(m: cp.PowerMaterials) -> str:
    if m.job == "제로":
        return GROUPS[1] if any(is_hourglass(m, i) for i in worn(m)) else GROUPS[2]
    return GROUPS[0] if any(map(has_exceptional, worn(m))) else GROUPS[3]


def without_exceptional(m: cp.PowerMaterials) -> cp.PowerMaterials:
    items = [
        {k: v for k, v in i.items() if k != "item_exceptional_option"} for i in worn(m)
    ]
    return replace(m, equipment={**m.equipment, "item_equipment": items})


def with_hourglass(m: cp.PowerMaterials) -> cp.PowerMaterials:
    """아워글라스까지 센 재료. 계산은 제로의 보조무기 칸을 빼므로 다른 칸으로 옮겨 넣는다."""
    items = [
        i | {"item_equipment_slot": HOURGLASS} if is_hourglass(m, i) else i
        for i in worn(m)
    ]
    return replace(m, equipment={**m.equipment, "item_equipment": items})


def ratios(m: cp.PowerMaterials) -> list[float]:
    found = [ratio_of(without_exceptional(m)), ratio_of(m)]
    if any(is_hourglass(m, i) for i in worn(m)):
        found.append(ratio_of(with_hourglass(m)))
    return found


def line(label: str, values: list[float]) -> str:
    values = sorted(values)
    middle = statistics.median(values)
    text = f"  {label:<18} 중앙값 {middle:.4f}"
    if len(values) >= 4:
        low, _, high = statistics.quantiles(values, n=4, method="inclusive")
        error = 0.93 * (high - low) / len(values) ** 0.5
        text += f" ±{error:.4f} · 가운데 절반 {low:.3f}~{high:.3f}"
    text += f" · 전체 {values[0]:.3f}~{values[-1]:.3f}"
    low, high = cp._RATIO_RANGE
    outside = sum(not low <= v <= high for v in values)
    under = sum(v < cp._GUILD_MISSING_RATIO for v in values)
    return text + f" · 점검 범위 밖 {outside} · 1.0 미만 {under}"


def report(rows: list[tuple[str, list[float]]], skipped: Counter) -> str:
    lines = [f"계산한 사람 {len(rows)}명"]
    lines += [f"  뺀 사람 {n}명: {why}" for why, n in skipped.most_common()]
    now: dict[str, float] = {}
    for group in GROUPS:
        people = [values for g, values in rows if g == group]
        lines.append(f"\n{group}: {len(people)}명")
        for n, label in enumerate(VARIANTS):
            column = [values[n] for values in people if len(values) > n]
            if column:
                lines.append(line(label, column))
        if people:
            now[group] = statistics.median(values[1] for values in people)
    if {GROUPS[2], GROUPS[3]} <= now.keys():
        new = 1.287 * now[GROUPS[2]] / now[GROUPS[3]]
        lines.append(
            f"\n제로의 고유 배수: 지금 1.287, 대검만 낀 제로로 다시 구하면 {new:.3f}"
        )
    return "\n".join(lines)


async def materials(nexon: NexonClient, name: str) -> cp.PowerMaterials | str:
    """재료. 견줄 수 없는 사람이면 그 이유."""
    ocid = await nexon.get_ocid(name)
    basic = await nexon.character_basic(ocid)
    if is_challengers(basic.get("world_name")):
        return "챌린저스"
    if basic.get("access_flag") == "false":
        return "7일 넘게 접속하지 않음"
    found = await _fetch_power_materials(nexon, ocid, basic)
    nexon.forget(ocid)  # 응답이 한 명에 약 0.7MB
    return found


async def check(nexon: NexonClient, names: list[str]) -> str:
    rows: list[tuple[str, list[float]]] = []
    skipped: Counter = Counter()
    for n, name in enumerate(names, start=1):
        try:
            found = await materials(nexon, name)
            if isinstance(found, str):
                skipped[found] += 1
            else:
                rows.append((group_of(found), ratios(found)))
        except NexonAPIError as exc:  # 넥슨의 글에는 요청한 값이 섞일 수 있다
            skipped[f"조회 실패({exc.error_class.name})"] += 1
        except cp.EstimateError as exc:
            skipped[re.split(r"[(:]", str(exc))[0]] += 1
        except Exception as exc:
            skipped[f"읽지 못함({type(exc).__name__})"] += 1
        if n % 10 == 0:
            print(f"{n}/{len(names)}", file=sys.stderr)
    return report(rows, skipped)


def read_names(path: Path, limit: int) -> list[str]:
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    names = dict.fromkeys(line for line in lines if line and not line.startswith("#"))
    return list(names)[:limit]


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "names", type=Path, help="캐릭터 이름을 한 줄에 하나씩 적은 파일"
    )
    parser.add_argument("--limit", type=int, default=60, help="많아야 몇 명(기본 60)")
    parser.add_argument("--throttle", type=float, default=0.25, help="호출 간격(초)")
    args = parser.parse_args()

    logging.disable(logging.CRITICAL)
    names = read_names(args.names, args.limit)
    throttle = max(MIN_THROTTLE, args.throttle)
    minutes = len(names) * CALLS_PER_PERSON * throttle / 60
    print(
        f"{len(names)}명 · 넥슨 약 {len(names) * CALLS_PER_PERSON}번 · 약 {minutes:.0f}분",
        file=sys.stderr,
    )
    # 키를 네트워크가 넣어 주는 환경에서는 변수가 없다. 보낸 값은 그 키로 바뀐다.
    key = os.environ.get("NEXON_APP_KEY") or "set-by-network"
    async with NexonClient(key, throttle=throttle) as nexon:
        print(await check(nexon, names))


if __name__ == "__main__":
    asyncio.run(main())
