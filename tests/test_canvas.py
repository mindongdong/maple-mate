"""그림에 넣는 글 (#121) — 그릴 수 없는 글자를 빼고 칸에 맞춘다."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import LONGEST, SIZE_BODY, Canvas

# 그려지는 것이 없는 글자(앞의 셋)와 글꼴에 없는 글자
_INVISIBLE = ["\u3164\u3164", "\u115f\u1160", "\x01\x02", "\u200b\u2060"]


@pytest.mark.parametrize("name", _INVISIBLE)
def test_invisible_name_is_empty(name):
    canvas = Canvas(1, 1)
    assert canvas.printable(name) == ""
    assert canvas.fit(name, SIZE_BODY, True, 100) == ""


@pytest.mark.parametrize(
    ("name", "shown"),
    [
        ("가\u3164나", "가 나"),
        ("가\n나", "가 나"),
        ("가" + "\u0301" * 9 + "나", "가나"),
        ("🔥서준🔥 K", "서준 K"),
    ],
)
def test_odd_letters_leave_one_line(name, shown):
    canvas = Canvas(1, 1)
    assert canvas.printable(name) == shown
    assert canvas.fit(name, SIZE_BODY, True, 100) == shown


@pytest.mark.parametrize("name", ["단풍이", "WWMM12", "ㅋㅋㅎㅏ", "서준 (부캐)"])
def test_ordinary_name_is_unchanged(name):
    canvas = Canvas(1, 1)
    assert canvas.printable(name) == name
    assert canvas.fit(name, SIZE_BODY, True, 200) == name


def test_long_name_is_cut_to_the_width():
    canvas = Canvas(1, 1)
    shown = canvas.fit("WWMMWWMMWWMM", SIZE_BODY, True, 100)
    assert shown.startswith("WW") and shown.endswith("…")
    assert canvas.width(shown, SIZE_BODY, True) <= 100


def test_a_very_long_name_does_not_hold_the_card():
    canvas = Canvas(1, 1)
    assert len(canvas.printable("가" * 3000)) == LONGEST
    assert canvas.fit("가" * 3000, SIZE_BODY, True, 100).endswith("…")
