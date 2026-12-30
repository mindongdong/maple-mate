"""새 친구 카드 (#301) — 걸어 들어와 한 번 폴짝, 첫 장부터 있는 글, 긴 이름과 빠진 그림."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageChops, ImageSequence

from maple_mate.bot.canvas import (
    ACCENT,
    NAME,
    PANEL,
    SIZE_MOMENT,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.newcomer_card import render_newcomer

from .card_helpers import PICTURE, opened, texts

_WORDS = (300, 60, 756, 240)


def _card(name="민지", character="단풍이", **kwargs) -> bytes:
    given = {"image": PICTURE, "walk": [PICTURE] * 4, "jump": PICTURE, "motion": True}
    return render_newcomer(name, character, 288, **given | kwargs)


def _body(frame: Image.Image) -> tuple[int, ...]:
    """캐릭터를 감싸는 네모(실제 픽셀)."""
    body = frame.crop((0, 0, 580, 632))
    apart = ImageChops.difference(body, Image.new("RGB", body.size, PANEL))
    return apart.point(lambda v: 255 * (v > 12)).getbbox()


def test_what_is_written(monkeypatch):
    drawn = texts(monkeypatch)
    assert opened(_card(motion=False)).size == (1560, 632)
    assert [(text, size, color) for text, _, _, size, color in drawn] == [
        ("새 친구", SIZE_TITLE, ACCENT),
        ("민지", SIZE_MOMENT, NAME),
        ("단풍이 · Lv.288", SIZE_TITLE, TEXT),
    ]


def test_walks_in_from_the_left_hops_once_and_stops():
    data = _card()
    picture = Image.open(io.BytesIO(data))
    frames, times = [], []
    for frame in ImageSequence.Iterator(picture):
        frames.append(frame.convert("RGB"))
        times.append(frame.info["duration"])
    assert picture.format == "GIF" and b"NETSCAPE" not in data
    assert len(frames) <= 13 and 1300 <= sum(times[:-1]) <= 1600
    assert times[-1] > 600_000 and len(data) <= 1_000_000
    boxes = [_body(frame) for frame in frames]
    rights = [right for _, _, right, _ in boxes]
    assert rights[:9] == sorted(rights[:9]) and rights[0] < rights[8]
    bottoms = [bottom for *_, bottom in boxes]
    assert len(set(bottoms[:9])) == 1  # 걷는 동안 발이 바닥에 있다
    assert min(bottoms[9:-1]) < bottoms[-1] == bottoms[0]
    # 글은 첫 장부터 그대로다
    area = [v * 2 for v in _WORDS]
    assert len({frame.crop(area).tobytes() for frame in frames}) == 1


@pytest.mark.parametrize(
    "missing", [{"walk": []}, {"jump": None}, {"jump": b"x"}, {"motion": False}]
)
def test_a_missing_picture_or_motion_off_is_the_last_frame(missing):
    data = _card(**missing)
    assert data.startswith(b"\x89PNG") and len(data) <= 300_000
    assert data == _card(motion=False)


@pytest.mark.parametrize(
    ("name", "size"), [("가" * 7, SIZE_MOMENT), ("가" * 13, SIZE_VALUE)]
)
def test_a_longer_name_is_smaller_before_it_is_cut(monkeypatch, name, size):
    drawn = texts(monkeypatch)
    _card(name, motion=False)
    assert (name, size) in [(text, used) for text, _, _, used, _ in drawn]


def test_long_names_stay_inside_and_the_level_is_never_cut(monkeypatch):
    drawn = texts(monkeypatch)
    _card("W" * 32, "W" * 24, badge="챌린저스", motion=False)
    c = Canvas(1, 1)
    badge, _, name, detail = drawn
    assert badge[0] == "챌린저스" and name[0].endswith("…")
    assert detail[0].endswith("… · Lv.288")
    assert name[1] + c.width(name[0], name[3], True) <= WIDTH - 24
    assert detail[1] + c.width(detail[0], detail[3], False) <= WIDTH - 24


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
