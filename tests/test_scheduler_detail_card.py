"""스케줄러 캐릭터 상세 카드 (#182) — 칸 배치, 긴 이름, 주황, 예산. 시안은 docs/mockups/dm-scheduler/home-next.png."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, NAME, NEUTRAL, SIZE_NAME, WIDTH
from maple_mate.bot.scheduler_detail_card import Section, render_scheduler_detail
from maple_mate.scheduler.service import HomeRow

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

INFO = "Lv.287 · 스카니아"
BEAN = HomeRow("bean", "핑크빈", today=3, later=1, done=9)
DONE = HomeRow("snail", "초록달팽이", today=0, later=0, done=11)
SECTIONS = [
    Section(
        "일일",
        "오늘까지",
        (("유령선 EX", ""), ("몬스터파크", "7/14"), ("셋", "")),
        today=True,
    ),
    Section("주간 보스", "수요일까지", (("루시드", "하드"),), today=False),
]
LONG_BOSS = "이름이 아주 길어서 칸 하나에는 도저히 들어가지 않는 보스"


def test_items_stand_two_in_a_row_under_their_title(monkeypatch):
    drawn = texts(monkeypatch)
    render_scheduler_detail(BEAN, INFO, SECTIONS, PICTURE)
    at = {value: (x, y) for value, x, y, *_ in drawn}
    first, second, third = at["유령선 EX"], at["몬스터파크"], at["셋"]
    assert first[1] == second[1] and first[0] < WIDTH / 2 < second[0]
    assert third[0] == first[0] and third[1] > first[1]
    order = ["핑크빈", "일일", "유령선 EX", "셋", "주간 보스", "루시드", "완료 9개"]
    tops = [at[word][1] for word in order]
    assert tops == sorted(tops) and len(set(tops)) == len(tops)
    assert at["7/14"][1] == second[1] and at["7/14"][0] > second[0]
    assert at[" · 오늘까지"][1] == at["일일"][1]


def test_nothing_finished_has_no_completed_line(monkeypatch):
    drawn = texts(monkeypatch)
    row = HomeRow("a", "가", today=3, later=0, done=0)
    render_scheduler_detail(row, INFO, SECTIONS[:1], None)
    assert not any("완료" in value for value, *_ in drawn)


def test_accent_is_only_what_is_left(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_scheduler_detail(BEAN, INFO, SECTIONS, PICTURE))
    assert [d[0] for d in drawn if d[4] == ACCENT] == ["3개 남음"]
    left, top, right, bottom = painted(image, ACCENT)
    assert left > WIDTH / 2 and right <= WIDTH - 24 and 20 <= top and bottom <= 60


def test_only_the_week_left_has_no_accent(monkeypatch):
    drawn = texts(monkeypatch)
    row = HomeRow("bean", "핑크빈", today=0, later=1, done=9)
    image = opened(render_scheduler_detail(row, INFO, SECTIONS[1:], None))
    assert drawn[0][0] == "오늘은 끝" and drawn[0][3:] == (SIZE_NAME, NAME)
    assert painted(image, ACCENT) is None


def test_a_finished_character(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_scheduler_detail(DONE, INFO, [], None))
    assert [d[0] for d in drawn] == ["다 끝냈어요", "초록달팽이", INFO, "완료 11개"]
    assert drawn[0][3:] == (SIZE_NAME, NAME)
    assert painted(image, ACCENT) is None
    assert painted(image, NEUTRAL, (112, 73, 400, 77))  # 회색 막대


@pytest.mark.parametrize("extra", ["익스트림", "", "0/100"])
def test_a_long_name_is_cut_before_its_value(monkeypatch, extra):
    """긴 이름은 말줄임표로 줄고, 난이도와 횟수는 잘리지 않는다. 옆 칸으로 넘치지 않는다."""
    drawn = text_boxes(monkeypatch)
    items = ((LONG_BOSS, extra), ("옆", ""))
    render_scheduler_detail(BEAN, INFO, [Section("보스", "", items, today=False)], None)
    boxes = {value: box for value, box, _ in drawn}
    [name] = [value for value in boxes if value.startswith("이름이 아주")]
    assert name.endswith("…")
    assert boxes[name][3] and boxes[name][2] / 2 <= 24 + 362 - 16
    if extra:
        assert boxes[name][2] < boxes[extra][0]
        assert boxes[extra][2] / 2 <= 24 + 362 - 16


def test_names_that_cannot_be_drawn_leave_no_broken_box(monkeypatch):
    drawn = texts(monkeypatch)
    items = (("윌 🎉", "하드"),)
    render_scheduler_detail(BEAN, INFO, [Section("보스", "", items, today=False)], None)
    assert "윌" in [value for value, *_ in drawn]
