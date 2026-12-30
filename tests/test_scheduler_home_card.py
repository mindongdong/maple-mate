"""스케줄러 홈 카드와 다 끝낸 날 카드 (#302) — 줄 배치, 얼굴 모으기, 막대, 주황, 움직임. 시안은 docs/mockups/visual-refresh/스케줄러."""

from __future__ import annotations

import io
import time
from datetime import date

import pytest
from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    PANEL,
    SIZE_MOMENT,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.scheduler_done_card import render_scheduler_done
from maple_mate.bot.scheduler_home_card import render_scheduler_home
from maple_mate.scheduler.service import HomeRow

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

MONDAY = date(2026, 12, 28)


def _row(name="핑크빈", today=0, later=0, done=0) -> HomeRow:
    return HomeRow(name, name, today, later, done)


THREE = [
    _row("핑크빈", 3, 5, done=9),
    _row("별사탕", 2, 4, done=9),
    _row("초록달팽이", done=11),
]


def _draw(rows, faces=None):
    return render_scheduler_home(rows, faces or {}, MONDAY)


def _many(count):
    return [_row(f"캐릭터{i}", 6, 12, done=i) for i in range(count)]


def _faces_drawn(monkeypatch) -> list[tuple]:
    """그리는 얼굴을 (x, y, 크기) 로 모은다."""
    drawn, original = [], Canvas.face

    def face(self, image, x, y, size, **kwargs):
        drawn.append((x, y, size))
        original(self, image, x, y, size, **kwargs)

    monkeypatch.setattr(Canvas, "face", face)
    return drawn


def test_one_card_shows_every_character(monkeypatch):
    drawn = texts(monkeypatch)
    _draw(THREE)
    words = [value for value, *_ in drawn]
    head = ["오늘의 스케줄러", "12월 28일 월요일", "5개 남음", "주간·월간 9개"]
    assert words[:4] == head
    assert {"핑크빈", "3개 남음", "주간·월간 5개"} <= set(words)
    assert {"별사탕", "2개 남음", "주간·월간 4개"} <= set(words)
    assert words[-2:] == ["다 끝낸 캐릭터 1", "초록달팽이"]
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
    assert f"다 끝낸 캐릭터 {done}" in words and "다 끝냈어요" not in words
    strip = [face for face in faces if face[2] == 44]
    assert len(faces) - len(strip) == left
    [more] = [int(word) for word in words if word.startswith("+")] or [0]
    assert len(strip) + more == done
    assert (more > 0) is (done > 10)
    named = [word for word in words if word.startswith("끝")]
    assert len(named) == (done if done <= 3 else 0)
    # 한 줄에 서고 여백을 넘지 않는다
    assert len({y for _, y, _ in strip}) == 1
    assert max(y for _, y, size in faces if size != 44) + 56 < strip[0][1]
    assert max(x + size for x, _, size in strip) <= WIDTH - 24
    assert strip[0][1] + 44 <= image.height / 2 - 20
    assert max(box[2] for _, box, _ in drawn) / 2 <= WIDTH - 24 + 1


def test_three_long_names_fit_in_the_strip(monkeypatch):
    drawn = text_boxes(monkeypatch)
    long = [HomeRow(str(i), "가나다라마바사아자차카타", 0, 0, 1) for i in range(3)]
    _draw([_row("핑크빈", 1), *long])
    names = [(value, box) for value, box, _ in drawn if value.startswith("가나")]
    assert len(names) == 3 and all(value.endswith("…") for value, _ in names)
    assert names[-1][1][2] / 2 <= WIDTH - 24


