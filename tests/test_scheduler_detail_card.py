"""스케줄러 캐릭터 상세 카드 (#302) — 두 덩어리, 칸 배치, 긴 이름, 주황. 시안은 docs/mockups/visual-refresh/스케줄러."""

from __future__ import annotations

from datetime import date

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
)
from maple_mate.bot.scheduler_detail_card import Item, render_scheduler_detail
from maple_mate.scheduler.service import HomeRow

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

MONDAY = date(2026, 12, 28)
INFO = "Lv.287 · 스카니아"
BEAN = HomeRow("bean", "핑크빈", today=3, later=1, done=9)
DONE = HomeRow("snail", "초록달팽이", today=0, later=0, done=11)
TODAY = [Item("유령선 EX"), Item("몬스터파크", "7/14"), Item("셋")]
LATER = [Item("루시드", "하드", "수요일까지")]
LONG_BOSS = "이름이 아주 길어서 칸 하나에는 도저히 들어가지 않는 보스"


def _draw(row=BEAN, today=(), later=(), picture=None, **kwargs):
    data = render_scheduler_detail(row, INFO, today, later, picture, MONDAY, **kwargs)
    return opened(data)


def test_what_is_due_today_comes_first_and_bigger(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(today=TODAY, later=LATER, picture=PICTURE)
    at = {value: (x, y) for value, x, y, *_ in drawn}
    first, second, third = at["유령선 EX"], at["몬스터파크"], at["셋"]
    assert first[1] == second[1] and first[0] < WIDTH / 2 < second[0]
    assert third[0] == first[0] and third[1] > first[1]
    order = [
        "오늘의 스케줄러 · 12월 28일 월요일",
        "핑크빈",
        "오늘까지",
        "유령선 EX",
        "셋",
        "주간·월간 1개",
        "루시드",
        "완료 9개",
    ]
    tops = [at[word][1] for word in order]
    assert tops == sorted(tops) and len(set(tops)) == len(tops)
    assert at["7/14"][1] == second[1] and at["7/14"][0] > second[0]
    assert at["수요일까지"][1] == at["루시드"][1]
    look = {value: tuple(rest) for value, _, _, *rest in drawn}
    assert look["오늘까지"] == look["유령선 EX"] == (SIZE_TITLE, NAME)
    assert look["루시드"] == (SIZE_BODY, TEXT)
    assert look["주간·월간 1개"] == look["수요일까지"] == (SIZE_BODY, MUTED)


def test_an_empty_block_has_no_title(monkeypatch):
    drawn = texts(monkeypatch)
    row = HomeRow("a", "가", today=3, later=0, done=0)
    _draw(row, TODAY)
    said = [value for value, *_ in drawn]
    assert not any("완료" in value or "주간" in value for value in said)


def test_accent_is_only_what_is_left(monkeypatch):
    drawn = texts(monkeypatch)
    image = _draw(today=TODAY, later=LATER, picture=PICTURE)
    assert [(d[0], d[3]) for d in drawn if d[4] == ACCENT] == [("3개 남음", SIZE_VALUE)]
    assert max(d[3] for d in drawn) == SIZE_VALUE
    left, top, right, bottom = painted(image, ACCENT)
    assert left > WIDTH / 2 and right <= WIDTH - 24 and 50 <= top and bottom <= 100


def test_only_the_week_left_has_no_accent(monkeypatch):
    drawn = texts(monkeypatch)
    row = HomeRow("bean", "핑크빈", today=0, later=1, done=9)
    image = _draw(row, later=LATER)
    look = {value: tuple(rest) for value, _, _, *rest in drawn}
    assert look["오늘은 끝"] == (SIZE_VALUE, NAME) and "오늘까지" not in look
    assert painted(image, ACCENT) is None


def test_a_finished_character(monkeypatch):
    drawn = texts(monkeypatch)
    image = _draw(DONE)
    assert [d[0] for d in drawn] == [
        "오늘의 스케줄러 · 12월 28일 월요일",
        "다 끝냈어요",
        "초록달팽이",
        INFO,
        "완료 11개",
    ]
    assert drawn[1][3:] == (SIZE_VALUE, NAME)
    assert painted(image, ACCENT) is None
    bar = painted(image, TEXT, (160, 137, WIDTH, 141))
    assert bar[2] == pytest.approx(WIDTH - 24, abs=1)


@pytest.mark.parametrize("today", [True, False])
@pytest.mark.parametrize("extra", ["익스트림", "", "0/100"])
def test_a_long_name_is_cut_before_its_value(monkeypatch, extra, today):
    """긴 이름은 말줄임표로 줄고, 난이도와 마감은 잘리지 않는다. 옆 칸으로 넘치지 않는다."""
    drawn = text_boxes(monkeypatch)
    when = "" if today else "이달 말까지"
    items = [Item(LONG_BOSS, extra, when), Item("옆")]
    _draw(today=items) if today else _draw(later=items)
    boxes = {value: box for value, box, _ in drawn}
    [name] = [value for value in boxes if value.startswith("이름이")]
    assert name.endswith("…")
    line = [boxes[value] for value in (name, extra, when) if value]
    for a, b in zip(line, line[1:], strict=False):
        assert a[2] < b[0]
    assert line[-1][2] / 2 <= 24 + 362 - 16 + 1


def test_names_that_cannot_be_drawn_leave_no_broken_box(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(later=[Item("윌 🎉", "하드", "보스")])
    assert "윌" in [value for value, *_ in drawn]


@pytest.mark.parametrize("row", [BEAN, HomeRow("a", "가", 0, 1, 0)])
def test_the_badge_is_under_everything(monkeypatch, row):
    drawn = text_boxes(monkeypatch)
    _draw(row, later=LATER, badge="09:40 기준 · 지금 값이 아니에요")
    *others, (badge, box, size) = drawn
    assert "지금 값이 아니에요" in badge and box[3] <= size[1] - 16
    assert max(other[1][3] for other in others) + 16 <= box[1]
