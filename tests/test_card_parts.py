"""카드 공통 부품 (#295) — 이름표, 제목 줄, 경험치 막대, 한 번 움직이고 멈추는 그림."""

from __future__ import annotations

import io
import time
from itertools import combinations

import pytest
from PIL import Image, ImageSequence

from maple_mate.bot.canvas import (
    ACCENT,
    BADGE_BG,
    LINE,
    MUTED,
    NAME,
    PANEL,
    SCALE,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_SMALL,
    TEXT,
    WIDTH,
    Canvas,
    load_character,
)
from maple_mate.bot.card_parts import (
    corner_badge,
    exp_bar,
    name_tag,
    play_once,
    title_row,
)

from .card_helpers import PICTURE, painted, text_boxes, texts

LONG = "WWMMWWMMWWMM"  # 가장 넓은 영문 12자
STALE = "지금 값이 아니에요"


def _apart(boxes, left: float, right: float) -> None:
    """글이 left~right(논리 픽셀) 안에 있고 서로 겹치지 않는다."""
    for value, (x1, _, x2, _), _ in boxes:
        assert left * SCALE <= x1 and x2 <= right * SCALE, value
    for (one, a, _), (other, b, _) in combinations(boxes, 2):
        apart = a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]
        assert apart, f"{one}와 {other}가 겹친다"


# ── 이름표 ──────────────────────────────────────────────────────────────────


def _tag(monkeypatch, room=236, **person) -> list[tuple]:
    drawn = texts(monkeypatch)
    name_tag(Canvas(WIDTH, 120), 390, 20, room, **person)
    return [(value.strip(), size, color) for value, _, _, size, color in drawn]


def test_owner_is_big_and_character_is_small(monkeypatch):
    assert _tag(monkeypatch, owner="지우", name="돌의정령", rank="2위", mine=True) == [
        ("지우", SIZE_NAME, NAME),
        ("(나)", SIZE_BODY, MUTED),
        ("2위", SIZE_SMALL, TEXT),
        ("· 돌의정령", SIZE_SMALL, MUTED),
    ]


def test_first_place_is_orange(monkeypatch):
    drawn = _tag(monkeypatch, owner="서준", name="핑크빈", rank="1위", accent=True)
    assert [color for *_, color in drawn] == [ACCENT, ACCENT, MUTED]


@pytest.mark.parametrize(
    ("person", "shown"),
    [
        ({"owner": "단풍이", "name": "단풍이", "rank": "3위"}, ["단풍이", "3위"]),
        ({"owner": "단풍이", "name": "단풍이"}, ["단풍이"]),
        ({"owner": "민지", "name": "단풍이"}, ["민지", "단풍이"]),
        # 별명이 없거나 그릴 수 없으면 캐릭터 이름을 크게 쓴다
        ({"owner": "🔥", "name": "단풍이", "rank": "3위"}, ["단풍이", "3위"]),
        ({"owner": "", "name": "단풍이"}, ["단풍이"]),
        # 그릴 수 있는 캐릭터 이름이 없으면 순위만 남는다
        ({"owner": "민지", "name": "🔥", "rank": "2위"}, ["민지", "2위"]),
    ],
)
def test_same_name_is_written_once(monkeypatch, person, shown):
    assert [value for value, *_ in _tag(monkeypatch, **person)] == shown


@pytest.mark.parametrize("rank", ["1위", "공동 100위", ""])
def test_long_names_stay_in_a_narrow_room(monkeypatch, rank):
    boxes = text_boxes(monkeypatch)
    c = Canvas(WIDTH, 120)
    name_tag(c, 390, 20, 200, owner=LONG, name=LONG[::-1], rank=rank, mine=True)
    _apart(boxes, 290, 490)
    values = [value for value, *_ in boxes]
    assert values[0].endswith("…") and " (나)" in values
    assert values[-1].endswith("…")


# ── 제목 줄 ─────────────────────────────────────────────────────────────────


def test_title_row_order(monkeypatch):
    boxes = text_boxes(monkeypatch)
    title_row(Canvas(WIDTH, 64), "강화 운", challengers=True, note="최근 7일", count=13)
    ordered = [value for value, box, _ in sorted(boxes, key=lambda b: b[1][0])]
    assert ordered == ["강화 운", "챌린저스", "최근 7일", "13명"]
    assert boxes[0][1][0] >= 24 * SCALE


@pytest.mark.parametrize("note", ["최근 7일 · 재미로 봐요", "재미로 봐요 " * 20])
def test_full_title_row_stays_apart(monkeypatch, note):
    boxes = text_boxes(monkeypatch)
    c = Canvas(WIDTH, 64)
    title_row(c, "전투력 전체 순위", challengers=True, note=note, count=20, stale=True)
    _apart(boxes, 24, WIDTH - 24)
    values = {value for value, *_ in boxes}
    assert {"전투력 전체 순위", "챌린저스", "20명", STALE} <= values
    # 알약 둘만 표시 바탕이고 글과 떨어져 있다
    plain = [box for value, box, _ in boxes if value not in ("챌린저스", STALE)]
    for x1, y1, x2, y2 in plain:
        area = [v / SCALE for v in (x1, y1, x2, y2)]
        assert painted(c.image, BADGE_BG, area, near=2) is None


def test_note_is_cut_first_and_then_dropped(monkeypatch):
    boxes = text_boxes(monkeypatch)
    c = Canvas(WIDTH, 64)
    title_row(c, "전투력", note="아주 긴 덧붙이는 말 " * 9, stale=True)
    assert any(value.endswith("…") for value, *_ in boxes)
    boxes.clear()
    title_row(c, "가" * 22, note="덧붙이는 말", stale=True)
    assert [value for value, *_ in boxes] == [STALE, "가" * 22]


