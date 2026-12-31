"""아이템 자세히 카드 (#291) — 두 칸, 빠진 값, 넘치는 글."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    GRADE_COLORS,
    MUTED,
    NAME,
    PAD,
    SIZE_BODY,
    SIZE_NAME,
    SIZE_NOTE,
    WIDTH,
)
from maple_mate.bot.item_compare_card import Gear, Wearer
from maple_mate.bot.item_detail_card import render_item_detail
from maple_mate.character.item_summary import Detail, Note

from .card_helpers import colors, opened, text_boxes, texts

HAT = Gear("에테르넬 나이트헬름", None, 22, "레전드리", "유니크")
FULL = Detail(
    ("쿨감 2초", "STR 12%", "쿨감 1초"),
    ("STR 7%", "공격력 12", "DEX 5%"),
    Note("164급", "STR 84 · 올스탯 6% · 공 5"),
    Note("12작", "공 72 · STR 32"),
)


def _cell(gear: Gear | None = HAT, detail: Detail = FULL, owner="지우", **kwargs):
    return Wearer("단풍이", owner, None, gear, **kwargs), detail


def _words(monkeypatch, *cells, slot="모자", **marks) -> list[tuple]:
    drawn = texts(monkeypatch)
    render_item_detail(slot, cells, **marks)
    return drawn


def _values(drawn) -> list[str]:
    return [value for value, *_ in drawn]


def test_a_cell_has_every_line(monkeypatch):
    drawn = _words(monkeypatch, _cell())
    written = {value: (size, color) for value, *_, size, color in drawn}
    assert written["지우"] == (SIZE_NAME, NAME) and "★ 22" in written
    assert written["에테르넬 나이트헬름"] == (SIZE_NOTE, MUTED)
    assert written["레전드리"][1] == GRADE_COLORS["레전드리"]
    assert written["유니크"][1] == GRADE_COLORS["유니크"]
    # 좋은 옵션과 나쁜 옵션을 색으로 가르지 않는다
    assert len({written[line] for line in (*FULL.potential, *FULL.additional)}) == 1
    assert written["164급"] == written["12작"]
    assert {"STR 84 · 올스탯 6% · 공 5", "공 72 · STR 32"} <= set(written)


@pytest.mark.parametrize("count", [1, 2])
@pytest.mark.parametrize("challengers", [False, True])
def test_two_cells_stay_low(count, challengers):
    """디스코드는 큰 그림을 줄여 보여 준다."""
    card = render_item_detail("모자", [_cell()] * count, challengers=challengers)
    assert opened(card).height / 2 <= 540 and len(card) <= 300_000


def test_nobody_is_marked_or_orange(monkeypatch):
    drawn = _words(monkeypatch, _cell(), _cell(owner="민지"))
    assert not any("나)" in value for value in _values(drawn))
    assert not any(colors(fill) & set(ACCENT) for *_, fill in drawn)


def test_missing_parts_are_left_out(monkeypatch):
    """잠재가 없으면 `없음`, 추옵이나 작이 없으면 그 줄을 뺀다."""
    plain = Gear("실버블라썸 링", None, 15)
    scrolled = Detail(scroll=Note("3작", "모두 주흔 30%"))
    drawn = _values(_words(monkeypatch, _cell(plain, scrolled), slot="반지1"))
    assert drawn.count("없음") == 2
    assert "작" in drawn and "추옵" not in drawn


def test_a_job_we_do_not_know_has_parts_without_a_name(monkeypatch):
    detail = Detail(FULL.potential, FULL.additional, Note("", "STR 30"))
    drawn = _words(monkeypatch, _cell(detail=detail))
    x = {value: x for value, x, *_ in drawn}
    assert x["추옵"] < x["STR 30"] and {*FULL.potential, *FULL.additional} <= set(x)


def test_a_special_ring_and_an_empty_slot(monkeypatch):
    ring = _cell(Gear("리스트레인트 링", None, ring_level=4), Detail())
    drawn = _words(monkeypatch, ring, _cell(None, Detail(), "민지"), slot="반지1")
    assert _values(drawn) == [
        "반지1",
        "지우",
        "리스트레인트 링",
        "특수 반지 4레벨",
        "민지",
        "끼지 않았어요",
    ]


def _parts(monkeypatch, name: str, parts: str) -> tuple[str, int]:
    detail = Detail(FULL.potential, FULL.additional, Note(name, parts))
    drawn = _words(monkeypatch, _cell(detail=detail))
    value, *_, size, _ = drawn[-1]
    return value, size


@pytest.mark.parametrize(
    ("name", "parts", "shown", "size"),
    [
        ("92급", "INT 32 · 올스탯 4% · 마 5", None, SIZE_BODY),
        (
            "제논 307급",
            "STR 130 · DEX 177 · LUK 130 · 올스탯 7% · 공 5",
            "STR 130 DEX 177 LUK 130 올 7% 공 5",
            SIZE_NOTE,
        ),
    ],
)
def test_long_parts_shrink_step_by_step(monkeypatch, name, parts, shown, size):
    assert _parts(monkeypatch, name, parts) == (shown or parts, size)


def test_what_still_does_not_fit_has_dots(monkeypatch):
    everything = "STR 130 · DEX 177 · INT 130 · LUK 130 · HP 4,200 · 올스탯 7% · 공 150"
    assert _parts(monkeypatch, "", everything)[0].endswith("…")
    with monkeypatch.context() as patch:
        long = Detail(("피격 시 5% 확률로 2초간 아무 피해도 받지 않음",))
        gear = Gear("선택받은 자의 아주 오래된 전설의 영웅 훈장", None, 0, "유니크")
        drawn = _values(_words(patch, _cell(gear, long)))
    [option] = [value for value in drawn if value.startswith("피격 시")]
    first = next(i for i, value in enumerate(drawn) if value.startswith("선택"))
    assert option.endswith("…") and drawn[first + 1].endswith("훈장")


@pytest.mark.parametrize(
    ("line", "head", "number"),
    [
        ("모든 스킬의 MP 소모 아주 많이 -15%", "모든 스킬의 ", " -15%"),
        ("HP 회복 아이템 및 회복 스킬 효율 30%", "HP 회복 아이", " 30%"),
        ("알 수 없는 아주 긴 이름의 새 잠재능력 : +1,200", "알 수 없는 ", " +1,200"),
        ("공격 시 20% 확률로 적의 방어력을 무시 +30%", "공격 시 20% 확률로", "…"),
    ],
)
def test_a_long_option_keeps_its_number(monkeypatch, line, head, number):
    """`확률로` 가 든 문장은 끝의 숫자만으로 뜻이 통하지 않아 앞부터 적는다."""
    boxes = text_boxes(monkeypatch)
    render_item_detail("모자", [_cell(detail=Detail((line,), (line,)))])
    both = [(value, box) for value, box, _ in boxes if value.startswith(head)]
    assert len(both) == 2
    assert all("…" in value and value.endswith(number) for value, _ in both)
    (_, first), (_, second) = both
    assert first[2] < second[0] and second[2] <= (WIDTH - PAD) * 2


@pytest.mark.parametrize("limit", ["", " (최대 300레벨)"])
def test_per_level_options_are_short(monkeypatch, limit):
    """`캐릭터 기준 9레벨 당 STR +1` 의 뜻은 `9레벨당 STR +1` 로 통한다."""
    line = f"캐릭터 기준 9레벨 당 STR +1{limit}"
    drawn = _words(monkeypatch, _cell(detail=Detail((line,))))
    assert "9레벨당 STR +1" in _values(drawn)


def test_an_option_that_fits_is_left_alone(monkeypatch):
    lines = ("보공 40%", "방무 40%", "크뎀 8%", "9레벨당 STR +2", "쿨감 2초")
    detail = Detail(lines[:3], lines[3:])
    assert {*lines} <= {*_values(_words(monkeypatch, _cell(detail=detail)))}


@pytest.mark.parametrize(
    "marks", [{"stale": True}, {"stale": True, "challengers": True}]
)
def test_labels_are_below_the_marks(monkeypatch, marks):
    boxes = text_boxes(monkeypatch)
    render_item_detail("포켓 아이템", [_cell()], **marks)
    box = {value: found for value, found, _ in boxes}
    assert box["에디셔널"][1] > box["지금 값이 아니에요"][3]
