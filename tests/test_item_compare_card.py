"""아이템 표 (#118) — 별과 등급의 자리, 빠진 값, 나 표시."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, GRADE_COLORS, LINE, MUTED, NAME, NEUTRAL
from maple_mate.bot.item_compare_card import Gear, Wearer, render_items

from .card_helpers import PICTURE, opened, painted, texts

MAIN = ("무기", "보조무기", "엠블렘")
BEST = Gear(None, 22, "레전드리", "유니크")


def _wearer(*gears: Gear | None, name="단풍이", mine=False) -> Wearer:
    return Wearer(name, PICTURE, gears, mine)


def test_a_cell_has_stars_and_two_grades(monkeypatch):
    drawn = texts(monkeypatch)
    render_items(("무기",), [_wearer(BEST)])
    written = {value: color for value, *_, color in drawn}
    assert written["22성"] == NAME
    assert written["레전드리"] == GRADE_COLORS["레전드리"]
    assert written["유니크"] == GRADE_COLORS["유니크"]


def test_zero_stars_are_not_written(monkeypatch):
    drawn = texts(monkeypatch)
    render_items(MAIN, [_wearer(BEST, Gear(None, 0, "에픽"), Gear(None))])
    assert [value for value, *_ in drawn if value.endswith("성")] == ["22성"]


def test_what_is_not_worn_is_one_dash(monkeypatch):
    drawn = texts(monkeypatch)
    render_items(MAIN, [_wearer(BEST, None, Gear(None))])
    dashes = [color for value, *_, color in drawn if value == "-"]
    assert dashes == [MUTED] * 3  # 끼지 않은 부위에 하나, 등급이 없는 장비에 둘


def test_grade_names_are_written_once_and_level_with_the_grades(monkeypatch):
    drawn = texts(monkeypatch)
    worn = Gear(None, 0, "에픽", "레어")
    render_items(MAIN, [_wearer(worn, worn, worn)])
    at = {value: y for value, _, y, *_ in drawn if value in ("잠재", "에디셔널")}
    grades = [(value, y) for value, _, y, *_ in drawn if value in GRADE_COLORS]
    assert len([v for v, *_ in drawn if v in at]) == 2
    assert grades[:2] == [("에픽", at["잠재"] - 1), ("레어", at["에디셔널"] - 1)]


def test_the_border_is_the_potential_grade():
    legendary = opened(render_items(("무기",), [_wearer(BEST)]))
    plain = opened(render_items(("무기",), [_wearer(Gear(None, 22))]))
    assert painted(legendary, GRADE_COLORS["레전드리"]) is not None
    assert painted(plain, GRADE_COLORS["레전드리"]) is None
    assert painted(plain, LINE) is not None


def test_only_i_am_marked_and_nobody_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    people = [_wearer(BEST, name="핑크빈"), _wearer(BEST, mine=True)]
    image = opened(render_items(("무기",), people))
    [(x, _)] = [(x, y) for value, x, y, *_ in drawn if value == "나"]
    centers = {value: x for value, x, *_ in drawn if value in ("핑크빈", "단풍이")}
    assert x > centers["단풍이"] > centers["핑크빈"]
    assert painted(image, NEUTRAL) is not None
    assert painted(image, ACCENT) is None


@pytest.mark.parametrize("icon", [None, b"", b"<html>", PICTURE[:200]])
def test_a_broken_picture_leaves_the_frame(icon, monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_items(("무기",), [_wearer(Gear(icon, 17, "유니크"))]))
    assert painted(image, GRADE_COLORS["유니크"]) is not None
    assert "17성" in [value for value, *_ in drawn]


def test_four_people_and_three_rows_stay_low():
    """디스코드는 큰 그림을 줄여 보여 준다. 높으면 글자가 작아진다."""
    people = [_wearer(BEST, BEST, BEST)] * 4
    assert opened(render_items(MAIN, people)).size == (1560, 880)
