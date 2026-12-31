"""아이템 줄 (#290) — 사람마다 한 줄, 빠진 값, 넘치는 글."""

from __future__ import annotations

from itertools import pairwise

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    GRADE_COLORS,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_HERO,
    SIZE_NAME,
    SIZE_TITLE,
)
from maple_mate.bot.item_compare_card import Gear, Wearer, render_items

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

BEST = Gear(
    "아케인셰이드 투핸드소드",
    None,
    22,
    "레전드리",
    "유니크",
    ("보뎀58%", "공42%"),
    ("1추 보뎀20%", "주흔15%"),
)


def _wearer(gear: Gear | None = BEST, name="단풍이", owner="민지", **kwargs) -> Wearer:
    return Wearer(name, owner, PICTURE, gear, **kwargs)


def _words(monkeypatch, *people: Wearer, slot="무기", **marks) -> list[tuple]:
    drawn = texts(monkeypatch)
    render_items(slot, people, **marks)
    return drawn


def _values(drawn) -> list[str]:
    return [value for value, *_ in drawn]


def test_a_row_says_who_what_and_three_lines(monkeypatch):
    drawn = _words(monkeypatch, _wearer())
    written = {value: (size, color) for value, *_, size, color in drawn}
    assert written["민지"] == (SIZE_NAME, NAME)
    # 이름은 글자를 줄이지 않고 두 줄로 다 적는다(#377)
    assert written["아케인셰이드"] == written["투핸드소드"] == (SIZE_TITLE, MUTED)
    assert written["22성"] == (SIZE_TITLE, NAME)
    assert written["레전드리"] == (SIZE_TITLE, GRADE_COLORS["레전드리"])
    assert written["유니크"] == (SIZE_TITLE, GRADE_COLORS["유니크"])
    assert written["보뎀58% 공42%"] == (SIZE_HERO, NAME)
    assert "1추 보뎀20% · 주흔15%" in written
    assert "단풍이" not in written  # 캐릭터 이름은 시상대 카드에 있다


def test_text_is_big_enough_for_a_phone(monkeypatch):
    drawn = _words(monkeypatch, _wearer(mine=True), _wearer(None))
    assert min(size for *_, size, _ in drawn) >= SIZE_BODY


def test_zero_stars_and_missing_values_are_not_written(monkeypatch):
    plain = Gear("앱솔랩스 케이프", None, 0, "에픽")
    drawn = _words(monkeypatch, _wearer(), _wearer(plain))
    assert [value for value in _values(drawn) if value.endswith("성")] == ["22성"]
    assert _values(drawn)[-2:] == ["에픽", "-"]


def test_no_potential_is_said_in_words(monkeypatch):
    drawn = _words(monkeypatch, _wearer(), _wearer(Gear("앱솔랩스 케이프", None, 15)))
    [color] = [color for value, *_, color in drawn if value == "잠재 없음"]
    assert color == MUTED


@pytest.mark.parametrize("empty", [None, "한벌옷이에요"])
def test_an_empty_slot_has_a_reason(monkeypatch, empty):
    given = {"empty": empty} if empty else {}
    drawn = _words(monkeypatch, _wearer(None, **given))
    assert _values(drawn) == ["무기", "민지", empty or "끼지 않았어요"]


def test_a_special_ring_shows_only_its_level(monkeypatch):
    ring = Gear("리스트레인트 링", None, ring_level=4)
    drawn = _words(monkeypatch, _wearer(ring), slot="반지1")
    assert _values(drawn) == ["반지1", "민지", "리스트레인트 링", "특수 반지 4레벨"]


def test_a_medal_has_its_whole_name_in_the_wide_place(monkeypatch):
    drawn = _words(monkeypatch, _wearer(Gear("칠요의 몬스터파커", None)), slot="훈장")
    assert _values(drawn) == ["훈장", "민지", "칠요의 몬스터파커"]


def test_grades_start_on_the_left_without_stars(monkeypatch):
    emblem = Gear("골드 메이플리프 엠블렘", None, 0, "레전드리", "유니크")
    with monkeypatch.context() as patch:
        starred = _words(patch, _wearer(), _wearer(emblem))
    with monkeypatch.context() as patch:
        without = _words(patch, _wearer(emblem), slot="엠블렘")
    for drawn, left in ((starred, 468), (without, 404)):
        at = {(value, x) for value, x, *_ in drawn}
        for value, x in (("잠재", left), ("레전드리", left), ("에디셔널", left + 108)):
            assert (value, x) in at
            assert len({x for v, x in at if v == value}) == 1


