"""스케줄러 홈 카드 (#181) — 줄 배치, 막대, 주황, 예산. 시안은 docs/mockups/dm-scheduler/home.png."""

from __future__ import annotations

from datetime import date

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    LINE,
    NAME,
    NEUTRAL,
    PANEL,
    SIZE_HERO,
    TEXT,
    TILE,
    WIDTH,
)
from maple_mate.bot.scheduler_home_card import render_scheduler_home
from maple_mate.scheduler.service import HomeRow

from .card_helpers import PICTURE, opened, painted, texts

MONDAY = date(2026, 12, 28)


def _row(name="핑크빈", *left, done=0) -> HomeRow:
    buckets = ("일일", "주간", "보스", "길드")
    kept = tuple((b, n) for b, n in zip(buckets, left) if n)
    return HomeRow(name, name, kept, done)


THREE = [
    _row("핑크빈", 3, 2, 3, done=9),
    _row("별사탕", 2, 1, 3, done=9),
    _row("초록달팽이", done=11),
]


def _draw(rows, faces=None):
    return render_scheduler_home(rows, faces or {}, MONDAY)


def _many(count):
    return [_row(f"캐릭터{i}", 6, 3, 8, 1, done=i) for i in range(count)]


def test_one_card_shows_every_character(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(THREE)
    words = [value for value, *_ in drawn]
    assert words[:3] == ["오늘의 스케줄러", "12월 28일 월요일", "14개 남음"]
    assert {"핑크빈", "8개 남음", "일일 3 · 주간 2 · 보스 3"} <= set(words)
    assert {"별사탕", "6개 남음", "일일 2 · 주간 1 · 보스 3"} <= set(words)
    assert {"초록달팽이", "다 끝냈어요", "완료 11개"} <= set(words)
    assert not any("숙제" in word for word in words)
    tops = [y for value, _, y, *_ in drawn if value in {row.name for row in THREE}]
    assert tops == sorted(tops) and len(set(tops)) == 3


@pytest.mark.parametrize("rows", [THREE, _many(10)])
def test_accent_is_only_the_total(rows, monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(_draw(rows, {row.ocid: PICTURE for row in rows}))
    [(_, x, _, size, _)] = [d for d in drawn if d[4] == ACCENT]
    assert (x, size) == (WIDTH - 24, SIZE_HERO)
    left, top, right, bottom = painted(image, ACCENT)
    assert left > WIDTH / 2 and right <= WIDTH - 24 and 24 <= top and bottom <= 80


def test_finished_day_has_no_accent():
    done = [_row("핑크빈", done=17), _row("별사탕", done=15)]
    assert painted(opened(_draw(done)), ACCENT) is None


def _bars(image):
    """넓은 줄 셋의 채운 막대. 얼굴과 글자를 피해 막대 높이의 안쪽만 본다."""
    found = []
    for i in range(3):
        y = 100 + i * 104 + 63
        found.append(
            [painted(image, c, (112, y + 3, 640, y + 7)) for c in (TEXT, NEUTRAL)]
        )
    return found


def test_bar_is_the_finished_part():
    rows = [_row("반", 5, done=5), _row("영", 5), _row("끝", done=4)]
    half, none, full = _bars(opened(_draw(rows)))
    assert none == [None, None]
    assert full[0] is None and half[1] is None  # 다 끝낸 막대만 한 단계 어둡다
    length = full[1][2] - full[1][0]
    assert half[0][2] - half[0][0] == pytest.approx(length / 2, abs=2)


def test_a_little_progress_is_still_a_dot():
    rows = [_row("하나", 40, done=1), *THREE[:2]]
    first, *_ = _bars(opened(_draw(rows)))
    assert first[0][2] - first[0][0] >= 8


def test_five_characters_stand_two_in_a_row(monkeypatch):
    drawn = texts(monkeypatch)
    heights = {n: opened(_draw(_many(n))).height for n in (4, 5, 6, 25)}
    assert heights[5] == heights[6] < heights[25] <= 2800
    places = [d[1:3] for d in drawn if d[0].startswith("캐릭터")][-25:]
    assert places[0][1] == places[1][1] and places[0][0] < places[1][0]
    assert places[2][0] == places[0][0] and places[2][1] > places[0][1]


def test_missing_picture_is_a_silhouette():
    with_face = _draw(THREE[:1], {"핑크빈": PICTURE})
    assert _draw(THREE[:1], {"핑크빈": None}) == _draw(THREE[:1]) != with_face


@pytest.mark.parametrize("rows", [THREE, _many(25)])
def test_saved_colors_stay_on_the_tokens(rows):
    """빨리 저장하려고 색을 줄여도 바탕, 칸, 막대, 합계의 색은 눈에 띄게 달라지지 않는다."""
    image = opened(_draw(rows, {row.ocid: PICTURE for row in rows}))
    for color in (PANEL, TILE, LINE, TEXT, NAME, ACCENT):
        assert painted(image, color, near=4), color
