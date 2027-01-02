"""일정 카드 (#415) — 누가 오는지 세우고, 빈자리는 점선으로 두고, 시작하면 걷는다."""

from __future__ import annotations

import io
import time
from datetime import UTC, datetime

import pytest
from PIL import Image

from maple_mate.bot import canvas
from maple_mate.bot.canvas import ACCENT, PAD, WIDTH, Canvas
from maple_mate.bot.plan_card import Member, plan_alt, render_plan
from scripts.card_gallery import masked

from .card_helpers import (
    PICTURE,
    bodies,
    colors,
    far,
    frames,
    opened,
    painted,
    text_boxes,
    texts,
    zooms,
)

SEREN = "하드 세렌 약속"
TUESDAY = datetime(2027, 1, 5, 12, 30, tzinfo=UTC)  # 한국은 오후 9:30
LONG = "WWMMWWMMWWMM"


def _walk() -> list[bytes]:
    """장마다 조금씩 옮긴 그림."""
    shown = []
    for i in range(4):
        image, out = Image.new("RGBA", (300, 300)), io.BytesIO()
        image.paste((200, 30, 30, 255), (130 + i * 6, 130, 170 + i * 6, 200))
        image.save(out, "PNG")
        shown.append(out.getvalue())
    return shown


WALK = _walk()


def _people(count: int, **kwargs) -> list[Member]:
    given = {"image": PICTURE} | kwargs
    return [Member(f"별명{i}", f"이름{i}", **given) for i in range(count)]


def _plan(people, *, title=SEREN, at=TUESDAY, **kwargs) -> bytes:
    return render_plan(title, at, people, **{"frame_ms": 180} | kwargs)


@pytest.fixture
def seats(monkeypatch) -> list[float]:
    """점선 빈자리의 x."""
    drawn, original = [], Canvas.seat

    def seat(self, cx, floor, *, zoom):
        drawn.append(cx)
        original(self, cx, floor, zoom=zoom)

    monkeypatch.setattr(Canvas, "seat", seat)
    return drawn


@pytest.fixture
def faces(monkeypatch) -> list[tuple]:
    """얼굴 줄의 (그림이 있는지, x, y, 반지름)."""
    drawn, original = [], Canvas.face

    def face(self, image, x, y, radius, ring=None):
        drawn.append((image is not None, x, y, radius))
        original(self, image, x, y, radius, ring)

    monkeypatch.setattr(Canvas, "face", face)
    return drawn


# ── 선 사람과 빈자리 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [1, 3, 6])
def test_empty_seats_follow_the_people(monkeypatch, seats, count):
    drawn, stood = texts(monkeypatch), bodies(monkeypatch)
    _plan(_people(count), capacity=6)
    words = [value for value, *_ in drawn]
    assert words[0] == SEREN
    assert {"9:30", "1월 5일 화요일", f"{count}/6명"} <= set(words)
    assert {"별명0", "이름0"} <= set(words)
    places = [x for _, x, _ in stood]
    assert len(places) == count and len(seats) == 6 - count
    assert [*places, *seats] == sorted([*places, *seats])


def test_an_open_plan_has_no_seats(monkeypatch, seats):
    drawn, stood = texts(monkeypatch), bodies(monkeypatch)
    _plan(_people(4), title="길드 플래그 레이스")
    assert "4명" in [value for value, *_ in drawn]
    assert len(stood) == 4 and not seats


@pytest.mark.parametrize("image", [None, b"broken"])
def test_a_friend_without_a_picture_wears_the_hood(monkeypatch, image):
    """키가 없거나 그림을 못 받은 친구. 캐릭터 이름이 없으면 별명만 쓴다."""
    hoods, original = [], Canvas._silhouette

    def hood(self, cx, floor, zoom):
        hoods.append(cx)
        original(self, cx, floor, zoom)

    monkeypatch.setattr(Canvas, "_silhouette", hood)
    drawn = texts(monkeypatch)
    _plan([*_people(1), Member("수아", image=image)], capacity=6)
    assert len(hoods) == 1
    assert [value for value, *_ in drawn][-1] == "수아"


