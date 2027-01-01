"""강화 소식 카드 (#300) — 별의 수, 등급 칸, 한 번 움직이고 멈추기, 긴 이름과 그림 없음."""

from __future__ import annotations

import time

import pytest

from maple_mate.bot.canvas import (
    ACCENT,
    DESTROY,
    GOLD,
    LEGEND,
    LINE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.card_parts import MOMENT_END, MOMENT_X
from maple_mate.bot.enhance_card import (
    EnhanceStar,
    render_destroy,
    render_legend,
    render_success,
)

from .card_helpers import (
    PICTURE,
    bodies,
    colors,
    far,
    frames,
    opened,
    text_boxes,
    texts,
    tinted,
)

TAIL = "\u00a0·\u00a0에디셔널"
_LONG = "W" * 32
_ITEM = "이름이 아주아주 길어서 카드의 한 줄에는 다 들어가지 않는 장비"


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


@pytest.mark.parametrize(
    ("kind", "big", "metal"),
    [
        ("성공", "22성 성공", GOLD),
        ("레전드리", "레전드리", LEGEND),
        ("파괴", "21성에서 파괴", DESTROY),
    ],
)
def test_each_kind_says_what_happened_in_big_words(monkeypatch, kind, big, metal):
    """색을 못 보는 사람도 큰 글로 구분한다."""
    drawn = texts(monkeypatch)
    data = {
        "성공": lambda: render_success(_star(), 22, motion=False),
        "레전드리": lambda: render_legend(_star(), TAIL, motion=False),
        "파괴": lambda: render_destroy(_star(), 21),
    }[kind]()
    assert opened(data).size == (1560, 640)
    size = {text: (size, fill) for text, *_, size, fill in drawn}
    assert big in size
    if kind == "레전드리":  # 등급 이름으로도 한 번 더 적는다
        size[big] = next((s, fill) for text, *_, s, fill in drawn if text == big)
    assert size[big][0] == max(used for used, _ in size.values())
    assert tinted(size[big][1], metal)


def test_what_is_written(monkeypatch):
    drawn = texts(monkeypatch)
    render_success(_star(), 22, motion=False)
    assert [text for text, *_ in drawn] == [
        "민지",
        "단풍이",
        "22성 성공",
        "앱솔랩스 케이프",
    ]


@pytest.mark.parametrize("count", [1, 20, 22, 25, 30])
def test_as_many_stars_as_the_news_says(stars, count):
    render_success(_star(), count, motion=False)
    assert len(stars) == count and len({y for _, y, *_ in stars}) == 1
    assert not any(color == LINE for *_, color in stars)
    assert stars[-1][3] == GOLD[0]  # 방금 붙은 별이 가장 밝다
    assert all(MOMENT_X - 3 <= x - r and x + r <= MOMENT_END for x, _, r, _ in stars)
    places = sorted(x for x, *_ in stars)
    radius = stars[0][2]
    assert all(b - a > radius * 2 for a, b in zip(places, places[1:], strict=False))


@pytest.mark.parametrize("count", [20, 21, 29])
def test_destroyed_stars_are_all_out(stars, count):
    render_destroy(_star(image=None), count)
    assert len(stars) == count and {color for *_, color in stars} == {LINE}


def test_destroy_does_not_move():
    assert len(frames(_all()["파괴"])) == 1


@pytest.mark.parametrize("kind", ["성공", "레전드리"])
def test_hops_once_and_stops(monkeypatch, kind):
    star, drawn = _star(), bodies(monkeypatch)
    if kind == "성공":
        data = render_success(star, 22, motion=True)
    else:
        data = render_legend(star, TAIL, motion=True)
    ups = [up for *_, up in drawn]
    assert ups[0] == ups[-1] == 0 and max(ups) == 20
    shown = frames(data)
    assert 800 <= sum(ms for _, ms in shown[:-1]) <= 1100
    assert len(data) <= 1_000_000
    # 글은 첫 장부터 있다
    first, last = shown[0][0], shown[-1][0]
    names = (700, 80, 1512, 380)
    assert far(first.crop(names), last.crop(names)) < 60


def test_the_last_star_lights_up(stars):
    render_success(_star(), 22, motion=True)
    moving = stars[21:]  # 앞의 스물한 개는 바탕에 한 번만 그린다
    assert [color for *_, color in moving] == [LINE, LINE, *[GOLD[0]] * 8]
    radius = [r for _, _, r, _ in moving]
    assert max(radius) > radius[-1] == pytest.approx(stars[0][2])


def test_tries_have_a_place_and_are_empty_by_default(monkeypatch):
    drawn = texts(monkeypatch)
    render_legend(_star(), TAIL, motion=False)
    before = [text for text, *_ in drawn if text]
    drawn.clear()
    render_legend(_star(), TAIL, tries="14번 만에", motion=False)
    assert [text for text, *_ in drawn if text not in before] == ["14번 만에"]


def test_motion_off_or_one_missing_picture_is_the_last_frame():
    off = render_success(_star(), 22, motion=False)
    assert len(frames(off)) == 1 and len(off) <= 300_000
    for missing in ({"jump": None}, {"image": None}, {"jump": b"broken"}):
        assert render_success(_star(**missing), 22, motion=True) == off


def test_no_picture_is_a_still_silhouette(monkeypatch):
    drawn = bodies(monkeypatch)
    for data in _all(image=None, jump=None).values():
        assert len(frames(data)) == 1
    assert [image for image, *_ in drawn] == [None] * 3


@pytest.mark.parametrize("name", ["단풍이", "🔥🔥", "단풍이 🔥"])
def test_the_same_name_is_written_once(monkeypatch, name):
    drawn = texts(monkeypatch)
    render_success(_star(name=name), 22, motion=False)
    assert [text for text, *_ in drawn].count("단풍이") == 1


@pytest.mark.parametrize("badge", [None, "챌린저스"])
def test_long_names_stay_in_their_place(monkeypatch, badge):
    boxes, drawn = text_boxes(monkeypatch), texts(monkeypatch)
    _all(name=_LONG, character=_LONG, item=_ITEM, badge=badge)
    assert all(box[2] <= (WIDTH - 24) * 2 for _, box, _ in boxes)
    names = [text for text, *_ in drawn if text.startswith("WWW")]
    assert len(names) == 3 and all(text.endswith("…") for text in names)
    items = [text for text, *_ in drawn if text.startswith("이름이")]
    assert items[0].endswith("…") and items[1].endswith("…" + TAIL)
    assert len(items) == 3
    assert ("챌린저스" in [text for text, *_ in drawn]) is bool(badge)


def test_nobody_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    _all(image=None, jump=None)
    assert not any(colors(fill) & set(ACCENT) for *_, fill in drawn)


def test_drawing_fits_the_budget():
    """1초 예산. 다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    spent = []
    for _ in range(3):
        start = time.process_time()
        render_legend(_star(), TAIL, motion=True)
        spent.append(time.process_time() - start)
    assert min(spent) < 1
