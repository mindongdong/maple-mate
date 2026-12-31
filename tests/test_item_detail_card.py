"""아이템 자세히 카드 (#291) — 두 칸, 빠진 값, 넘치는 글."""

from __future__ import annotations

from itertools import pairwise

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    GRADE_COLORS,
    LINE,
    MUTED,
    NAME,
    SCALE,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
    TEXT,
)
from maple_mate.bot.item_compare_card import Gear, Wearer
from maple_mate.bot.item_detail_card import render_item_detail
from maple_mate.character.item_summary import Detail, Note

from .card_helpers import opened, painted, text_boxes, texts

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
    assert written["지우"] == written["22성"] == (SIZE_NAME, NAME)
    assert written["에테르넬"] == written["나이트헬름"] == (SIZE_TITLE, MUTED)
    assert written["레전드리"] == (SIZE_TITLE, GRADE_COLORS["레전드리"])
    assert written["유니크"] == (SIZE_TITLE, GRADE_COLORS["유니크"])
    # 좋은 옵션과 나쁜 옵션을 색으로 가르지 않는다
    for line in (*FULL.potential, *FULL.additional):
        assert written[line] == (SIZE_TITLE, TEXT)
    assert written["164급"] == written["12작"] == (SIZE_TITLE, NAME)
    assert written["STR 84 · 올스탯 6% · 공 5"] == (SIZE_TITLE, TEXT)


@pytest.mark.parametrize(("count", "height"), [(1, 280), (2, 496)])
@pytest.mark.parametrize("challengers", [False, True])
def test_two_cells_stay_low(count, height, challengers):
    """디스코드는 높이가 496 을 넘는 그림의 글자를 더 줄인다."""
    card = render_item_detail("모자", [_cell()] * count, challengers=challengers)
    assert opened(card).size == (1560, height * 2)
    assert len(card) <= 300_000


def test_text_is_big_enough_and_only_i_am_marked(monkeypatch):
    drawn = _words(monkeypatch, _cell(), _cell(owner="민지", mine=True))
    assert min(size for *_, size, _ in drawn) >= SIZE_BODY
    at = {value: (x, y) for value, x, y, *_ in drawn}
    assert _values(drawn).count(" (나)") == 1 and at[" (나)"][0] > at["민지"][0]
    assert at["민지"][1] > at["지우"][1]


def test_nobody_is_orange():
    image = opened(render_item_detail("모자", [_cell(), _cell(mine=True)]))
    assert painted(image, ACCENT) is None


def test_missing_parts_are_left_out(monkeypatch):
    """잠재가 없으면 `없음`, 추옵이나 작이 없으면 그 줄을 뺀다. 둘 다 없으면 선도 없다."""
    plain = Gear("실버블라썸 링", None, 15)
    scrolled = Detail(scroll=Note("3작", "모두 주흔 30%"))
    with monkeypatch.context() as patch:
        drawn = _values(_words(patch, _cell(plain, scrolled), slot="반지1"))
    assert drawn.count("없음") == 2
    assert "작" in drawn and "추옵" not in drawn
    box = (248, 188, 764, 193)
    for detail, lined in ((scrolled, True), (Detail(), False)):
        image = opened(render_item_detail("반지1", [_cell(plain, detail)]))
        assert (painted(image, LINE, box) is not None) is lined


def test_a_job_we_do_not_know_has_parts_without_a_name(monkeypatch):
    detail = Detail(FULL.potential, FULL.additional, Note("", "STR 30"))
    drawn = _words(monkeypatch, _cell(detail=detail))
    at = {value: x for value, x, *_ in drawn}
    assert at["STR 30"] == 296 and {*FULL.potential, *FULL.additional} <= at.keys()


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
    assert [size for value, *_, size, _ in drawn if "레벨" in value] == [SIZE_HERO]


def _parts(monkeypatch, name: str, parts: str) -> tuple[str, int]:
    detail = Detail(FULL.potential, FULL.additional, Note(name, parts))
    drawn = _words(monkeypatch, _cell(detail=detail))
    value, *_, size, _ = drawn[-1]
    return value, size


@pytest.mark.parametrize(
    ("name", "parts", "shown", "size"),
    [
        ("92급", "INT 32 · 올스탯 4% · 마 5", "INT 32 · 올스탯 4% · 마 5", SIZE_TITLE),
        (
            "1추",
            "공 182 · 보공 14% · 데미지 6% · 올스탯 6%",
            "공 182 · 보공 14% · 데미지 6% · 올스탯 6%",
            SIZE_BODY,
        ),
        (
            "제논 307급",
            "STR 30 · DEX 77 · LUK 30 · 올스탯 7% · 공 5",
            "STR 30 DEX 77 LUK 30 올 7% 공 5",
            SIZE_BODY,
        ),
    ],
)
def test_long_parts_shrink_step_by_step(monkeypatch, name, parts, shown, size):
    assert _parts(monkeypatch, name, parts) == (shown, size)


