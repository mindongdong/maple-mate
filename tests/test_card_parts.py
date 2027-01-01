"""카드 공통 부품 (#295) — 이름표, 제목 줄, 경험치 막대, 한 번 움직이고 멈추는 그림."""

from __future__ import annotations

import io
import time
from itertools import combinations

import pytest
from PIL import Image

from maple_mate.bot.canvas import (
    ACCENT,
    GOLD,
    MUTED,
    NAME,
    PAD,
    SCALE,
    SIZE_MOMENT,
    TRACK,
    WIDTH,
    Canvas,
    load_character,
)
from maple_mate.bot.card_parts import (
    corner_badge,
    exp_bar,
    hop_in_turn,
    hop_once,
    moment_stage,
    name_tag,
    play_once,
    title_row,
)

from .card_helpers import (
    PICTURE,
    far,
    frames,
    painted,
    tall,
    text_boxes,
    texts,
    zooms,
)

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
    name_tag(Canvas(WIDTH, 120), 390, 40, room, **person)
    return [(value, size, color) for value, _, _, size, color in drawn]


def test_owner_is_big_and_character_is_small(monkeypatch):
    owner, name = _tag(monkeypatch, owner="지우", name="돌의정령")
    assert (owner[0], owner[2], name[0], name[2]) == ("지우", NAME, "돌의정령", MUTED)
    assert owner[1] > name[1]


@pytest.mark.parametrize("rank", [1, 2, 3, 4, 120])
def test_the_first_three_have_a_medal_and_the_rest_a_number(monkeypatch, rank):
    medals = []
    monkeypatch.setattr(
        Canvas, "medal", lambda self, x, y, r, rank: medals.append(rank)
    )
    words = [v for v, *_ in _tag(monkeypatch, owner="서준", name="핑크빈", rank=rank)]
    assert medals == ([rank] if rank <= 3 else [])
    assert (str(rank) in words) is (rank > 3)


@pytest.mark.parametrize(
    ("person", "shown"),
    [
        ({"owner": "단풍이", "name": "단풍이"}, ["단풍이"]),
        ({"owner": "민지", "name": "단풍이"}, ["민지", "단풍이"]),
        # 별명이 없거나 그릴 수 없으면 캐릭터 이름을 크게 쓴다
        ({"owner": "🔥", "name": "단풍이"}, ["단풍이"]),
        ({"owner": "", "name": "단풍이"}, ["단풍이"]),
        ({"owner": "민지", "name": "🔥"}, ["민지"]),
    ],
)
def test_same_name_is_written_once(monkeypatch, person, shown):
    assert [value for value, *_ in _tag(monkeypatch, **person)] == shown


@pytest.mark.parametrize("rank", [0, 1, 120])
def test_long_names_stay_in_a_narrow_room(monkeypatch, rank):
    boxes = text_boxes(monkeypatch)
    name_tag(
        Canvas(WIDTH, 120), 390, 40, 200, owner=LONG, name=LONG[::-1] * 2, rank=rank
    )
    if rank == 1:  # 메달 안의 숫자는 메달과 겹친다
        boxes = [one for one in boxes if one[0] != "1"]
    _apart(boxes, 289, 491)
    assert sum(value.endswith("…") for value, *_ in boxes) == 2


# ── 제목 줄 ─────────────────────────────────────────────────────────────────


def test_title_row_order(monkeypatch):
    boxes = text_boxes(monkeypatch)
    title_row(Canvas(WIDTH, 64), "강화 운", challengers=True, note="최근 7일", count=13)
    ordered = [value for value, box, _ in sorted(boxes, key=lambda b: b[1][0])]
    assert ordered == ["강화 운", "챌린저스", "최근 7일", "13명"]
    assert boxes[0][1][0] >= (PAD - 1) * SCALE


@pytest.mark.parametrize("note", ["최근 7일 · 재미로 봐요", "재미로 봐요 " * 20])
def test_full_title_row_stays_apart(monkeypatch, note):
    boxes = text_boxes(monkeypatch)
    c = Canvas(WIDTH, 64)
    title_row(c, "전투력 전체 순위", challengers=True, note=note, count=20, stale=True)
    _apart(boxes, PAD - 1, WIDTH - PAD)
    values = {value for value, *_ in boxes}
    assert {"전투력 전체 순위", "챌린저스", "20명", STALE} <= values


def test_note_is_cut_first_and_then_dropped(monkeypatch):
    boxes = text_boxes(monkeypatch)
    c = Canvas(WIDTH, 64)
    title_row(c, "전투력", note="아주 긴 덧붙이는 말 " * 9, stale=True)
    assert any(value.endswith("…") for value, *_ in boxes)
    boxes.clear()
    title_row(c, "가" * 30, note="덧붙이는 말", stale=True)
    assert [value for value, *_ in boxes] == [STALE, "가" * 30]


