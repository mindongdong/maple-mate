"""아이템 줄 (#290) — 사람마다 한 줄, 빠진 값, 넘치는 글."""

from __future__ import annotations

from dataclasses import replace

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    GRADE_COLORS,
    MUTED,
    NAME,
    PAD,
    SIZE_NAME,
    SIZE_NOTE,
    SIZE_VALUE,
    WIDTH,
)
from maple_mate.bot.item_brag_card import render_brag
from maple_mate.bot.item_compare_card import Gear, Wearer, render_items

from .card_helpers import PICTURE, colors, opened, text_boxes, texts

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
    [item] = [value for value in written if value.startswith("아케인")]
    assert item.endswith("…") and written[item] == (SIZE_NOTE, MUTED)
    assert written["레전드리"][1] == GRADE_COLORS["레전드리"]
    assert written["유니크"][1] == GRADE_COLORS["유니크"]
    assert written["보뎀58%"] == written["공42%"] == (SIZE_VALUE, NAME)
    assert {"★ 22", "에디셔널", "1추 보뎀20% · 주흔15%"} <= set(written)
    assert "단풍이" not in written  # 캐릭터 이름은 시상대 카드에 있다


def test_item_names_never_shrink(monkeypatch):
    """길면 글자를 줄이지 않고 말줄임표로 끊는다. 한 카드의 아이템 이름은 크기가 같다."""
    names = ("검", "앱솔랩스 케이프", "아케인셰이드 투핸드소드와 아주 긴 이름")
    drawn = _words(monkeypatch, *(_wearer(Gear(name, None, 22)) for name in names))
    starts = ("검", "앱솔", "아케인")
    sizes = [size for value, *_, size, _ in drawn if value.startswith(starts)]
    assert sizes == [SIZE_NOTE] * 3


def test_zero_stars_and_missing_values_are_not_written(monkeypatch):
    plain = Gear("앱솔랩스 케이프", None, 0, "에픽")
    drawn = _words(monkeypatch, _wearer(), _wearer(plain))
    assert [value for value in _values(drawn) if "★" in value] == ["★ 22"]
    assert _values(drawn)[-5:] == ["에픽", "에디셔널", "-", "민지", "앱솔랩스 케이프"]


def test_no_potential_is_said_in_words(monkeypatch):
    drawn = _words(monkeypatch, _wearer(), _wearer(Gear("앱솔랩스 케이프", None, 15)))
    [color] = [color for value, *_, color in drawn if value == "잠재 없음"]
    assert color == MUTED


@pytest.mark.parametrize("empty", [None, "한벌옷이에요"])
def test_an_empty_slot_has_a_reason(monkeypatch, empty):
    given = {"empty": empty} if empty else {}
    drawn = _words(monkeypatch, _wearer(None, **given))
    assert _values(drawn) == ["무기", empty or "끼지 않았어요", "민지"]


def test_a_special_ring_shows_only_its_level(monkeypatch):
    ring = Gear("리스트레인트 링", None, ring_level=4)
    drawn = _words(monkeypatch, _wearer(ring), slot="반지1")
    assert _values(drawn) == ["반지1", "특수 반지 4레벨", "민지", "리스트레인트 링"]


def test_a_medal_has_its_whole_name_in_the_wide_place(monkeypatch):
    drawn = _words(monkeypatch, _wearer(Gear("칠요의 몬스터파커", None)), slot="훈장")
    assert _values(drawn) == ["훈장", "칠요의 몬스터파커", "민지"]


def test_the_additional_grade_is_labelled(monkeypatch):
    """등급 둘이 나란해 어느 것이 에디셔널인지 적는다(#354)."""
    emblem = Gear("골드 메이플리프 엠블렘", None, 0, "레전드리", "유니크")
    drawn = _words(monkeypatch, _wearer(emblem), slot="엠블렘")
    x = {value: x for value, x, *_ in drawn}
    assert x["레전드리"] < x["에디셔널"] < x["유니크"]


def test_the_marks_are_in_the_title_row(monkeypatch):
    drawn = _words(monkeypatch, _wearer(), challengers=True, stale=True)
    at = {value: y for value, _, y, *_ in drawn}
    assert abs(at["챌린저스"] - at["무기"]) < 1
    assert abs(at["지금 값이 아니에요"] - at["무기"]) < 1


def test_what_does_not_fit_is_cut_from_the_back(monkeypatch):
    wide = Gear(
        "에테르넬 : 나이트헬름",
        None,
        22,
        "레전드리",
        "레전드리",
        ("쿨감 14초", "보뎀100%", "크뎀 100%", "방무100%"),
        ("HP+14,200 공+107", "공10.3 STR13.2작"),
    )
    boxes = text_boxes(monkeypatch)
    drawn = _words(monkeypatch, _wearer(wide, owner="주말에는메이플하는친구"))
    written = {value: size for value, *_, size, _ in drawn}
    assert written["보뎀100%"] == SIZE_VALUE and "방무100%" not in written
    [owner] = [value for value in written if value.startswith("주말에는")]
    assert owner.endswith("…") and written[owner] == SIZE_NAME
    assert all(box[2] <= (WIDTH - PAD) * 2 for _, box, _ in boxes)


