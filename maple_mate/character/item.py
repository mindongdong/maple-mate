"""장비 파싱 (전달-무관). item-equipment 응답에서 선택 슬롯 1개를 뽑아 수치 나열.
추옵·작·잠재를 짧은 글로 줄이는 것은 `item_summary` 가 한다.

**우열 판정 안 함**(design §3.2) — 표시만. 스타포스는 정적 부위표로 보정(0성 vs 불가),
잠재/에디셔널 잠재는 grade==null 이면 숨김(불가/미설정 동적 판정). 순수 파싱은 단위테스트 대상.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import equipment_slots
from .item_summary import ItemSummary, summarize


@dataclass(frozen=True)
class PotentialView:
    grade: str
    options: tuple[str, ...]


@dataclass(frozen=True)
class ItemSlotView:
    slot: str
    item_name: str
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


def find_slot_item(item_equipment: dict, slot: str) -> dict | None:
    """item_equipment.item_equipment 에서 슬롯명이 일치하는 장비(순수함수). 미착용 → None."""
    for raw in item_equipment.get("item_equipment") or []:
        if raw.get("item_equipment_slot") == slot:
            return raw
    return None


def parse_item(
    raw: dict, slot: str, job: str | None = None, sub: dict | None = None
) -> ItemSlotView:
    """장비 1개 → 표시용 뷰(순수함수). 스타포스는 정적표 보정, 잠재는 grade null 이면 숨김.

    job 과 sub(제로의 대검)는 요약에만 쓴다.
    """
    summary = summarize(raw, slot, job, sub)
    capable = equipment_slots.starforce_capable(
        slot, special_ring_level=summary.ring_level
    )
    starforce = raw.get("starforce") if capable else None
    return ItemSlotView(
        slot=slot,
        item_name=raw.get("item_name", "?"),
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