def test_corner_badge_ends_at_the_card_margin():
    c = Canvas(WIDTH, 64)
    left = corner_badge(c, "챌린저스")
    x1, y1, x2, y2 = painted(c.image, BADGE_BG, near=2)
    assert (round(x1), round(x2)) == (round(left), WIDTH - 24)
    assert (y1 + y2) / 2 == pytest.approx(32, abs=1)


# ── 경험치 막대 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("ratio", "length"), [(0, 0), (0.01, 10), (0.5, 100), (1, 200), (1.2, 200)]
)
def test_exp_bar_stays_on_its_track(ratio, length):
    c = Canvas(300, 60)
    exp_bar(c, 50, 250, 20, ratio, ACCENT)
    filled = painted(c.image, ACCENT)
    x1, y1, x2, y2 = painted(c.image, LINE) or filled
    if filled:
        x1, x2 = min(x1, filled[0]), max(x2, filled[2])
        assert filled[0] == 50 and filled[2] - 50 == pytest.approx(length, abs=1)
    assert bool(filled) is bool(length)
    assert (x1, x2) == (50, pytest.approx(250, abs=1))
    assert 20 <= y1 and y2 <= 31


# ── 작은 도형 ───────────────────────────────────────────────────────────────


def test_star_and_arrow_are_where_they_are_asked():
    c = Canvas(100, 100)
    c.star(30, 30, 10, ACCENT)
    x1, y1, x2, y2 = painted(c.image, ACCENT)
    assert 20 <= x1 < x2 <= 41 and y1 == 20 and y2 <= 41
    c = Canvas(100, 100)
    c.arrow_down(50, 40, MUTED)
    x1, y1, x2, y2 = painted(c.image, MUTED)
    assert (x1, y1) == (39, 40) and x2 <= 62 and y2 <= 53


def test_outlined_text_reads_over_a_picture(monkeypatch):
    drawn = texts(monkeypatch)
    c = Canvas(300, 100, NAME)
    c.outlined(150, 20, "역전!", SIZE_MOMENT, ACCENT)
    assert [(value, size) for value, *_, size, _ in drawn] == [("역전!", SIZE_MOMENT)]
    border, letters = painted(c.image, PANEL), painted(c.image, ACCENT)
    assert border[0] < letters[0] and letters[2] < border[2]


# ── 한 번 움직이고 멈추는 그림 ──────────────────────────────────────────────


def _frame(step: int) -> Image.Image:
    """소식 카드만 한 780×496. 캐릭터가 움직이고 글은 그대로다."""
    c = Canvas(WIDTH, 496)
    title_row(c, "레벨", challengers=True)
    c.box(24, 300, WIDTH - 24, 303, 1, LINE)
    c.character(
        load_character(PICTURE), 100 + step * 40, 300, zoom=3, half=60, height=78
    )
    c.outlined(390, 110, "역전!", SIZE_MOMENT, ACCENT)
    name_tag(c, 610, 320, 236, owner="민지", name="단풍이", rank="1위", accent=True)
    exp_bar(c, 490, 730, 400, 0.5, ACCENT)
    return c.image


@pytest.fixture(scope="module")
def moving() -> list[Image.Image]:
    return [_frame(step) for step in range(13)]


def _times(data: bytes) -> list[int]:
    frames = ImageSequence.Iterator(Image.open(io.BytesIO(data)))
    return [round(frame.info["duration"]) for frame in frames]


def test_plays_once_and_holds_the_last_frame(moving):
    data = play_once(moving, [80] * 13, motion=True)
    assert data.startswith(b"GIF")
    assert _times(data) == [80] * 12 + [655_350]
    assert b"NETSCAPE" not in data  # 반복 정보
    assert len(data) <= 1_000_000


def test_token_colors_do_not_drift(moving):
    data = Image.open(io.BytesIO(play_once(moving, [80] * 13, motion=True)))
    for number, original in ((0, moving[0]), (12, moving[12])):
        data.seek(number)
        shown = data.convert("RGB")
        spots = {
            color: next(
                (x, y)
                for y in range(original.height)
                for x in range(original.width)
                if original.getpixel((x, y)) == color
            )
            for color in (PANEL, ACCENT)
        }
        assert {color: shown.getpixel(at) for color, at in spots.items()} == {
            color: color for color in spots
        }
        corner = shown.crop((0, 0, 40, 40)).getcolors()
        assert corner == [(1600, PANEL)]


def test_drawing_fits_the_budget(moving):
    """1초 예산. 다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    spent = []
    for _ in range(3):
        start = time.process_time()
        play_once(moving, [80] * 13, motion=True)
        spent.append(time.process_time() - start)
    assert min(spent) < 1


def test_same_frames_become_one(moving):
    a, b, c = moving[:3]
    data = play_once([a, a, b, c, c], [50, 60, 70, 80, 90], motion=True)
    assert _times(data) == [110, 70, 655_350]
    assert _times(play_once([a, a], [50, 60], motion=True)) == [655_350]


def test_motion_off_is_the_last_frame_as_png(moving):
    data = play_once(moving, [80] * 13, motion=False)
    assert data.startswith(b"\x89PNG") and len(data) <= 300_000
    shown = Image.open(io.BytesIO(data)).convert("RGB")
    assert shown.size == moving[-1].size
    assert shown.getpixel((0, 0)) == PANEL
    gif = Image.open(io.BytesIO(play_once(moving[-1:], [80], motion=True)))
    assert shown.tobytes() == gif.convert("RGB").tobytes()


def test_every_frame_has_a_time(moving):
    with pytest.raises(ValueError):
        play_once(moving, [80] * 12, motion=True)
