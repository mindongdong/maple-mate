"""#403 2단계 실제 캐릭터 대조: 메이트 값 표. 넥슨을 부르지 않는다. 대조용 브랜치에만 둔다.

실행(레포 폴더에서):
    PYTHONPATH=$PWD uv run --frozen --no-sync python scripts/compare_item_percent.py <파일.json> …

파일 하나가 캐릭터 하나다. 아래 이름마다 넥슨 응답을 그대로 넣는다.
    basic       character/basic
    stat        character/stat
    equipment   character/item-equipment
    set_effect  character/set-effect
    hyper_stat  character/hyper-stat
    ability     character/ability
    hexa_stat   character/hexamatrix-stat
    symbol      character/symbol-equipment
    pet         character/pet-equipment
    skill       character/skill (character_skill_grade=0)
    raider      user/union-raider
    artifact    user/union-artifact
    champion    user/union-champion
    guild       guild/basic (길드가 없으면 {} 이거나 빼도 된다)

직업, 레벨대, 부위, 메이트 값만 찍는다. 캐릭터 이름, 서버, 길드, 파일 이름, 오류의 원문은 찍지 않고 파일의 차례로 부른다.
`환산주스탯`, `환산 추옵` 칸은 사람이 사이트에서 읽어 채운다. 기준(임시값): 차이의 중앙값 1%p 안, 가장 큰 차이 3%p 안.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from maple_mate.character import item_summary
from maple_mate.character.combat_power import (
    EstimateError,
    PowerMaterials,
    estimate_best_power,
)
from maple_mate.character.equipment_slots import SLOT_CHOICES
from maple_mate.character.item import choose_worn
from maple_mate.registration.realm import is_challengers

NAMES = "stat equipment set_effect hyper_stat ability hexa_stat symbol pet skill raider artifact champion guild"

_exact: list[float] = []  # 마지막 장비의 반올림하기 전 값
_worth = item_summary._worth


def _seen(*args):
    _exact[:] = [float(_worth(*args))]
    return _exact[0]


item_summary._worth = _seen


def rows(number: int, got: dict) -> list[str]:
    basic = got["basic"]
    job = basic["character_class"]
    if job not in item_summary.MAIN_STATS:
        job = "직업 표에 없음"
    who = f"| {number} | {job} | {int(basic['character_level']) // 10 * 10}대"
    if is_challengers(basic.get("world_name")):
        return [f"{who} | | 챌린저스라 바꾸지 않음 | | | | |"]
    materials = PowerMaterials(
        basic["character_class"],
        basic["character_level"],
        *(got.get(name) or {} if name == "guild" else got[name] for name in NAMES.split()),
    )
    try:
        best = estimate_best_power(materials)
    except EstimateError:
        return [f"{who} | | 전투력을 계산하지 못함 | | | | |"]
    equipment = got["equipment"]
    worn = choose_worn(equipment, best.preset, best.rate)
    if worn is None or best.rate is None:
        return [f"{who} | | 바꿀 수 없음 | | | | |"]
    # `choose_worn` 과 같은 장비를 한 번 더 읽어 반올림하기 전 값을 얻는다
    raws = equipment.get(f"item_equipment_preset_{best.preset}")
    if best.preset == equipment.get("preset_no"):
        raws = equipment["item_equipment"]
    found = {raw["item_equipment_slot"]: raw for raw in raws or []}
    lines = []
    for slot in SLOT_CHOICES:
        item = worn.slots.get(slot)
        if item is None or not item.summary.potential or slot not in found:
            continue
        _exact.clear()
        item_summary.summarize(
            found[slot], slot, equipment.get("character_class"), None, best.rate
        )
        exact = f"{_exact[0]:.1f}" if _exact and _exact[0] else ""
        words = " ".join([*item.summary.potential, *("+" + f for f in item.summary.flat)])
        lines.append(f"{who} | {slot} | {words} | {exact} | | {item.summary.flame} | |")
    return lines or [f"{who} | | 잠재가 있는 장비 없음 | | | | |"]


def main(paths: list[str]) -> None:
    print("| 차례 | 직업 | 레벨대 | 부위 | 메이트 | 반올림 전 | 환산주스탯 | 메이트 추옵 | 환산 추옵 |")
    print("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for number, path in enumerate(paths, 1):
        try:
            lines = rows(number, json.loads(Path(path).read_text()))
        except (KeyError, TypeError, ValueError, AttributeError, OSError) as exc:
            lines = [f"| {number} | | | | 파일을 읽지 못함({type(exc).__name__}) | | | | |"]
        print("\n".join(lines))


if __name__ == "__main__":
    main(sys.argv[1:])