def test_what_still_does_not_fit_has_dots(monkeypatch):
    everything = "STR 130 · DEX 177 · INT 130 · LUK 130 · HP 4,200 · 올스탯 7% · 공 150"
    assert _parts(monkeypatch, "", everything)[0].endswith("…")
    with monkeypatch.context() as patch:
        long = Detail(
            ("발동 조건과 효과를 두 줄에도 다 적을 수 없는 아주아주 긴 잠재능력",)
        )
        gear = Gear("선택받은 자의 아주 오래된 전설의 영웅 훈장", None, 0, "유니크")
        drawn = _values(_words(patch, _cell(gear, long)))
    assert [value for value in drawn if value.startswith("발동")][0].endswith("…")
    [second] = [value for value in drawn if value.startswith("오래된")]
    assert second.endswith("…")


RECOVERY = "HP 회복 아이템 및 회복 스킬 효율 30%"


@pytest.mark.parametrize(
    ("line", "shown"),
    [
        (RECOVERY, ["HP 회복 아이템 및", "회복 스킬 효율 30%"]),
        ("공격 시 20% 확률로 240의 HP 회복", ["공격 시 20% 확률로", "240의 HP 회복"]),
        ("피격 시 5% 확률로 2초간 무적", ["피격 시 5% 확률로", "2초간 무적"]),
        ("모든 스킬의 MP 소모 -15%", ["모든 스킬의 MP 소모 -15%"]),
    ],
)
@pytest.mark.parametrize("place", [0, 1, 2])
def test_a_long_option_is_whole(monkeypatch, line, shown, place):
    """긴 옵션은 `size-body` 로 줄이고, 그래도 넘치면 두 줄로 다 적는다(#377)."""
    others = ["STR 12%", "DEX 9%"]
    lines = (*others[:place], line, *others[place:])
    boxes = text_boxes(monkeypatch)
    drawn = texts(monkeypatch)
    detail = Detail(lines, lines, FULL.flame, FULL.scroll)
    render_item_detail("모자", [_cell(detail=detail)])
    size = {value: size for value, _, _, size, _ in drawn}
    assert not [value for value in size if "…" in value]
    assert {size[value] for value in shown} == {SIZE_BODY}
    assert size["STR 12%"] == size["DEX 9%"] == SIZE_TITLE
    wanted = [*others[:place], *shown, *others[place:]]
    values = [value for value, *_ in drawn]
    start = values.index("레전드리") + 1
    assert values[start : start + len(wanted)] == wanted
    box = {value: found for value, found, _ in boxes}
    for above, below in pairwise(["레전드리", *wanted, "164급", "12작"]):
        assert box[above][3] <= box[below][1]
    assert box["12작"][3] < (56 + 208) * SCALE
    assert all(box[value][2] - box[value][0] <= 240 * SCALE for value in shown)


def test_two_long_options_need_the_place_of_the_notes(monkeypatch):
    """추옵과 작이 있으면 두 줄로 쓸 자리가 하나뿐이다. 둘째부터는 숫자를 남기고 줄인다."""
    lines = (RECOVERY, RECOVERY, "INT 6%")
    with monkeypatch.context() as patch:
        whole = _values(_words(patch, _cell(detail=Detail(lines))))
    assert whole.count("HP 회복 아이템 및") == whole.count("회복 스킬 효율 30%") == 2
    crowded = Detail(lines, (), FULL.flame, FULL.scroll)
    with monkeypatch.context() as patch:
        drawn = _values(_words(patch, _cell(detail=crowded)))
    assert drawn.count("HP 회복 아이템 및") == 1
    [short] = [value for value in drawn if "…" in value]
    assert short.startswith("HP 회복 아이") and short.endswith("… 30%")


@pytest.mark.parametrize(
    ("line", "head", "tail"),
    [
        (f"{'아주긴이름의새로운잠재능력' * 2} +1,200", "아주긴이름", "… +1,200"),
        (f"공격 시 20% 확률로 {'아주긴이름의효과' * 3} +30%", "공격 시 20%", "…"),
    ],
)
def test_an_option_too_long_for_two_lines_keeps_its_number(
    monkeypatch, line, head, tail
):
    """`확률로` 가 든 문장은 끝의 숫자만으로 뜻이 통하지 않아 앞부터 적는다."""
    boxes = text_boxes(monkeypatch)
    render_item_detail("모자", [_cell(detail=Detail((line,), (line,)))])
    both = [(value, box) for value, box, _ in boxes if value.startswith(head)]
    assert len(both) == 2
    for value, (left, _, right, _) in both:
        assert value.endswith(tail)
        assert right - left <= 240 * SCALE


def test_an_option_that_fits_is_left_alone(monkeypatch):
    lines = ("보공 40%", "방무 40%", "크뎀 8%", "9레벨당 STR 2", "쿨감 2초")
    detail = Detail(lines[:3], lines[3:])
    assert {*lines} <= {*_values(_words(monkeypatch, _cell(detail=detail)))}


@pytest.mark.parametrize(
    "marks", [{"stale": True}, {"stale": True, "challengers": True}]
)
def test_labels_step_aside_for_the_marks(monkeypatch, marks):
    boxes = text_boxes(monkeypatch)
    render_item_detail("포켓 아이템", [_cell()], **marks)
    box = {value: found for value, found, _ in boxes}
    assert box["에디셔널"][1] > box["지금 값이 아니에요"][3]