def test_a_seat_is_only_a_dashed_line():
    """두건 캐릭터와 크기가 같고 안은 비어 있다."""
    empty, seat, hood = (Canvas(200, 200, ()) for _ in range(3))
    seat.seat(100, 180, zoom=2)
    hood.character(None, 100, 180, zoom=2, room=180, shadow=False)
    bounds = []
    for one in (seat, hood):
        changed = canvas.ImageChops.difference(one.image, empty.image).convert("L")
        mask = changed.point(lambda v: 255 * (v > 24))
        bounds.append((mask.getbbox(), mask.histogram()[255]))
    (line, thin), (body, full) = bounds
    assert line[1] == body[1] and line[3] == body[3]
    assert 0 < thin < full / 10


# ── 얼굴 줄 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [7, 12, 25])
@pytest.mark.parametrize("started", [False, True])
def test_seven_or_more_are_faces(monkeypatch, seats, faces, count, started):
    drawn, stood = texts(monkeypatch), bodies(monkeypatch)
    people = [*_people(count - 1, walk=WALK), Member("수아")]
    data = _plan(people, started=started)
    assert not stood and not seats and len(frames(data)) == 1
    assert [found for found, *_ in faces] == [True] * (count - 1) + [False]
    assert all(PAD <= x - r and x + r <= WIDTH - PAD for _, x, _, r in faces)
    rows = sorted({y for _, _, y, _ in faces})
    assert len(rows) == -(-count // 6)
    words = [value for value, *_ in drawn]
    assert {f"별명{i}" for i in range(count - 1)} | {"수아"} <= set(words)
    assert not any(word.startswith("이름") for word in words)


def test_a_nickname_that_cannot_be_drawn_is_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    _plan([Member("🍁", "돌의정령"), *_people(7)])
    assert "돌의정령" in [value for value, *_ in drawn]


@pytest.mark.parametrize("count", [1, 7])
def test_someone_without_any_name_we_can_draw(monkeypatch, count):
    """별명이 이모지뿐이고 캐릭터도 없는 사람. `같이 노릴 업적` 처럼 `친구` 다."""
    drawn = texts(monkeypatch)
    _plan([*_people(count - 1), Member("🍁🍁")])
    assert [value for value, *_ in drawn][-1] == "친구"


# ── 시각 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("at", "said"),
    [
        (TUESDAY, {"오후 ", "9:30", "1월 5일 화요일"}),
        (
            datetime(2027, 1, 6, 15, 30, tzinfo=UTC),
            {"밤 ", "12:30", "1월 6일 수요일"},
        ),
        (datetime(2027, 1, 9, 3, 0, tzinfo=UTC), {"오후 ", "12:00", "1월 9일 토요일"}),
    ],
)
def test_the_time_is_korean_and_the_only_orange(monkeypatch, at, said):
    drawn = texts(monkeypatch)
    _plan(_people(2), at=at)
    assert said <= {value for value, *_ in drawn}
    orange = [(size, v) for v, *_, size, fill in drawn if colors(fill) & set(ACCENT)]
    assert {value for _, value in orange} == {word for word in said if "월" not in word}
    assert max(orange)[0] == max(size for *_, size, _ in drawn)


# ── 시작 ────────────────────────────────────────────────────────────────────


def test_everyone_walks_once_it_started(monkeypatch, seats):
    """시상대처럼 계속 걷는다. 빈자리와 인원수는 사라지고 주황이 없다."""
    drawn, size = texts(monkeypatch), zooms(monkeypatch)
    data = _plan(_people(3, walk=WALK), capacity=6, started=True)
    picture = Image.open(io.BytesIO(data))
    assert (picture.n_frames, picture.info["loop"]) == (4, 0)
    assert {ms for _, ms in frames(data)} == {180}
    words = [value for value, *_ in drawn]
    assert {"시작했어요", "1월 5일 화요일 오후 9:30"} <= set(words)
    assert len(words) == len(set(words)) and "3/6명" not in words  # 글은 한 번 그린다
    assert not any(colors(fill) & set(ACCENT) for *_, fill in drawn)
    assert not seats and all(len(zoom) == 1 for zoom in size.values())


