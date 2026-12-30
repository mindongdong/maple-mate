"""강화 소식 카드 (#300) — 별의 수, 등급 칸, 한 번 움직이고 멈추기, 긴 이름과 그림 없음."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageSequence

from maple_mate.bot.canvas import (
    ACCENT,
    DARK,
    GRADE_COLORS,
    LINE,
    MUTED,
    NAME,
    PANEL,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    STAND,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.enhance_card import (
    EnhanceStar,
    render_destroy,
    render_legend,
    render_success,
)
from maple_mate.bot.tokens import COLOR

from .card_helpers import PICTURE, opened, painted, texts

GOLD, GREEN, RED = COLOR["starforce"], COLOR["potential"], COLOR["destroy"]
UNIQUE, LEGEND = GRADE_COLORS["유니크"], GRADE_COLORS["레전드리"]
TAIL = "\u00a0·\u00a0에디셔널"
_LONG = "W" * 32
_ITEM = "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비"
_AFTER = (427, 170, 543, 208)  # 레전드리 칸


def _star(**kwargs) -> EnhanceStar:
    given = {
        "name": "민지",
        "character": "단풍이",
        "item": "앱솔랩스 케이프",
        "image": PICTURE,
        "jump": PICTURE,
    }
    return EnhanceStar(**given | kwargs)


def _all(**kwargs) -> dict[str, bytes]:
    given = {"badge": None} | kwargs
    star = _star(**{k: v for k, v in given.items() if k != "badge"})
    badge = given["badge"]
    return {
        "성공": render_success(star, 22, badge=badge, motion=True),
        "레전드리": render_legend(star, TAIL, badge=badge, motion=True),
        "파괴": render_destroy(star, 21, badge=badge),
    }


def _frames(data: bytes) -> list[Image.Image]:
    picture = Image.open(io.BytesIO(data))
    return [frame.convert("RGB") for frame in ImageSequence.Iterator(picture)]


@pytest.fixture
def stars(monkeypatch) -> list[tuple]:
    """그린 별을 (x, y, 반지름, 색) 으로 모은다."""
    drawn: list[tuple] = []
    original = Canvas.star

    def star(self, cx, cy, r, fill):
        drawn.append((cx, cy, r, fill))
        original(self, cx, cy, r, fill)

    monkeypatch.setattr(Canvas, "star", star)
    return drawn


def test_each_kind_says_what_happened_in_big_words(monkeypatch):
    """색을 못 보는 사람도 큰 글과 가운데 그림으로 구분한다."""
    drawn = texts(monkeypatch)
    for data in _all().values():
        assert opened(data).size == (1560, 632)
    big = [(text, color) for text, _, _, size, color in drawn if size == SIZE_MOMENT]
    assert big == [("★ 22성", GOLD), ("레전드리!", GREEN), ("21성에서 파괴", RED)]


def test_what_is_written(monkeypatch):
    drawn = texts(monkeypatch)
    render_success(_star(), 22, motion=False)
    assert [(text, size, color) for text, _, _, size, color in drawn] == [
        ("민지", SIZE_NAME, NAME),
        ("단풍이", SIZE_BODY, MUTED),
        ("★ 22성", SIZE_MOMENT, GOLD),
        ("앱솔랩스 케이프", SIZE_TITLE, TEXT),
    ]


@pytest.mark.parametrize("count", [20, 22, 25, 30])
def test_as_many_stars_as_the_news_says(stars, count):
    data = render_success(_star(), count, motion=False)
    shown = {(x, y) for x, y, _, color in stars if color == GOLD}
    assert len(shown) == count and len({y for _, y in shown}) == 2
    assert all(r == 12 for *_, r, _ in stars)
    left, top, right, bottom = painted(opened(data), GOLD, (280, 160, WIDTH, 240))
    assert 299 <= left and right <= WIDTH - 24 and 163 <= top and bottom <= 221


@pytest.mark.parametrize("count", [20, 21, 29])
def test_destroyed_stars_are_all_out_and_red_is_only_the_big_words(stars, count):
    image = opened(render_destroy(_star(image=None), count))
    assert len({(x, y) for x, y, *_ in stars}) == len(stars) == count
    assert {color for *_, color in stars} == {STAND}
    left, top, right, bottom = painted(image, RED)
    assert left >= 296 and right <= WIDTH - 24 and 80 < top and bottom < 150


def test_destroy_does_not_move():
    assert _all()["파괴"].startswith(b"\x89PNG")


@pytest.mark.parametrize("kind", ["성공", "레전드리"])
def test_moves_once_and_stops(kind):
    data = _all()[kind]
    picture = Image.open(io.BytesIO(data))
    times = [frame.info["duration"] for frame in ImageSequence.Iterator(picture)]
    assert picture.format == "GIF" and b"NETSCAPE" not in data
    assert 800 <= sum(times[:-1]) <= 1100 and times[-1] > 600_000
    assert len(data) <= 1_000_000


@pytest.mark.parametrize("kind", ["성공", "레전드리"])
def test_words_are_there_from_the_first_frame(kind):
    """움직이는 것은 캐릭터와 마지막 별, 레전드리 칸뿐이다."""
    first, *_, last = _frames(_all()[kind])
    for box in ((300, 40, 756, 160), (300, 240, 756, 300), (300, 170, 400, 208)):
        area = [v * 2 for v in box]
        assert first.crop(area).tobytes() == last.crop(area).tobytes()
        assert painted(first, PANEL, box) is not None


def test_the_last_star_lights_up():
    first, *_, last = _frames(_all()["성공"])
    box = (470, 194, 496, 222)  # 스물두 번째 별
    assert painted(first, LINE, box) and not painted(first, GOLD, box)
    assert painted(last, GOLD, box) and not painted(last, LINE, box, near=2)


def test_the_legendary_box_fills_from_the_left():
    frames = _frames(_all()["레전드리"])
    middle = (430, 203, 540, 204)  # 글자 아래의 한 줄
    filled = [painted(frame, LEGEND, middle) for frame in frames]
    widths = [box[2] - box[0] if box else 0 for box in filled]
    assert widths[0] == 0 and widths == sorted(widths) and widths[-1] == 110
    # 찬 곳의 글자는 어둡고 아직인 곳은 초록이라 늘 읽힌다
    assert painted(frames[0], LEGEND, (445, 175, 525, 203))
    assert painted(frames[-1], DARK, (445, 175, 525, 203))
    assert painted(frames[0], UNIQUE, (300, 170, 392, 208)) == (300, 170, 392, 208)


def test_tries_have_a_place_and_are_empty_by_default(monkeypatch):
    drawn = texts(monkeypatch)
    render_legend(_star(), TAIL, motion=False)
    before = [text for text, *_ in drawn]
    drawn.clear()
    render_legend(_star(), TAIL, tries="14번 만에", motion=False)
    [added] = [row for row in drawn if row[0] not in before]
    assert added == ("14번 만에", 560, 189, SIZE_TITLE, TEXT)


def test_motion_off_or_one_missing_picture_is_the_last_frame():
    off = render_success(_star(), 22, motion=False)
    assert off.startswith(b"\x89PNG") and len(off) <= 300_000
    assert painted(opened(off), LINE, (300, 160, 500, 222), near=2) is None
    for missing in ({"jump": None}, {"image": None}, {"jump": b"broken"}):
        data = render_success(_star(**missing), 22, motion=True)
        assert opened(data).tobytes() == opened(off).tobytes()


def test_no_picture_is_a_still_silhouette():
    for data in _all(image=None, jump=None).values():
        assert data.startswith(b"\x89PNG")
        assert painted(opened(data), COLOR["silhouette"], (0, 60, 296, 296))


@pytest.mark.parametrize("name", ["단풍이", "🔥🔥", "단풍이 🔥"])
def test_the_same_name_is_written_once(monkeypatch, name):
    drawn = texts(monkeypatch)
    render_success(_star(name=name), 22, motion=False)
    assert [text for text, *_ in drawn].count("단풍이") == 1
    assert drawn[0][0] == "단풍이" and drawn[0][3] == SIZE_NAME


@pytest.mark.parametrize("badge", [None, "챌린저스"])
def test_long_names_stay_in_their_place(monkeypatch, badge):
    drawn = texts(monkeypatch)
    _all(name=_LONG, character=_LONG, item=_ITEM, badge=badge)
    c = Canvas(1, 1)
    pill = WIDTH - 24 - c.pill_width("챌린저스", SIZE_BODY)
    names = [row for row in drawn if row[0].startswith("WWW")]
    assert len(names) == 3 and all(text.endswith("…") for text, *_ in names)
    for text, x, _, size, _ in names:
        assert x + c.width(text, size, True) <= (pill if badge else WIDTH - 24)
    items = [text for text, *_ in drawn if text.startswith("이름이")]
    assert items[0].endswith("…") and items[1].endswith("…" + TAIL)
    assert len(items) == 3
    assert ("챌린저스" in [text for text, *_ in drawn]) is bool(badge)


def test_a_short_character_name_fills_what_is_left(monkeypatch):
    drawn = texts(monkeypatch)
    render_success(_star(name="가" * 13, character="단풍이"), 22, motion=False)
    assert [text for text, *_ in drawn][:2] == ["가" * 13, "단풍이"]


def test_nobody_is_orange():
    for data in _all(image=None, jump=None).values():
        assert painted(opened(data), ACCENT) is None


def test_drawing_fits_the_budget():
    """1초 예산. 다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    spent = []
    for _ in range(3):
        start = time.process_time()
        render_legend(_star(), TAIL, motion=True)
        spent.append(time.process_time() - start)
    assert min(spent) < 1