def test_the_marks_are_in_the_title_row_and_labels_step_aside(monkeypatch):
    drawn = _words(monkeypatch, _wearer(), challengers=True)
    at = {value: y for value, _, y, *_ in drawn}
    assert abs(at["챌린저스"] - at["무기"]) < 1 and at["잠재"] == at["무기"]
    with monkeypatch.context() as patch:
        boxes = text_boxes(patch)
        render_items("무기", [_wearer()], stale=True)
    box = {value: found for value, found, _ in boxes}
    assert box["에디셔널"][1] > box["지금 값이 아니에요"][3]


def test_what_does_not_fit_is_cut_from_the_back(monkeypatch):
    wide = Gear(
        "에테르넬 : 나이트헬름",
        None,
        22,
        "레전드리",
        "레전드리",
        ("쿨감 14초", "보뎀100%", "크뎀 100%"),
        ("HP+14,200 공+107", "공10.3 STR13.2작"),
    )
    long = Gear("선택받은 자의 아주 오래된 전설의 영웅 무기", None, 22)
    drawn = _words(
        monkeypatch, _wearer(wide, owner="주말에는메이플하는친구"), _wearer(long)
    )
    written = {value: size for value, *_, size, _ in drawn}
    assert "에테르넬 :" in written and "나이트헬름" in written
    assert "선택받은 자의" in written
    [second] = [value for value in written if value.startswith("아주")]
    assert second.endswith("…")
    assert written["쿨감 14초 보뎀100%"] == SIZE_NAME
    assert "HP+14,200 공+107" in written
    [owner] = [value for value in written if value.startswith("주말에는")]
    assert owner.endswith("…") and written[owner] == SIZE_TITLE


@pytest.mark.parametrize(
    ("name", "lines"),
    [
        ("황혼의 벨트", ["황혼의 벨트"]),
        ("에테르넬 시프슈즈", ["에테르넬", "시프슈즈"]),
        ("붉은 노을빛의 마도서", ["붉은 노을빛의", "마도서"]),
    ],
)
def test_the_item_name_stays_in_the_row(monkeypatch, name, lines):
    boxes = text_boxes(monkeypatch)
    render_items("신발", [_wearer(Gear(name, None, 17, "유니크"), mine=True)])
    box = {value: found for value, found, _ in boxes}
    column = ["민지", *lines]
    for above, below in pairwise(column):
        assert box[above][3] <= box[below][1]
    assert box["민지"][1] >= (60 + 4) * 2 and box[lines[-1]][3] <= (60 + 98 - 4) * 2
    assert all(box[value][2] <= 320 * 2 for value in column)  # 장비 그림의 왼쪽


def test_a_nickname_that_can_not_be_drawn_gives_the_character(monkeypatch):
    assert "단풍이" in _values(_words(monkeypatch, _wearer(owner="🍁🍁")))


def test_the_border_is_the_potential_grade():
    legendary = opened(render_items("무기", [_wearer()]))
    plain = opened(render_items("무기", [_wearer(Gear("검", None, 22))]))
    box = (318, 60, 394, 170)
    assert painted(legendary, GRADE_COLORS["레전드리"], box) is not None
    assert painted(plain, GRADE_COLORS["레전드리"], box) is None
    assert painted(plain, LINE, box) is not None


def test_only_i_am_marked_and_nobody_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    people = [_wearer(owner="서준"), _wearer(mine=True)]
    image = opened(render_items("무기", people))
    at = {value: (x, y) for value, x, y, *_ in drawn}
    assert at[" (나)"][0] > at["민지"][0]
    assert abs(at[" (나)"][1] - at["민지"][1]) < 5
    assert painted(image, ACCENT) is None


@pytest.mark.parametrize("icon", [None, b"", b"<html>", PICTURE[:200]])
def test_a_broken_picture_leaves_the_frame(icon, monkeypatch):
    drawn = texts(monkeypatch)
    person = Wearer("단풍이", "민지", icon, Gear("검", icon, 17, "유니크"))
    image = opened(render_items("무기", [person]))
    assert painted(image, GRADE_COLORS["유니크"], (318, 60, 394, 170)) is not None
    assert "17성" in _values(drawn)


@pytest.mark.parametrize(("count", "height"), [(1, 174), (2, 280), (4, 492), (5, 598)])
def test_rows_keep_their_size_and_four_stay_low(count, height):
    """디스코드는 큰 그림을 줄여 보여 준다. 496 을 넘으면 글자가 작아진다."""
    card = render_items("무기", [_wearer()] * count)
    assert len(card) <= 300_000
    assert opened(card).size == (1560, height * 2)