# ── 머리와 막대 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("rows", [THREE, _many(10)])
def test_accent_is_only_the_total(rows, monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(_draw(rows, {row.ocid: PICTURE for row in rows}))
    [(_, x, _, size, _)] = [d for d in drawn if d[4] == ACCENT]
    assert (x, size) == (WIDTH - 24, SIZE_VALUE)
    assert size == max(d[3] for d in drawn)
    left, top, right, bottom = painted(image, ACCENT)
    assert left > WIDTH / 2 and right <= WIDTH - 24 and 18 <= top and bottom <= 62


def test_the_day_is_done_but_the_week_is_not(monkeypatch):
    drawn = texts(monkeypatch)
    rows = [_row("부캐", later=12, done=3), _row("핑크빈", done=17)]
    assert painted(opened(_draw(rows)), ACCENT) is None
    said = [(value, color) for value, *_, color in drawn]
    assert ("오늘은 끝", NAME) in said[:4] and ("주간·월간 12개", MUTED) in said[:4]
    assert ("오늘은 끝", MUTED) in said[4:] and ("다 끝낸 캐릭터 1", MUTED) in said[4:]


def test_nothing_later_is_not_written(monkeypatch):
    """`주간·월간` 이 없으면 머리에도 줄에도 적지 않는다. 막대는 오른쪽 끝까지 간다."""
    drawn = texts(monkeypatch)
    image = opened(_draw([_row("핑크빈", 3, done=1), _row("별사탕", 1)]))
    words = [value for value, *_ in drawn if value]
    assert words[2:] == ["4개 남음", "3개 남음", "핑크빈", "1개 남음", "별사탕"]
    *_, right, _ = painted(image, LINE)
    assert right == pytest.approx(WIDTH - 24 - 16, abs=1)


@pytest.mark.parametrize("later", [1, 999])
def test_the_head_does_not_overlap(monkeypatch, later):
    drawn = text_boxes(monkeypatch)
    _draw([_row("핑크빈", 999, later, done=1)])
    head = [box for value, box, _ in drawn[:4]]
    for i, a in enumerate(head):
        for b in head[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def _bars(image):
    """넓은 줄들의 채운 막대. 얼굴과 글자를 피해 막대 높이의 안쪽만 본다."""
    tops = (104 + i * 96 + 59 for i in range(2))
    return [painted(image, TEXT, (120, y + 3, 600, y + 7)) for y in tops]


def test_bar_is_the_finished_part():
    rows = [_row("반", 2, 3, done=5), _row("영", 5)]
    image = opened(_draw(rows))
    half, none = _bars(image)
    whole = painted(image, LINE, (120, 104 + 96 + 62, 640, 104 + 96 + 66))
    assert none is None
    assert half[2] - 120 == pytest.approx((whole[2] - 120) / 2, abs=4)


def test_a_little_progress_is_still_a_dot():
    rows = [_row("하나", 40, done=1), *THREE[:2]]
    first, *_ = _bars(opened(_draw(rows)))
    assert first[2] - 120 >= 1  # 얼굴 옆 120 부터 10 까지다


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


@pytest.mark.parametrize("rows", [THREE, _many(25)])
def test_saved_colors_stay_on_the_tokens(rows):
    """빨리 저장하려고 색을 줄여도 바탕, 칸, 막대, 합계의 색은 눈에 띄게 달라지지 않는다."""
    image = opened(_draw(rows, {row.ocid: PICTURE for row in rows}))
    for color in (PANEL, TILE, LINE, TEXT, NAME, ACCENT):
        assert painted(image, color, near=4), color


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
    image = Image.open(io.BytesIO(data))
    assert image.format == "GIF" and "loop" not in image.info
    frames, times = [], []
    for i in range(image.n_frames):
        image.seek(i)
        times.append(image.info["duration"])
        frames.append(image.convert("RGB"))
    assert 400 <= sum(times[:-1]) <= 1000 < 600_000 < times[-1]
    assert frames[0].tobytes() == frames[-1].tobytes() != frames[4].tobytes()


@pytest.mark.parametrize("count", [6, 10, 16, 25])
def test_more_than_five_stand_still(count):
    started = time.perf_counter()
    data = _done(count)
    assert time.perf_counter() - started < 0.5 and len(data) <= 300_000
    assert Image.open(io.BytesIO(data)).format == "PNG"


@pytest.mark.parametrize("still", [{"motion": False}, {"faces": False}])
def test_no_motion_or_no_picture_is_a_png(still):
    assert Image.open(io.BytesIO(_done(3, **still))).format == "PNG"


@pytest.mark.parametrize("count", [1, 3, 5, 10, 11, 25])
def test_the_finished_day_says_it_big(monkeypatch, count):
    drawn = texts(monkeypatch)
    _done(count, motion=False)
    [(word, *_, size, _)] = [d for d in drawn if d[4] == ACCENT]
    assert (word, size) == ("다 끝냈어요", SIZE_MOMENT)
    said = " ".join(value for value, *_ in drawn)
    assert "오늘의 스케줄러" in said and "12월 28일 월요일" in said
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
    assert len(set(stood)) == count and image.height <= 1160
    boxes = [box for _, box, _ in drawn]
    for i, a in enumerate(boxes):
        assert 0 <= a[0] and a[2] <= image.width and a[3] <= image.height
        for b in boxes[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
