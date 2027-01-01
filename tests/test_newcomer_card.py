"""새 친구 카드 (#301) — 걸어 들어와 한 번 폴짝 뛰고 멈춘다."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image

from maple_mate.bot.canvas import ACCENT, NAME, SIZE_MOMENT, TEXT, Canvas
from maple_mate.bot.card_parts import MOMENT_CX, MOMENT_ROOM
from maple_mate.bot.newcomer_card import render_newcomer

from .card_helpers import PICTURE, bodies, far, frames, opened, tall, texts, zooms


def _card(name="민지", character="단풍이", **kwargs) -> bytes:
    given = {"image": PICTURE, "walk": [PICTURE] * 4, "jump": PICTURE, "motion": True}
    return render_newcomer(name, character, 288, **given | kwargs)


def test_what_is_written(monkeypatch):
    drawn = texts(monkeypatch)
    assert opened(_card(motion=False)).size == (1560, 640)
    assert [(text, color) for text, *_, color in drawn] == [
        ("새 친구", ACCENT[1]),
        ("민지", NAME),
        ("단풍이 · Lv.288", TEXT),
    ]
    size = {text: size for text, *_, size, _ in drawn}
    assert size["민지"] == SIZE_MOMENT == max(size.values())


def test_walks_in_from_the_left_hops_once_and_stops(monkeypatch):
    drawn = bodies(monkeypatch)
    data = _card()
    places = [x for _, x, _ in drawn]
    ups = [up for *_, up in drawn]
    assert places[:9] == sorted(set(places)) and places[0] < places[8] == MOMENT_CX
    assert ups[:9] == [0] * 9 and max(ups[9:]) > 0 == ups[-1]
    assert Image.open(io.BytesIO(data)).info["loop"] == 1
    shown = frames(data)
    assert len(shown) == 13 and 1300 <= sum(ms for _, ms in shown[:-1]) <= 1600
    assert len(data) <= 1_000_000
    # 글은 첫 장부터 그대로다
    area = (700, 120, 1512, 480)
    assert all(far(shown[0][0].crop(area), one.crop(area)) < 60 for one, _ in shown)


def test_the_size_stays_all_the_way(monkeypatch):
    drawn = zooms(monkeypatch)
    _card(image=tall(112), walk=[tall(118)] * 4, jump=tall(125))
    assert len(set().union(*drawn.values())) == 1


@pytest.mark.parametrize(
    "missing", [{"walk": []}, {"jump": None}, {"jump": b"x"}, {"motion": False}]
)
def test_a_missing_picture_or_motion_off_is_the_last_frame(missing):
    data = _card(**missing)
    assert len(frames(data)) == 1 and len(data) <= 300_000
    assert data == _card(motion=False)


def test_a_longer_name_is_smaller_before_it_is_cut(monkeypatch):
    drawn = texts(monkeypatch)
    names = ["가" * 6, "가" * 9, "가" * 12]
    for name in names:
        _card(name, motion=False)
    sizes = [size for text, *_, size, _ in drawn if text in names]
    assert len(sizes) == 3 and sizes == sorted(set(sizes), reverse=True)


def test_long_names_stay_inside_and_the_level_is_never_cut(monkeypatch):
    drawn = texts(monkeypatch)
    _card("W" * 32, "W" * 24, badge="챌린저스", motion=False)
    c = Canvas(1, 1)
    badge, _, name, detail = drawn
    assert badge[0] == "챌린저스" and name[0].endswith("…")
    assert detail[0].endswith("… · Lv.288")
    assert c.width(name[0], name[3], True) <= MOMENT_ROOM
    assert c.width(detail[0], detail[3], False) <= MOMENT_ROOM


@pytest.mark.parametrize("name", ["단풍이", "🔥🔥"])
def test_the_same_name_is_written_once(monkeypatch, name):
    drawn = texts(monkeypatch)
    _card(name, motion=False)
    assert [text for text, *_ in drawn] == ["새 친구", "단풍이", "Lv.288"]


def test_drawing_fits_the_budget():
    spent = []
    for _ in range(3):
        start = time.process_time()
        _card()
        spent.append(time.process_time() - start)
    assert min(spent) < 1