HAT = replace(BEST, total=("쿨감 3초", "올스탯 23%"), flat=("9레벨당 STR 1",))
WIDE = ("보뎀58%", "공36%", "올스탯 6%")


def _small(drawn) -> list[str]:
    """잠재 합의 줄에 작게 적은 글."""
    [y] = {y for _, _, y, size, _ in drawn if size == SIZE_VALUE}
    return [value for value, _, at, size, _ in drawn if at == y and size == SIZE_NOTE]


@pytest.mark.parametrize("card", ["row", "brag"])
def test_flat_values_are_small_behind_the_sum(monkeypatch, card):
    drawn = texts(monkeypatch)
    person = _wearer(HAT)
    _ = render_brag(person) if card == "brag" else render_items("모자", [person])
    x = {value: x for value, x, *_ in drawn}
    assert x["쿨감 3초"] < x["올스탯 23%"] < x["+9레벨당 STR 1"]
    assert _small(drawn) == ["+9레벨당 STR 1"]


@pytest.mark.parametrize(
    ("total", "flat", "groups", "small"),
    [
        # 뒤의 값부터 빼고 더 있다고 적는다
        (HAT.total, ("공 12", "9레벨당 STR 1"), 2, "+공 12 …"),
        (("보뎀58%", "공36%", "STR 6%"), ("9레벨당 STR 1",), 3, "+고정값"),
        (WIDE, ("공 12", "9레벨당 STR 1"), 3, "+…"),
        # 묶음이 칸을 채우면 마지막 묶음이 비켜 준다
        (
            ("쿨감 14초", "보뎀100%", "크뎀 100%"),
            ("공 12", "STR 9"),
            2,
            "+공 12 · STR 9",
        ),
    ],
)
def test_flat_values_always_leave_a_mark(monkeypatch, total, flat, groups, small):
    boxes = text_boxes(monkeypatch)
    drawn = _words(monkeypatch, _wearer(replace(BEST, total=total, flat=flat)))
    shown = [value for value, _, _, size, _ in drawn if size == SIZE_VALUE]
    assert (shown, _small(drawn)) == (list(total[:groups]), [small])
    assert all(box[2] <= (WIDTH - PAD) * 2 for _, box, _ in boxes)


@pytest.mark.parametrize("card", ["row", "brag"])
def test_a_converted_sum_is_one_group(monkeypatch, card):
    """`급` 까지 한 묶음이고 뒤에 고정값이 없다 (#403)."""
    gear = replace(HAT, total=("쿨감 3초", "STR 29%급"), flat=())
    drawn = texts(monkeypatch)
    person = _wearer(gear)
    _ = render_brag(person) if card == "brag" else render_items("모자", [person])
    assert "STR 29%급" in _values(drawn) and _small(drawn) == []


@pytest.mark.parametrize("card", ["row", "brag"])
def test_the_widest_weapon_keeps_the_converted_sum(monkeypatch, card):
    total = ("보뎀100%", "공36%", "STR 24%급")
    gear = replace(HAT, total=total, flat=())
    drawn = texts(monkeypatch)
    person = _wearer(gear)
    _ = render_brag(person) if card == "brag" else render_items("무기", [person])
    assert set(total) <= set(_values(drawn))


def test_flat_values_alone_have_their_line(monkeypatch):
    alone = replace(BEST, total=(), flat=("STR 12",))
    at = {value: (x, y) for value, x, y, *_ in _words(monkeypatch, _wearer(alone))}
    line = at["+STR 12"]
    assert line[0] == at["★ 22"][0]
    assert at["★ 22"][1] < line[1] < at["1추 보뎀20% · 주흔15%"][1]


def test_a_nickname_that_can_not_be_drawn_gives_the_character(monkeypatch):
    assert "단풍이" in _values(_words(monkeypatch, _wearer(owner="🍁🍁")))


def test_nobody_is_marked_or_orange(monkeypatch):
    drawn = _words(monkeypatch, _wearer(owner="서준"), _wearer())
    assert not any("나)" in value for value in _values(drawn))
    assert not any(colors(fill) & set(ACCENT) for *_, fill in drawn)


@pytest.mark.parametrize("icon", [None, b"", b"<html>", PICTURE[:200]])
def test_a_broken_picture_leaves_the_frame(icon, monkeypatch):
    drawn = texts(monkeypatch)
    person = Wearer("단풍이", "민지", icon, Gear("검", icon, 17, "유니크"))
    render_items("무기", [person])
    assert "★ 17" in _values(drawn)


def test_every_row_has_the_same_height():
    """디스코드는 큰 그림을 줄여 보여 준다. 네 명까지는 글자가 작아지지 않는 높이다."""
    cards = [render_items("무기", [_wearer()] * count) for count in range(1, 6)]
    heights = [opened(card).height / 2 for card in cards]
    [row] = {b - a for a, b in zip(heights, heights[1:], strict=False)}
    assert row < 120 and heights[3] < 550
    assert all(len(card) <= 300_000 for card in cards)
