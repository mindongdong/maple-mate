"""전체 순위 한 쪽과 순위 얼굴 칸 (#97, #296)."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, DARK, NAME, TEXT, TILE, WIDTH, Canvas
from maple_mate.bot.rank_card import RankCell, draw_rank_cell, render_rank_page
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
    draw_rank_cell(Canvas(300, 80), cell, 0, 0, _NARROW)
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
    draw_rank_cell(Canvas(400, 80), cell, 0, 0, width, wide=wide)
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


@pytest.mark.parametrize("wide", [False, True])
@pytest.mark.parametrize(
    ("top", "tries", "shown"),
    [
        (8, 7, "상위 8% · 7번"),
        (42, 128, "42% · 128번"),
        (42, 1000, "42% · 999번+"),
        (100, 128, "상위 99% 초과"),
    ],
)
def test_a_long_luck_drops_words_not_letters(monkeypatch, wide, top, tries, shown):
    """강화 운의 값이 칸을 넘으면 말줄임표 대신 짧은 글을 쓴다."""
    drawn = texts(monkeypatch)
    full, *shorter = luck.cell(Luck(100 - top, tries))
    cell = RankCell(5, "캐릭", "별명", full, shorter=shorter)
    width = 362 if wide else _NARROW
    draw_rank_cell(Canvas(400, 80), cell, 0, 0, width, wide=wide)
    assert [value for value, *_ in drawn if "%" in value] == [shown]


def test_one_digit_of_tries_fits_the_narrow_cell(monkeypatch):
    drawn = texts(monkeypatch)
    full, *shorter = luck.cell(Luck(58, 7))
    cell = RankCell(5, "캐릭", "별명", full, shorter=shorter)
    draw_rank_cell(Canvas(400, 80), cell, 0, 0, _NARROW)
    assert "상위 42% · 7번" in {value for value, *_ in drawn}