def test_corner_badge_ends_at_the_card_margin(monkeypatch):
    drawn = []
    monkeypatch.setattr(Canvas, "box", lambda self, *box, **_: drawn.append(box))
    left = corner_badge(Canvas(WIDTH, 64), "챌린저스")
    assert (drawn[0][0], drawn[0][2]) == (left, WIDTH - PAD)


# ── 경험치 막대 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("ratio", "length"), [(0, 0), (0.01, 5), (0.5, 100), (1, 200), (1.2, 200)]
)
def test_exp_bar_stays_on_its_track(monkeypatch, ratio, length):
    drawn = []
    monkeypatch.setattr(Canvas, "box", lambda self, *box, **_: drawn.append(box))
    exp_bar(Canvas(300, 60), 50, 250, 20, ratio, ACCENT)
    track, *filled = drawn
    assert (track[0], track[2], track[5]) == (50, 250, TRACK)
    assert [(x1, x2 - x1) for x1, _, x2, *_ in filled] == (
        [(50, length)] if length else []
    )
    assert all(set(fill) == set(ACCENT) for *_, fill in filled)


# ── 작은 도형 ───────────────────────────────────────────────────────────────


def test_a_star_is_where_it_is_asked():
    c = Canvas(100, 100)
    c.star(30, 30, 10, ACCENT[0])
    x1, y1, x2, y2 = painted(c.image, ACCENT[0])
    assert 19 <= x1 < x2 <= 41 and 19 <= y1 < y2 <= 41


@pytest.mark.parametrize("rank", [1, 2, 3])
def test_a_medal_is_round_and_the_three_differ(rank):
    c = Canvas(100, 100)
    empty = c.image.copy()
    c.medal(50, 50, 20, rank)
    assert far(c.image.crop((0, 0, 40, 40)), empty.crop((0, 0, 40, 40))) == 0
    others = []
    for other in {1, 2, 3} - {rank}:
        d = Canvas(100, 100)
        d.medal(50, 50, 20, other)
        others.append(far(c.image, d.image))
    assert min(others) > 30


# ── 한 번 움직이고 멈추는 그림 ──────────────────────────────────────────────


def _frame(step: int) -> Canvas:
    """소식 카드만 한 780×460. 캐릭터가 움직이고 글은 그대로다."""
    c = Canvas(WIDTH, 460, ((390, 130, 300, 0.2),))
    title_row(c, "레벨", challengers=True)
    c.hair(PAD, WIDTH - PAD, 300)
    c.character(load_character(PICTURE), 100 + step * 40, 300, zoom=3, room=220)
    c.text(390, 150, "역전", SIZE_MOMENT, ACCENT[:2], bold=True, anchor="ms")
    name_tag(c, 610, 340, 236, owner="민지", name="단풍이", rank=1)
    exp_bar(c, 490, 730, 400, 0.5, GOLD)
    return c


@pytest.fixture(scope="module")
def moving() -> list[Canvas]:
    return [_frame(step) for step in range(13)]


def test_plays_once_and_holds_the_last_frame(moving):
    data = play_once(moving, [80] * 13, motion=True)
    picture = Image.open(io.BytesIO(data))
    assert picture.format == "WEBP" and picture.info["loop"] == 1
    shown = frames(data)
    assert len(shown) == 13 and {ms for _, ms in shown[:-1]} == {80}
    assert far(shown[-1][0].reduce(4), moving[-1].image.reduce(4)) < 40
    assert len(data) <= 1_000_000


def test_drawing_fits_the_budget(moving):
    """1초 예산. 다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    spent = []
    for _ in range(3):
        start = time.process_time()
        play_once(moving, [80] * 13, motion=True)
        spent.append(time.process_time() - start)
    assert min(spent) < 1


def test_motion_off_is_the_last_frame(moving):
    data = play_once(moving, [80] * 13, motion=False)
    [(shown, _)] = frames(data)
    assert len(data) <= 300_000 and shown.size == moving[-1].image.size
    assert data == play_once(moving[-1:], [80], motion=True) == moving[-1].still()


@pytest.mark.parametrize("stand, jump", [(112, 128), (128, 112)])
def test_the_size_stays_while_hopping(monkeypatch, stand, jump):
    """높이를 넘는 모자를 써도 뛰는 동안 몸이 커지거나 작아지지 않는다 (PR 382 검토)."""
    drawn = zooms(monkeypatch)
    hop_once(moment_stage(), tall(stand), tall(jump), motion=True)
    people = [(210, tall(stand), tall(jump)), (570, tall(jump), tall(stand))]
    hop_in_turn(Canvas(WIDTH, 400), people, 307, zoom=3, room=236, motion=True)
    assert len(drawn) == 3 and all(len(used) == 1 for used in drawn.values())
