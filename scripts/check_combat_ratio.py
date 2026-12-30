"""#315 확인 — 익셉셔널 강화와 아스트라 아워글라스를 세기 전과 뒤의 비율(실제 전투력 ÷ 계산값).

이름, ocid, 키는 찍지 않는다. 고치기 전의 값은 응답에서 그 수치를 뺀 재료를 지금 코드에 넣어 얻는다.

    uv run python -m scripts.check_combat_ratio names.txt --limit 80

names.txt 는 캐릭터 이름을 한 줄에 하나씩 적은 파일이다(레포 밖에 둔다). 키는 NEXON_APP_KEY 에서 읽고,
네트워크가 키를 넣어 주는 환경이면 없어도 된다. 한 명에 약 16번 부른다(개발 단계 키는 하루 1,000번이라 60명씩 이틀에 나눈다).

- `고친 뒤` 의 중앙값이 `고치기 전` 보다 `나머지` 에 가까우면 둔다. 멀면 combat_power.py 에서
  `이 줄만 지운다`, `아래 줄만 지운다` 고 적힌 한 줄을 지운다. 둘은 따로 지운다.
- 차이가 `±` (중앙값의 오차)보다 작으면 가를 수 없다. 사람을 늘린다.
- `태도의 데미지·보공 뺌` 이 `나머지` 에 더 가까우면 아워글라스를 낄 때 태도의 두 수치를 빼야 한다.
- 마지막 줄의 배수가 1.287 과 다르면 고친다.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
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
EXCEPTIONAL, HOURGLASS = "익셉셔널", "아워글라스"
GROUPS = (
    "익셉셔널을 낀 사람(제로 제외)",
    "아워글라스를 낀 제로",
    "대검만 낀 제로",
    "나머지",
)
VARIANTS = (
    "고치기 전",
    "익셉셔널만 셈",
    "아워글라스만 셈",
    "고친 뒤",
    "고친 뒤, 태도의 데미지·보공 뺌",
)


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


def without(m: cp.PowerMaterials, *what: str) -> cp.PowerMaterials:
    """지금 낀 장비에서 그 수치를 뺀 재료. 빼면 고치기 전의 계산과 같다."""
    items = [
        {k: v for k, v in i.items() if k != "item_exceptional_option"}
        if EXCEPTIONAL in what
        else i
        for i in worn(m)
        if not (HOURGLASS in what and is_hourglass(m, i))
    ]
    return replace(m, equipment={**m.equipment, "item_equipment": items})


def without_blade_damage(m: cp.PowerMaterials) -> cp.PowerMaterials:
    """무기 칸(태도)의 기본·추가 옵션, 잠재, 소울에서 데미지와 보공을 뺀 재료."""
    items = copy.deepcopy(worn(m))
    for item in items:
        if item["item_equipment_slot"] != "무기":
            continue
        item["item_total_option"] |= {"damage": "0", "boss_damage": "0"}
        for key in list(item):
            if re.fullmatch(r"(additional_)?potential_option_\d|soul_option", key):
                text = item[key] or ""
                if "데미지" in text and "크리티컬" not in text:
                    item[key] = None
    return replace(m, equipment={**m.equipment, "item_equipment": items})


def ratios(m: cp.PowerMaterials) -> list[float]:
    found = [
        ratio_of(without(m, EXCEPTIONAL, HOURGLASS)),
        ratio_of(without(m, HOURGLASS)),
        ratio_of(without(m, EXCEPTIONAL)),
        ratio_of(m),
    ]
    if any(is_hourglass(m, i) for i in worn(m)):
        found.append(ratio_of(without_blade_damage(m)))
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
    after: dict[str, float] = {}
    for group in GROUPS:
        people = [values for g, values in rows if g == group]
        lines.append(f"\n{group}: {len(people)}명")
        for n, label in enumerate(VARIANTS):
            column = [values[n] for values in people if len(values) > n]
            if column:
                lines.append(line(label, column))
        if people:
            after[group] = statistics.median(values[3] for values in people)
    if {GROUPS[2], GROUPS[3]} <= after.keys():
        new = 1.287 * after[GROUPS[2]] / after[GROUPS[3]]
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
    if not hasattr(cp, "_exceptional_total"):
        sys.exit("#315가 들어간 코드에서 돌려야 합니다")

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
