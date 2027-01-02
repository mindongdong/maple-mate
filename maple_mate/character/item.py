"""장비 파싱 (전달-무관). item-equipment 응답에서 보여 줄 세팅을 고르고 장비마다 수치를 나열한다.
추옵·작·잠재를 짧은 글로 줄이는 것은 `item_summary` 가 한다.

**우열 판정 안 함**(design §3.2) — 표시만. 스타포스는 정적 부위표로 보정(0성 vs 불가),
잠재/에디셔널 잠재는 grade==null 이면 숨김(불가/미설정 동적 판정). 순수 파싱은 단위테스트 대상.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from . import equipment_slots
from .combat_power import Rate
from .item_summary import ItemSummary, summarize


@dataclass(frozen=True)
class PotentialView:
    grade: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class ItemSlotView:
    slot: str
    item_name: str
    part: str  # 장비의 종류. `상의` 칸의 `한벌옷` 을 가른다
    icon_url: str | None  # 장비 아이콘 이미지 URL(카드 렌더용)
    starforce: str | None  # None=스타포스 불가 부위(숨김) / 문자열=강화 단계
    potential: PotentialView | None  # None=잠재 없음/불가
    additional_potential: PotentialView | None
    summary: ItemSummary  # 추옵·작·잠재 요약


def _potential(grade: str | None, options: list[str | None]) -> PotentialView | None:
    """잠재 등급+옵션 → PotentialView. grade 가 falsy(잠재 불가/미설정)면 None(숨김)."""
    if not grade:
        return None
    return PotentialView(grade=grade, options=tuple(o for o in options if o))


def parse_item(
    raw: dict,
    slot: str,
    job: str | None = None,
    sub: dict | None = None,
    rate: Rate | None = None,
) -> ItemSlotView:
    """장비 1개 → 표시용 뷰(순수함수). 스타포스는 정적표 보정, 잠재는 grade null 이면 숨김.

    job 과 sub(제로의 대검), rate(교환비)는 요약에만 쓴다.
    """
    summary = summarize(raw, slot, job, sub, rate)
    capable = equipment_slots.starforce_capable(
        slot, special_ring_level=summary.ring_level
    )
    starforce = raw.get("starforce") if capable else None
    return ItemSlotView(
        slot=slot,
        item_name=raw.get("item_name") or "?",
        part=raw.get("item_equipment_part") or "",
        icon_url=raw.get("item_icon"),
        starforce=starforce,
        potential=_potential(
            raw.get("potential_option_grade"),
            [
                raw.get("potential_option_1"),
                raw.get("potential_option_2"),
                raw.get("potential_option_3"),
            ],
        ),
        additional_potential=_potential(
            raw.get("additional_potential_option_grade"),
            [
                raw.get("additional_potential_option_1"),
                raw.get("additional_potential_option_2"),
                raw.get("additional_potential_option_3"),
            ],
        ),
        summary=summary,
    )


# ── 보여 줄 세팅 ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Worn:
    slots: Mapping[str, ItemSlotView]  # 부위 → 보여 줄 세팅의 장비. 빈 부위는 없다
    rest: tuple[ItemSlotView, ...]  # 지금 낀 것과 프리셋 1~3 가운데 slots 에 없는 장비
    best: bool  # 전투력을 계산한 세팅인지. 거짓이면 지금 낀 것이다


def choose_worn(
    equipment: dict, preset: int | None = None, rate: Rate | None = None
) -> Worn | None:
    """장비 응답 → 보여 줄 장비(순수함수). preset 과 rate 는 전투력을 계산한 프리셋과 그때의 교환비.
    장비가 하나도 없으면 None.

    고른 프리셋에 없는 부위를 지금 낀 것으로 메우지 않는다 — 실제로 없는 세팅이 된다.
    """
    now = _in_slots(equipment.get("item_equipment"))
    presets = {
        n: _in_slots(equipment.get(f"item_equipment_preset_{n}")) for n in (1, 2, 3)
    }
    if not now and not any(presets.values()):
        return None
    if active := equipment.get("preset_no"):
        presets[active] = now
    best = bool(active and preset and presets.get(preset))
    shown = presets[preset] if best else now

    job = equipment.get("character_class")
    # 제로는 `보조무기` 칸에 대검과 아스트라 아워글라스가 함께 올 수 있다. 게임에서 옵션이 적용되는
    # 아워글라스가 남게 대검을 먼저 넣는다.
    slots = {
        raw["item_equipment_slot"]: raw
        for raw in sorted(shown, key=_is_sword, reverse=True)
    }
    seen = [_without_slot(raw) for raw in slots.values()]
    rest = []
    for items in (shown, now, *presets.values()):
        sub = _sword(items)
        for raw in items:
            if (same := _without_slot(raw)) not in seen:
                seen.append(same)
                slot = raw["item_equipment_slot"]
                rest.append(parse_item(raw, slot, job, sub, rate))
    sub = _sword(shown)
    return Worn(
        {slot: parse_item(raw, slot, job, sub, rate) for slot, raw in slots.items()},
        tuple(rest),
        best,
    )


def _in_slots(items: list[dict] | None) -> list[dict]:
    """비교하는 부위의 장비만. `예비 특수 반지` 처럼 끼지 않은 칸은 뺀다."""
    return [
        raw
        for raw in items or []
        if raw.get("item_equipment_slot") in equipment_slots.SLOT_CHOICES
    ]


def _is_sword(raw: dict) -> bool:
    return raw.get("item_equipment_part") == "대검"


def _sword(items: Iterable[dict]) -> dict | None:
    """제로의 대검. 태도의 추옵도 대검의 기본 공격력으로 정해진다."""
    return next(filter(_is_sword, items), None)


def _without_slot(raw: dict) -> dict:
    """같은 장비인지 볼 값. 칸만 바꿔 낀 반지는 같은 장비다."""
    return {k: v for k, v in raw.items() if k != "item_equipment_slot"}
