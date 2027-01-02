"""전체 순위 한 쪽과 순위 얼굴 칸 (#97, #296)."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, PAD, WIDTH, Canvas
from maple_mate.bot.rank_card import (
    RankCell,
    cell_row,
    draw_rank_cells,
    render_rank_page,
)
from maple_mate.compare.data import Luck
from maple_mate.compare.fields import luck

from .card_helpers import PICTURE, opened, text_boxes, texts, tinted

_LONG = "WWMMWWMMWWMM"
_NARROW = (WIDTH - PAD * 2) / 3  # 시상대 밑의 한 칸


def _cells(count: int) -> list[RankCell]:
    return [
        RankCell(i + 1, f"캐릭{i + 1}", f"친구{i + 1}", "1억") for i in range(count)
    ]


@pytest.mark.parametrize(("count", "left"), [(1, 1), (3, 2), (10, 5)])
def test_page_fills_the_left_column_first(monkeypatch, count, left):
    drawn = texts(monkeypatch)
    image = opened(render_rank_page("전투력 전체 순위", 13, _cells(count)))
    assert image.width == 1560
    names = [(x, y, value) for value, x, y, *_ in drawn if value.startswith("친구")]
    assert [value for *_, value in sorted(names)] == [
        f"친구{i + 1}" for i in range(count)
    ]
    assert sum(x < 390 for x, *_ in names) == left
    assert {"전투력 전체 순위", "13명"} <= {value for value, *_ in drawn}


def test_the_first_three_have_medals_and_the_rest_a_number(monkeypatch):
    drawn, medals = texts(monkeypatch), []
    monkeypatch.setattr(
        Canvas, "medal", lambda self, x, y, r, rank: medals.append(rank)
    )
    render_rank_page("레벨 전체 순위", 5, _cells(5))
    assert medals == [1, 2, 3]
    words = [value for value, *_ in drawn]
    assert "4" in words and "5" in words and "3" not in words
    assert not any(tinted(fill, ACCENT) for *_, fill in drawn)


def test_the_list_has_both_names_and_the_narrow_cell_only_the_nickname(monkeypatch):
    drawn = texts(monkeypatch)
    [cell] = _cells(1)
    render_rank_page("순위", 1, [cell])
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["1억"] >= size["친구1"] > size["캐릭1"]
    drawn.clear()
    draw_rank_cells(Canvas(300, 80), [cell], [(0, 30)], _NARROW)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["친구1"] > size["1억"] and "캐릭1" not in size


@pytest.mark.parametrize("owner", ["", "🍁", "캐릭"])
def test_one_name_is_written_once(monkeypatch, owner):
    """별명이 없거나, 그릴 수 없거나, 캐릭터 이름과 같다."""
    drawn = texts(monkeypatch)
    render_rank_page("순위", 1, [RankCell(4, "캐릭", owner, "1억")])
    assert [value for value, *_ in drawn].count("캐릭") == 1


def test_the_longest_words_stay_inside_the_cell(monkeypatch):
    """이름만 줄고 가장 긴 전투력은 잘리지 않는다."""
    boxes = text_boxes(monkeypatch)
    cell = RankCell(100, _LONG, _LONG * 3, "1234억 5678만")
    draw_rank_cells(Canvas(400, 80), [cell], [(0, 30)], _NARROW)
    assert all(0 <= x1 / 2 and x2 / 2 <= _NARROW for _, (x1, _, x2, _), _ in boxes)
    boxes.clear()
    render_rank_page("순위", 10, [cell] * 10)
    assert all(24 <= x1 / 2 and x2 / 2 <= 780 - PAD for _, (x1, _, x2, _), _ in boxes)
    shown = {value for value, *_ in boxes if value.startswith("W")}
    assert all(value.endswith("…") and len(value) > 3 for value in shown)


def test_picture_is_optional_and_marks_keep_the_height():
    cells = [
        RankCell(1, "가", "", "1억", PICTURE),
        RankCell(2, "나", "", "1억", b"broken"),
        RankCell(100, "다🍁", "", "1억"),
    ]
    plain = opened(render_rank_page("순위", 3, cells))
    marked = opened(render_rank_page("순위", 3, cells, challengers=True, stale=True))
    assert marked.size == plain.size


@pytest.mark.parametrize(
    ("people", "values"),
    [
        ([(8, 7), (9, 6)], ["상위 8%", "상위 9%"]),
        ([(8, 7), (42, 128)], ["상위 8%", "상위 42%"]),
        ([(8, 7), (99, 1000)], ["상위 8%", "상위 99%"]),
        ([(0, 999), (100, 128)], ["상위 1% 미만", "상위 99% 초과"]),
    ],
)
def test_luck_is_written_one_way_on_a_card(monkeypatch, people, values):
    """강화 운은 순위와 횟수가 몇이든 `상위 N%` 와 그 아래의 횟수다(#377)."""
    boxes, drawn = text_boxes(monkeypatch), texts(monkeypatch)
    got = [Luck(100 - top, tries, tries) for top, tries in people]
    cells = [
        RankCell(rank, "캐릭", f"별명{rank}", luck.label(one), sub=luck.cell(one))
        for rank, one in enumerate(got, 4)
    ]
    high = cell_row(cells)
    spots = [(i * _NARROW, high / 2) for i in range(len(cells))]
    draw_rank_cells(Canvas(500, high), cells, spots, _NARROW)
    at = {value: y for value, _, y, *_ in drawn}
    box = {value: found for value, found, _ in boxes}
    for i, (value, one) in enumerate(zip(values, got, strict=True)):
        count = luck.cell(one)
        assert at[f"별명{i + 4}"] + 18 <= at[value] <= at[count] - 18
        assert box[count][3] <= high * 2 and box[count][2] <= (i + 1) * _NARROW * 2


def _listed(top: int, tries: int, owner: str = "별명", **kwargs) -> RankCell:
    """목록의 강화 운 한 칸."""
    got = Luck(100 - top, tries, tries // 2)
    return RankCell(48, "캐릭", owner, luck.label(got), sub=luck.listed(got), **kwargs)


_EVERY = [(0, 20000), (8, 30), (48, 53), (99, 1128), (100, 20000)]


def test_the_list_writes_luck_in_two_lines(monkeypatch):
    """`48% · 23번` 은 23번 중 48% 성공으로 읽힌다. 양 끝의 값에도 횟수가 있다(#357)."""
    boxes = text_boxes(monkeypatch)
    drawn = texts(monkeypatch)
    render_rank_page("순위", 20, [_listed(top, tries) for top, tries in _EVERY])
    values = ["상위 1% 미만", "상위 8%", "상위 48%", "상위 99%", "상위 99% 초과"]
    counts = [
        "999+번 중 999+번 성공",
        "30번 중 15번 성공",
        "53번 중 26번 성공",
        "999+번 중 564번 성공",
        "999+번 중 999+번 성공",
    ]
    assert [value for value, *_ in drawn if "%" in value] == values
    assert [value for value, *_ in drawn if "성공" in value] == counts
    size = {value: size for value, _, _, size, _ in drawn}
    assert len({size[value] for value in values}) == 1
    assert {size[count] for count in counts} == {size["캐릭"]}
    at = {value: y for value, _, y, *_ in drawn}
    assert at["상위 48%"] < at["53번 중 26번 성공"]
    # 횟수가 길어도 별명이 두 글자는 넘게 남는다
    names = [value for value, *_ in boxes if value.startswith("별명")]
    assert names == ["별명"] * 5


def test_one_long_value_shrinks_them_all(monkeypatch):
    drawn = texts(monkeypatch)
    cells = [
        RankCell(4 + i, "캐릭", "별명", value)
        for i, value in enumerate(("1억", "1234억 5678만"))
    ]
    render_rank_page("순위", 2, cells)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["1억"] == size["1234억 5678만"]