def test_without_motion_it_is_one_step_of_the_walk():
    """`CARD_MOTION=0` 이면 시상대처럼 걷기의 둘째 장(`A02.1`)이다."""
    people = _people(2, walk=WALK)
    walking = frames(_plan(people, started=True))
    [(still, _)] = frames(_plan(people, started=True, motion=False))
    off = [far(still, frame) for frame, _ in walking]
    assert off[1] < 60 < min(off[0], off[2], off[3])


def test_who_cannot_walk_stands(monkeypatch):
    """걷는 장을 못 받았으면 서 있는 그림, 그것도 없으면 두건이다. 아무도 못 걸으면 멈춘 그림이다."""
    stood = bodies(monkeypatch)
    people = [*_people(1), *_people(1, walk=[b"broken"] * 4), Member("수아")]
    assert len(frames(_plan(people, started=True))) == 1
    assert [image is not None for image, *_ in stood] == [True, True, False]


def test_before_the_start_nobody_walks():
    assert len(frames(_plan(_people(2, walk=WALK)))) == 1


# ── 넘치는 글과 그림 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("started", [False, True])
@pytest.mark.parametrize("count", [1, 2, 3, 4, 5, 6, 7, 25])
def test_long_words_stay_inside_and_apart(monkeypatch, count, started):
    drawn = text_boxes(monkeypatch)
    at = datetime(2027, 12, 29, 13, 30, tzinfo=UTC)
    people = [Member(LONG * 2, LONG)] * count
    _plan(people, title="가" * 20, at=at, capacity=6 * (count < 7), started=started)
    boxes = [box for value, box, _ in drawn if value.strip()]
    for i, a in enumerate(boxes):
        assert 2 * PAD - 2 <= a[0] and a[2] <= 2 * (WIDTH - PAD) + 2
        for b in boxes[i + 1 :]:
            assert a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


@pytest.mark.parametrize("count", [1, 4, 6])
def test_a_big_hat_does_not_cover_the_words(count):
    hat, skin = masked(PICTURE, 60), (126, 196, 178)
    image = opened(_plan(_people(count, image=hat)))
    assert painted(image, skin, near=30)[1] >= 124


# ── 대신 읽는 글 ────────────────────────────────────────────────────────────


def test_the_words_for_who_cannot_see_it():
    people = [Member("지우", "돌의정령"), Member("수아")]
    said = plan_alt(SEREN, TUESDAY, people, capacity=6)
    assert said == (
        "일정 카드. 하드 세렌 약속, 1월 5일 화요일 오후 9:30, 2/6명. 지우, 수아"
    )
    said = plan_alt(SEREN, TUESDAY, people, capacity=6, started=True)
    assert said == (
        "일정 카드. 하드 세렌 약속, 1월 5일 화요일 오후 9:30, 시작했어요. 지우, 수아"
    )


def test_the_words_say_the_night_of_the_day():
    """그림, 글, 홈의 줄이 같은 날을 말한다."""
    at = datetime(2027, 1, 6, 15, 30, tzinfo=UTC)
    people = [Member("지우")]
    assert "1월 6일 수요일 밤 12:30" in plan_alt(SEREN, at, people)


def test_the_words_fit_in_discord():
    """첨부 그림의 설명은 1,024자까지다. 서버 별명은 32자까지다."""
    assert len(plan_alt("가" * 20, TUESDAY, [Member("가" * 32)] * 25)) <= 1024


# ── 성능 예산 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("count", "started", "seconds", "size"),
    [(6, False, 0.5, 300_000), (25, False, 0.5, 300_000), (6, True, 1, 1_000_000)],
)
def test_drawing_fits_the_budget(count, started, seconds, size):
    """다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    people, spent = _people(count, walk=[PICTURE] * 4), []
    for _ in range(3):
        began = time.process_time()
        data = _plan(people, started=started)
        spent.append(time.process_time() - began)
    assert min(spent) < seconds and len(data) <= size
