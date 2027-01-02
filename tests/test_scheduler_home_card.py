"""스케줄러 홈 카드와 다 끝낸 날 카드 (#302) — 줄 배치, 얼굴 모으기, 막대, 주황, 움직임. 시안은 docs/mockups/visual-refresh/스케줄러."""

from __future__ import annotations

import time
from datetime import UTC, date, datetime

import pytest

from maple_mate.bot import scheduler_home_card
from maple_mate.bot.canvas import ACCENT, PAD, SIZE_MOMENT, WIDTH, Canvas
from maple_mate.bot.scheduler_done_card import render_scheduler_done
from maple_mate.bot.scheduler_home_card import HomePlan, home_alt, render_scheduler_home
from maple_mate.scheduler.service import HomeRow

from .card_helpers import PICTURE, colors, far, frames, opened, text_boxes, texts

MONDAY = date(2026, 12, 28)


def _row(name="핑크빈", today=0, later=0, done=0) -> HomeRow:
    return HomeRow(name, name, today, later, done)


THREE = [
    _row("핑크빈", 3, 5, done=9),
    _row("별사탕", 2, 4, done=9),
    _row("초록달팽이", done=11),
]


def _draw(rows, faces=None, **kwargs):
    return render_scheduler_home(rows, faces or {}, MONDAY, **kwargs)


def _many(count):
    return [_row(f"캐릭터{i}", 6, 12, done=i) for i in range(count)]


def _faces_drawn(monkeypatch) -> list[tuple]:
    """그리는 얼굴을 (x, y, 크기) 로 모은다."""
    drawn, original = [], Canvas.face

    def face(self, image, x, y, radius, ring=None):
        drawn.append((x, y, radius))
        original(self, image, x, y, radius, ring)

    monkeypatch.setattr(Canvas, "face", face)
    return drawn


