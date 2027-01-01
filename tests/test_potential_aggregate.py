"""큐브·재설정 기록 읽기와 등급 판정 (순수)."""

from __future__ import annotations

from maple_mate.history.potential_service import (
    ADDITIONAL_KIND,
    POTENTIAL_KIND,
    CubeRecord,
    ResetRecord,
    _from_grade,
    _kind_of,
    parse_cube_records,
    parse_reset_records,
)

WHEN = "2026-05-31T17:00:00+09:00"


def _cube(
    *,
    cube_type: str = "수상한 큐브",
    result: str = "실패",
    before: tuple[str, ...] = ("레전드리", "유니크", "유니크"),
    before_add: tuple[str, ...] = (),
    pot_grade: str = "레전드리",
    add_grade: str = "유니크",
    level: int = 200,
    part: str = "모자",
) -> CubeRecord:
    return CubeRecord(
        cube_type=cube_type,
        item_level=level,
        item_part=part,
        target_item="아케인셰이드 모자",
        result=result,
        pot_grade=pot_grade,
        add_grade=add_grade,
        before_pot=before,
        after_pot=before,
        before_add=before_add,
        after_add=before_add,
        date_create=WHEN,
    )


def _reset(
    *,
    potential_type: str = "잠재능력",
    result: str = "실패",
    before: tuple[str, ...] = ("유니크",),
    before_add: tuple[str, ...] = (),
    pot_grade: str = "레전드리",
    add_grade: str = "유니크",
    level: int = 200,
    part: str = "모자",
) -> ResetRecord:
    return ResetRecord(
        potential_type=potential_type,
        item_level=level,
        item_part=part,
        target_item="아케인셰이드 모자",
        result=result,
        pot_grade=pot_grade,
        add_grade=add_grade,
        before_pot=before,
        after_pot=before,
        before_add=before_add,
        after_add=before_add,
        date_create=WHEN,
    )


# ── 파싱: 계정 전체(닉 필터 없음) + 등급 추출 ──────────────────────────────


def _raw(name: str, result: str = "실패", grades=("레전드리", "유니크")) -> dict:
    return {
        "character_name": name,
        "cube_type": "수상한 큐브",
        "potential_type": "잠재능력",
        "item_upgrade_result": result,
        "item_level": 200,
        "item_equipment_part": "모자",
        "target_item": "아케인셰이드 모자",
        "potential_option_grade": "레전드리",
        "additional_potential_option_grade": "유니크",
        "before_potential_option": [{"value": "x", "grade": g} for g in grades],
        "after_potential_option": [],
        "before_additional_potential_option": [],
        "after_additional_potential_option": [],
        "date_create": WHEN,
    }


def test_parse_cube_returns_all_with_character_name() -> None:
    # 계정 전체화 — 닉 필터 없이 전 캐릭터 반환, character_name 보존.
    records = [_raw("단풍이"), _raw("부캐")]
    parsed = parse_cube_records(records)
    assert len(parsed) == 2
    assert {p.character_name for p in parsed} == {"단풍이", "부캐"}
    assert parsed[0].before_pot == ("레전드리", "유니크")


def test_parse_reset_extracts_grades_and_character_name() -> None:
    parsed = parse_reset_records([_raw("단풍이", grades=("유니크", "레어"))])
    assert len(parsed) == 1
    assert parsed[0].before_pot == ("유니크", "레어")
    assert parsed[0].potential_type == "잠재능력"
    assert parsed[0].character_name == "단풍이"


# ── 종류 판정 (_kind_of 단일 출처, ADR-0015) ──────────────────────────────


def test_kind_of_cube_by_cube_type() -> None:
    assert _kind_of(_cube(cube_type="수상한 큐브")) == POTENTIAL_KIND
    assert _kind_of(_cube(cube_type="에디셔널 큐브")) == ADDITIONAL_KIND


def test_kind_of_reset_by_potential_type() -> None:
    assert _kind_of(_reset(potential_type="잠재능력")) == POTENTIAL_KIND
    assert _kind_of(_reset(potential_type="에디셔널 잠재능력")) == ADDITIONAL_KIND


def test_from_grade_uses_the_highest_regardless_of_order() -> None:
    assert _from_grade(("레어", "유니크", "에픽")) == "유니크"
    assert _from_grade(("", "모르는 등급")) is None


def test_parse_cube_excludes_pulse_enhancer_resets() -> None:
    # 넥슨 9/17: 큐브 이력에 펄스 인핸서(어센던트 펄스 링 전용 특수 재화) 재설정이 섞여 온다(실측
    # cube_type='펄스 인핸서'). 큐브가 아니라 뺀다.
    records = [_raw("단풍이"), {**_raw("단풍이"), "cube_type": "펄스 인핸서"}]
    parsed = parse_cube_records(records)
    assert [p.cube_type for p in parsed] == [records[0]["cube_type"]]
