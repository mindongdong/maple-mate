"""전체 순위 한 쪽과 순위 얼굴 칸 (#97, #296)."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    DARK,
    NAME,
    SCALE,
    SIZE_BODY,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.rank_card import RankCell, draw_rank_cells, render_rank_page
from maple_mate.compare.data import Luck
from maple_mate.compare.fields import luck

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

_LONG = "WWMMWWMMWWMM"
_NARROW = (WIDTH - 24 * 2 - 8 * 2) / 3  # 시상대 밑의 한 칸


def _cells(count: int, **kwargs) -> list[RankCell]:
    return [
        RankCell(i + 1, f"캐릭{i + 1}", f"친구{i + 1}", "1억", **kwargs)
        for i in range(count)
    ]


@pytest.mark.parametrize(
    ("count", "left", "height"), [(1, 1, 152), (3, 2, 232), (10, 5, 472)]
)
def test_page_fills_the_left_column_first(monkeypatch, count, left, height):
    drawn = texts(monkeypatch)
    image = opened(render_rank_page("전투력 전체 순위", 13, _cells(count)))
    assert (image.width / 2, image.height / 2) == (780, height)
    names = [(x, y, value) for value, x, y, *_ in drawn if value.startswith("친구")]
    assert [value for *_, value in sorted(names)] == [
        f"친구{i + 1}" for i in range(count)
    ]
    assert sum(x < 390 for x, *_ in names) == left
    assert {"전투력 전체 순위", "13명"} <= {value for value, *_ in drawn}


def test_first_place_paints_only_the_number(monkeypatch):
    drawn = texts(monkeypatch)
    cells = _cells(2)
    cells[0] = RankCell(1, "캐릭1", "친구1", "1억", accent=True, mine=True)
    render_rank_page("레벨 전체 순위", 2, cells)
    colors = {value: fill for value, *_, fill in drawn}
    assert [value for value, fill in colors.items() if fill == ACCENT] == ["1"]
    assert colors["2"] == TEXT and colors["친구1"] == NAME and colors["나"] == DARK


def test_rank_one_is_not_painted_unless_asked():
    """주황은 부르는 쪽이 정한다."""
    assert painted(opened(render_rank_page("순위", 1, _cells(1))), ACCENT) is None


def test_the_list_has_both_names_and_the_narrow_cell_only_the_nickname(monkeypatch):
    drawn = texts(monkeypatch)
    [cell] = _cells(1)
    render_rank_page("순위", 1, [cell])
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["친구1"] == size["1억"] > size["캐릭1"]
    drawn.clear()
    draw_rank_cells(Canvas(300, 80), [cell], [(0, 0)], _NARROW)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["친구1"] > size["1억"] and "캐릭1" not in size


@pytest.mark.parametrize("owner", ["", "🍁", "캐릭"])
def test_one_name_is_written_once(monkeypatch, owner):
    """별명이 없거나, 그릴 수 없거나, 캐릭터 이름과 같다."""
    drawn = texts(monkeypatch)
    render_rank_page("순위", 1, [RankCell(4, "캐릭", owner, "1억")])
    assert [value for value, *_ in drawn].count("캐릭") == 1


@pytest.mark.parametrize("wide", [True, False])
def test_the_longest_words_stay_inside_the_cell(monkeypatch, wide):
    """이름만 줄고 가장 긴 전투력은 잘리지 않는다."""
    boxes = text_boxes(monkeypatch)
    cell = RankCell(100, _LONG, _LONG, "1234억 5678만", tied=True, mine=True)
    width = 362 if wide else _NARROW
    draw_rank_cells(Canvas(400, 80), [cell], [(0, 0)], width, wide=wide)
    at = {value: box for value, box, _ in boxes}
    assert "1234억 5678만" in at
    assert all(4 <= x1 / 2 and x2 / 2 <= width - 6 for x1, _, x2, _ in at.values())
    [shown] = [value for value in at if value.startswith("W")]
    assert shown.endswith("…") and at[shown][2] < at["나"][0]


def test_tied_rank_keeps_the_name_in_place(monkeypatch):
    drawn = texts(monkeypatch)
    plain = RankCell(10, "가", "", "1억")
    tied = RankCell(10, "나무", "", "1억", tied=True)
    render_rank_page("순위", 2, [plain, tied])
    at = {value: x for value, x, *_ in drawn}
    assert "공동" in at and "공동 10위" not in at
    assert at["나무"] - at["가"] == (780 - 48 + 8) / 2


def test_picture_is_optional_and_marks_keep_the_height():
    cells = [
        RankCell(1, "가", "", "1억", PICTURE),
        RankCell(2, "나", "", "1억", b"broken"),
        RankCell(100, "다🍁", "", "1억"),
    ]
    plain = opened(render_rank_page("순위", 3, cells))
    marked = opened(render_rank_page("순위", 3, cells, challengers=True, stale=True))
    assert marked.size == plain.size
    assert painted(marked, TILE, near=3) == painted(plain, TILE, near=3)


@pytest.mark.parametrize(
    ("people", "values"),
    [
        ([(8, 7), (9, 6)], ["상위 8%", "상위 9%"]),
        ([(8, 7), (42, 26)], ["상위 8%", "상위 42%"]),
        ([(8, 7), (42, 128)], ["상위 8%", "상위 42%"]),
        ([(8, 7), (99, 1000)], ["상위 8%", "상위 99%"]),
        ([(0, 999), (100, 128)], ["상위 1% 미만", "상위 99% 초과"]),
    ],
)
def test_luck_is_written_one_way_on_a_card(monkeypatch, people, values):
    """강화 운은 순위와 횟수가 몇이든 단상처럼 `상위 N%` 와 그 아래의 `강화 N번` 이다(#377)."""
    boxes = text_boxes(monkeypatch)
    drawn = texts(monkeypatch)
    got = [Luck(100 - top, tries) for top, tries in people]
    cells = [
        RankCell(rank, "캐릭", f"별명{rank}", luck.label(one), sub=luck.sub(one))
        for rank, one in enumerate(got, 4)
    ]
    spots = [(i * _NARROW, 0) for i in range(len(cells))]
    draw_rank_cells(Canvas(500, 80), cells, spots, _NARROW)
    words = {value: size for value, _, _, size, _ in drawn if "%" in value}
    assert list(words) == values and len(set(words.values())) == 1
    counts = [luck.sub(one) for one in got]
    assert [value for value, *_ in drawn if "강화" in value] == counts
    box = {value: found for value, found, _ in boxes}
    for rank, value, count in zip((4, 5), values, counts, strict=True):
        assert box[f"별명{rank}"][3] <= box[value][1]
        assert box[value][3] <= box[count][1] and box[count][3] <= 72 * SCALE


def _listed(top: int, tries: int, owner: str = "별명", **kwargs) -> RankCell:
    """목록의 강화 운 한 칸."""
    got = Luck(100 - top, tries)
    return RankCell(48, "캐릭", owner, luck.label(got), sub=luck.sub(got), **kwargs)


_EVERY = [(0, 1000), (8, 5), (48, 23), (99, 128), (100, 1000)]


def test_the_list_writes_luck_in_two_lines(monkeypatch):
    """`48% · 23번` 은 23번 중 48% 성공으로 읽힌다. 양 끝의 값에도 횟수가 있다(#357)."""
    boxes = text_boxes(monkeypatch)
    drawn = texts(monkeypatch)
    render_rank_page("순위", 20, [_listed(top, tries) for top, tries in _EVERY])
    values = ["상위 1% 미만", "상위 8%", "상위 48%", "상위 99%", "상위 99% 초과"]
    counts = ["강화 999번+", "강화 5번", "강화 23번", "강화 128번", "강화 999번+"]
    assert [value for value, *_ in drawn if "%" in value] == values
    assert [value for value, *_ in drawn if "강화" in value] == counts
    size = {value: size for value, _, _, size, _ in drawn}
    assert len({size[value] for value in values}) == 1
    assert {size[count] for count in counts} == {size["캐릭"]}
    assert size["캐릭"] < size["상위 8%"]
    fill = {value: fill for value, *_, fill in drawn}
    assert (fill["상위 8%"], fill["강화 5번"]) == (NAME, fill["캐릭"])
    at = [(value, box) for value, box, _ in boxes if "%" in value or "강화" in value]
    for (_, above), (_, below) in zip(at[::2], at[1::2], strict=True):
        assert above[3] < below[1]  # 위아래로 겹치지 않는다


@pytest.mark.parametrize(("top", "tries"), [*_EVERY, (48, 5)])
def test_two_lines_leave_the_name_as_much_room(monkeypatch, top, tries):
    """한 줄로 쓸 때의 `48% · 5번` 보다 별명의 자리가 줄지 않는다."""
    drawn = texts(monkeypatch)
    c = Canvas(400, 80)
    got = Luck(100 - top, tries)
    value = luck.label(got)
    if 0 < top < 100:
        count = luck.sub(got).removeprefix("강화 ")
        value = f"{value.removeprefix('상위 ')} · {count}"
    before = c.width(value, SIZE_BODY, True)
    owner = "가"
    while c.width(owner + "가", SIZE_BODY, True) <= 362 - 12 - 102 - 12 - before:
        owner += "가"
    draw_rank_cells(c, [_listed(top, tries, owner)], [(0, 0)], 362, wide=True)
    assert owner in [name for name, *_ in drawn]


@pytest.mark.parametrize("wide", [False, True])
def test_one_long_value_shrinks_them_all(monkeypatch, wide):
    drawn = texts(monkeypatch)
    cells = [
        RankCell(4 + i, "캐릭", "별명", value)
        for i, value in enumerate(("1억", "1234억 5678만"))
    ]
    spots = [(0, 0), (400, 0)]
    width = 362 if wide else _NARROW
    draw_rank_cells(Canvas(800, 80), cells, spots, width, wide=wide)
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["1억"] == size["1234억 5678만"]