def test_one_card_shows_every_character(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(THREE)
    words = [value for value, *_ in drawn]
    head = ["오늘의 스케줄러", "12월 28일 월요일", "5개 남음", "주간·월간 9개"]
    assert words[:4] == head
    assert {"핑크빈", "3개", "주간·월간 5개"} <= set(words)
    assert {"별사탕", "2개", "주간·월간 4개"} <= set(words)
    assert words[-2:] == ["다 끝냄", "초록달팽이"]
    assert not any("숙제" in word or "완료" in word for word in words)
    tops = [y for value, _, y, *_ in drawn if value in {row.name for row in THREE}]
    assert tops == sorted(tops) and len(set(tops)) == 3


# ── 다 끝낸 캐릭터 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("done", [1, 3, 4, 10, 11, 24])
@pytest.mark.parametrize("left", [1, 4, 5])
def test_finished_characters_are_faces_at_the_bottom(monkeypatch, left, done):
    """얼굴 수와 `+N` 을 더하면 적힌 수와 같다. 줄에는 남은 것이 있는 캐릭터만 있다."""
    drawn, faces = text_boxes(monkeypatch), _faces_drawn(monkeypatch)
    finished = [_row(f"끝{i}", done=5) for i in range(done)]
    image = opened(_draw([*_many(left), *finished]))
    words = [value for value, *_ in drawn]
    label = "다 끝냄" + (f" {done}" if done > 3 else "")
    assert label in words and "다 끝냈어요" not in words
    small = min(radius for *_, radius in faces)
    strip = [face for face in faces if face[2] == small]
    assert len(faces) - len(strip) == left
    [more] = [int(word) for word in words if word.startswith("+")] or [0]
    assert len(strip) + more == done
    if done != 11:  # 열하나는 글의 폭에 따라 다르다
        assert (more > 0) is (done > 10)
    named = [word for word in words if word.startswith("끝")]
    assert len(named) == (done if done <= 3 else 0)
    # 한 줄에 서고 여백을 넘지 않는다
    assert len({y for _, y, _ in strip}) == 1
    assert all(y + r < strip[0][1] - small for _, y, r in faces if r != small)
    assert max(x + r for x, _, r in strip) <= WIDTH - PAD
    assert strip[0][1] + small <= image.height / 2 - 10
    assert max(box[2] for _, box, _ in drawn) / 2 <= WIDTH - PAD + 1


def test_three_long_names_fit_in_the_strip(monkeypatch):
    drawn = text_boxes(monkeypatch)
    long = [HomeRow(str(i), "가나다라마바사아자차카타", 0, 0, 1) for i in range(3)]
    _draw([_row("핑크빈", 1), *long])
    names = [(value, box) for value, box, _ in drawn if value.startswith("가나")]
    assert len(names) == 3 and all(value.endswith("…") for value, _ in names)
    assert names[-1][1][2] / 2 <= WIDTH - PAD


# ── 머리와 막대 ─────────────────────────────────────────────────────────────


def _orange(drawn) -> list[tuple]:
    return [one for one in drawn if colors(one[4]) & set(ACCENT)]


@pytest.mark.parametrize("rows", [THREE, _many(10)])
def test_accent_is_only_the_total(rows, monkeypatch):
    drawn = texts(monkeypatch)
    _draw(rows, {row.ocid: PICTURE for row in rows})
    [(word, x, _, size, _)] = _orange(drawn)
    assert (word, x) == (f"{sum(row.today for row in rows)}개 남음", WIDTH - PAD)
    assert size == max(d[3] for d in drawn)


def test_the_day_is_done_but_the_week_is_not(monkeypatch):
    drawn = texts(monkeypatch)
    _draw([_row("부캐", later=12, done=3), _row("핑크빈", done=17)])
    said = [value for value, *_ in drawn]
    assert not _orange(drawn)
    assert {"오늘은 끝", "주간·월간 12개"} <= set(said[:4])
    assert "오늘은 끝" in said[4:] and "다 끝냄" in said[4:]


def test_nothing_later_is_not_written(monkeypatch):
    """`주간·월간` 이 없으면 머리에도 줄에도 적지 않는다."""
    drawn = texts(monkeypatch)
    _draw([_row("핑크빈", 3, done=1), _row("별사탕", 1)])
    words = [value for value, *_ in drawn if value]
    assert words[2:] == ["4개 남음", "3개", "핑크빈", "1개", "별사탕"]


@pytest.mark.parametrize("later", [1, 999])
def test_the_head_does_not_overlap(monkeypatch, later):
    drawn = text_boxes(monkeypatch)
    _draw([_row("핑크빈", 999, later, done=1)])
    head = [box for value, box, _ in drawn[:4]]
    for i, a in enumerate(head):
        for b in head[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


@pytest.fixture
def bars(monkeypatch) -> list[tuple]:
    """막대의 (왼쪽, 길이, 찬 비율)."""
    drawn: list[tuple] = []
    monkeypatch.setattr(
        scheduler_home_card,
        "exp_bar",
        lambda c, x1, x2, y, ratio, *_: drawn.append((x1, x2 - x1, ratio)),
    )
    return drawn


@pytest.mark.parametrize("extra", [2, 5])
def test_bar_is_the_finished_part_and_all_are_as_long(bars, extra):
    rows = [_row("반", 2, 3, done=5), _row("영", 5), *_many(extra)]
    _draw(rows)
    assert [ratio for *_, ratio in bars[:2]] == [0.5, 0]
    assert len({round(length, 3) for _, length, _ in bars}) == 1


def test_five_characters_stand_two_in_a_row(monkeypatch):
    drawn = texts(monkeypatch)
    heights = {n: opened(_draw(_many(n))).height for n in (4, 5, 6, 25)}
    assert heights[5] == heights[6] < heights[25] <= 2800
    places = [d[1:3] for d in drawn if d[0].startswith("캐릭터")][-25:]
    assert places[0][1] == places[1][1] and places[0][0] < places[1][0]
    assert places[2][0] == places[0][0] and places[2][1] > places[0][1]


def test_missing_picture_is_a_silhouette():
    with_face = _draw(THREE, {"핑크빈": PICTURE})
    assert _draw(THREE, {"핑크빈": None}) == _draw(THREE) != with_face


# ── 일정 줄 (#415) ──────────────────────────────────────────────────────────

TONIGHT = datetime(2026, 12, 28, 12, 30, tzinfo=UTC)  # 한국은 오후 9:30
SEREN = HomePlan("하드 세렌", TONIGHT, 3, 6)
COINS = HomePlan("이벤트 코인 쓰기", datetime(2027, 1, 1, 9, 0, tzinfo=UTC), alone=True)
RACE = HomePlan("길드 플래그 레이스", datetime(2027, 1, 2, 11, 0, tzinfo=UTC), 12)


def test_two_plans_stand_at_the_bottom(monkeypatch):
    """남은 수에는 세지 않는다."""
    drawn = texts(monkeypatch)
    _draw(THREE, plans=[SEREN, COINS, RACE])
    words = [value for value, *_ in drawn]
    at = words.index("일정")
    assert words.index("다 끝냄") < at and words[2] == "5개 남음"
    assert words[at:] == [
        *("일정", "외 1개"),
        *("오늘 오후 9:30", "3/6명", "하드 세렌"),
        *("1/1 금 오후 6:00", "나만", "이벤트 코인 쓰기"),
    ]
    assert [word for word, *_ in _orange(drawn)] == ["5개 남음"]
    below = min(y for _, _, y, *_ in drawn[at:])
    assert below > max(y for _, _, y, *_ in drawn[:at])


def test_an_open_plan_counts_only_the_people(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(THREE, plans=[RACE])
    words = [value for value, *_ in drawn if value]
    assert words[-4:] == ["일정", "1/2 토 오후 8:00", "12명", "길드 플래그 레이스"]


@pytest.mark.parametrize("rows", [THREE, _many(5), [*_many(24), _row(done=1)]])
def test_long_plans_stay_inside_and_apart(monkeypatch, rows):
    drawn = text_boxes(monkeypatch)
    late = datetime(2026, 12, 30, 13, 30, tzinfo=UTC)  # 12/30 수 오후 10:30
    wide = [HomePlan("W" * 20, late, 25), HomePlan("가" * 20, late, 6, 6)]
    image = opened(_draw(rows, plans=[*wide, *[SEREN] * 97]))
    boxes = [box for value, box, _ in drawn if value]
    assert any(value.startswith("WWW") and value.endswith("…") for value, *_ in drawn)
    for i, a in enumerate(boxes):
        assert a[2] <= 2 * (WIDTH - PAD) + 2 and a[3] <= image.height
        for b in boxes[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def test_the_words_for_who_cannot_see_the_home():
    rows = [_row("핑크빈", 3, 5), _row("별사탕", 0, 4), _row("초록달팽이", done=1)]
    said = "오늘의 스케줄러. 3개 남음. 핑크빈 3개 남음, 별사탕 오늘은 끝, 초록달팽이 다 끝냈어요"
    assert home_alt(rows, MONDAY) == said
    assert home_alt(rows, MONDAY, [SEREN, COINS, RACE]) == (
        f"{said}. 일정 오늘 오후 9:30 하드 세렌 3/6명, "
        "1/1 금 오후 6:00 이벤트 코인 쓰기 나만, 외 1개"
    )


# ── 다 끝낸 날 ──────────────────────────────────────────────────────────────


def _done(count, *, motion=True, faces=True, name="끝{}", **kwargs):
    rows = [HomeRow(str(i), name.format(i), 0, 0, i + 1) for i in range(count)]
    pictures = {row.ocid: PICTURE for row in rows} if faces else {}
    return render_scheduler_done(rows, pictures, MONDAY, motion=motion, **kwargs)


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_up_to_five_hop_once(monkeypatch, count):
    """글은 첫 장부터 모두 있고 움직이지 않는다. 처음과 끝에는 모두 바닥에 서 있다."""
    drawn = texts(monkeypatch)
    started = time.perf_counter()
    data = _done(count)
    assert time.perf_counter() - started < 1 and len(data) <= 1_000_000
    words = [value for value, *_ in drawn]
    assert len(words) == len(set(words))  # 글은 한 번만 그린다
    shown = frames(data)
    assert 400 <= sum(ms for _, ms in shown[:-1]) <= 1000
    first, middle, last = shown[0][0], shown[4][0], shown[-1][0]
    apart = [far(first.reduce(4), one.reduce(4)) for one in (last, middle)]
    assert apart[0] < apart[1] / 2


@pytest.mark.parametrize("count", [6, 10, 16, 25])
def test_more_than_five_stand_still(count):
    started = time.perf_counter()
    data = _done(count)
    assert time.perf_counter() - started < 0.5 and len(data) <= 300_000
    assert len(frames(data)) == 1


@pytest.mark.parametrize("still", [{"motion": False}, {"faces": False}])
def test_no_motion_or_no_picture_is_still(still):
    assert len(frames(_done(3, **still))) == 1


@pytest.mark.parametrize("count", [1, 3, 5, 10, 11, 25])
def test_the_finished_day_says_it_big(monkeypatch, count):
    drawn = texts(monkeypatch)
    _done(count, motion=False)
    [(word, *_, size, _)] = _orange(drawn)
    assert (word, size) == ("다 끝냈어요", SIZE_MOMENT)
    said = " ".join(value for value, *_ in drawn)
    assert "12월 28일 월요일" in said
    assert f"완료 {sum(range(1, count + 1))}개" in said
    named = [value for value, *_ in drawn if value.startswith("끝")]
    assert len(named) == (count if count <= 10 else 0)


@pytest.mark.parametrize("count", range(1, 26))
@pytest.mark.parametrize("badge", [None, "09:40 기준 · 지금 값이 아니에요"])
def test_everyone_stands_inside_the_card(monkeypatch, count, badge):
    """몇 명이든 한 번씩 서고, 긴 이름과 표시 알약이 서로 겹치지 않는다."""
    drawn, stood = text_boxes(monkeypatch), []
    original = Canvas.character

    def character(self, image, cx, base_y, **kwargs):
        stood.append((cx, base_y))
        original(self, image, cx, base_y, **kwargs)

    monkeypatch.setattr(Canvas, "character", character)
    image = opened(_done(count, motion=False, name="WWMMWWMMWWMM", badge=badge))
    assert len(set(stood)) == count and image.height <= 1200
    boxes = [box for _, box, _ in drawn]
    for i, a in enumerate(boxes):
        assert 0 <= a[0] and a[2] <= image.width and a[3] <= image.height
        for b in boxes[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
