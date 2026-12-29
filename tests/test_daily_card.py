"""일일 소식 카드 (#126) — 인원에 따른 모양, 순서, 주황, 긴 이름."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, BADGE_ROW, NAME, TEXT
from maple_mate.bot.daily_card import MAX_STARS, Star, render_daily

from .card_helpers import PICTURE, opened, painted, texts

_LONG = "W" * 32
_FULL = ("Lv.300", "전투력 10억", "유니온 12,000")


def _stars(count: int, feats=("Lv.288",)) -> list[Star]:
    return [Star(f"친구{i}", feats, PICTURE) for i in range(count)]


def test_one_person_is_the_only_one_in_orange(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_daily([Star("민지", _FULL, PICTURE)]))
    assert image.size == (1560, 472)
    assert [(text, color) for text, *_, color in drawn] == [
        ("Lv.300 · 전투력 10억 · 유니온 12,000 달성!", ACCENT),
        ("민지", NAME),
    ]


@pytest.mark.parametrize("count", [2, 3, 4, MAX_STARS])
def test_nobody_is_orange_when_everyone_is_celebrated(monkeypatch, count):
    drawn = texts(monkeypatch)
    image = opened(render_daily(_stars(count)))
    assert painted(image, ACCENT) is None
    assert {color for *_, color in drawn} == {NAME, TEXT}
    assert [text for text, *_ in drawn if text.startswith("친구")] == [
        f"친구{i}" for i in range(count)
    ]


def test_two_or_three_stand_side_by_side_with_one_feat_a_line(monkeypatch):
    drawn = texts(monkeypatch)
    render_daily([Star("민지", _FULL, PICTURE), Star("하늘", ("Lv.286",), None)])
    lines = [(text, x) for text, x, *_ in drawn]
    assert lines == [
        ("민지", 234),
        *((feat, 234) for feat in _FULL),
        ("하늘", 546),
        ("Lv.286", 546),
    ]


def test_four_or_more_are_rows_from_top_to_bottom(monkeypatch):
    drawn = texts(monkeypatch)
    render_daily(_stars(4, _FULL))
    joined = [y for text, _, y, *_ in drawn if text == " · ".join(_FULL)]
    assert len(joined) == 4 and joined == sorted(joined)


@pytest.mark.parametrize("count", [1, 2, 3, 4, MAX_STARS])
def test_badge_adds_a_row_at_the_bottom(count):
    plain, marked = (
        opened(render_daily(_stars(count), badge=badge)).height / 2
        for badge in (None, "챌린저스")
    )
    # 얼굴 줄은 아래 여백이 표시 위의 여백으로 바뀐다
    assert marked - plain == BADGE_ROW - (8 if count > 3 else 0)


@pytest.mark.parametrize("count", [1, 3, 4])
def test_long_names_are_cut_and_emoji_names_use_the_character(monkeypatch, count):
    drawn = texts(monkeypatch)
    stars = [Star(_LONG, _FULL, None), *_stars(count - 1)]
    stars[-1] = Star("🔥🔥", _FULL, None, "단풍이") if count > 1 else stars[-1]
    render_daily(stars)
    written = [text for text, *_ in drawn]
    assert any(text.startswith("WW") and text.endswith("…") for text in written)
    assert count == 1 or "단풍이" in written
