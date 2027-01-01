"""내 캐릭터 전투력 카드 (ADR-0033) — 순위별 표정·걷기 프레임·GIF 렌더."""

from __future__ import annotations

import io
from itertools import pairwise
from types import SimpleNamespace

import pytest
from PIL import Image

from maple_mate.bot.canvas import (
    SCALE,
    WIDTH,
    Canvas,
    load_character,
    span,
)
from maple_mate.bot.spec_card import Climber, render_spec_card
from maple_mate.character import motion
from maple_mate.character.commands import rank_emotions
from maple_mate.nexon.errors import ErrorClass, NexonAPIError

from .card_helpers import painted, text_boxes, texts

_RED = (200, 30, 30)


def _frame(shift: int = 0) -> bytes:
    image = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    image.paste((*_RED, 255), (130 + shift, 140, 170 + shift, 200))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


_WALK = [_frame(i) for i in range(4)]


def _climber(name="닉", frames=_WALK, **kwargs) -> Climber:
    given = {"world": "", "power_text": "1억", "gap": "−3만"} | kwargs
    return Climber(name, frames=frames, **given)


def _card(*climbers: Climber) -> bytes:
    return render_spec_card(climbers, frame_ms=180)


def _open(card: bytes) -> Image.Image:
    return Image.open(io.BytesIO(card))


@pytest.mark.parametrize(
    ("count", "emotions"),
    [
        (1, ["E09"]),
        (2, ["E09", "E02"]),  # 둘이면 진 쪽도 웃는다
        (3, ["E09", "E01", "E02"]),
        (4, ["E09", "E01", "E02", "E02"]),
        (5, ["E09", "E01", "E02", "E07", "E03"]),  # 우는 표정은 5명일 때만
    ],
)
def test_rank_emotions(count, emotions):
    assert rank_emotions(count) == emotions


@pytest.mark.parametrize("count", [1, 3, 5])
def test_card_walks_and_loops(count):
    image = _open(_card(*[_climber()] * count))
    image.load()
    assert image.n_frames == 4 and image.info["duration"] == 180
    assert image.info["loop"] == 0


def test_card_is_still_without_motion():
    image = _open(render_spec_card([_climber()] * 3, frame_ms=180, motion=False))
    assert image.n_frames == 1


def test_the_character_name_is_the_big_name(monkeypatch):
    """모두 내 캐릭터라 별명이 없다. 챌린저스 캐릭터만 월드를 덧붙인다."""
    drawn = texts(monkeypatch)
    _card(_climber("가나"), _climber("다라", world="챌린저스2"), _climber("마바"))
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["가나"] == size["다라"] > size["챌린저스2"] and "전투력" in size
    drawn.clear()
    _card(_climber("가나"), _climber("다라", world="챌린저스2"))
    assert {"1위", "2위 · 챌린저스2"} <= {value for value, *_ in drawn}


@pytest.mark.parametrize(
    ("count", "shown"),
    [(2, {"−3만"}), (3, {"−3만"}), (4, set()), (5, set())],
)
def test_gap_is_written_up_to_three(monkeypatch, count, shown):
    drawn = texts(monkeypatch)
    _card(_climber(gap=""), *[_climber()] * (count - 1))
    assert {value for value, *_ in drawn if "−" in value} == shown


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_long_words_stay_apart(monkeypatch, count):
    """가장 긴 이름과 전투력."""
    boxes = text_boxes(monkeypatch)
    big = "1234억 5678만"
    _card(*[_climber("W" * 12, (), power_text=big, world="챌린저스2")] * count)
    [name] = {value for value, *_ in boxes if value.startswith("W")}
    for word in ("1234", "5678", name):
        found = sorted({box for value, box, _ in boxes if value == word})
        assert len(found) == count
        assert found[0][0] >= 0 and found[-1][2] <= WIDTH * SCALE
        for left, right in pairwise(found):
            assert left[2] < right[0]


def test_missing_or_broken_picture_becomes_silhouette():
    mixed = [_climber(), _climber(frames=()), _climber(frames=[b"broken"] * 4)]
    assert _open(_card(*mixed)).n_frames == 4
    alone = [_climber(frames=()), _climber(frames=(), gap="")]
    assert _open(_card(*alone)).is_animated is False


def test_unknown_power_and_odd_names_do_not_break():
    people = [
        _climber(name="LongNickName🍁", power_text="—", gap=""),
        _climber(name="🍁", power_text="—", gap=""),
    ]
    _open(_card(*people))


def test_load_character_rejects_empty_and_broken():
    empty = io.BytesIO()
    Image.new("RGBA", (300, 300)).save(empty, "PNG")
    assert load_character(None) is None
    assert load_character(b"nope") is None
    assert load_character(empty.getvalue()) is None
    assert load_character(_frame()) is not None


def test_ornament_outside_the_kept_width_does_not_lift_the_character():
    low = Image.open(io.BytesIO(_frame()))
    low.paste((0, 0, 0, 255), (20, 220, 40, 250))
    assert span([low], 48) == (140, 200)


def test_face_off_center_becomes_silhouette():
    shifted = Image.new("RGBA", (300, 300))
    shifted.paste((*_RED, 255), (10, 140, 50, 200))
    canvas, expected = Canvas(64, 64), Canvas(64, 64)
    canvas.face(shifted, 32, 32, 30)
    expected.face(None, 32, 32, 30)
    assert canvas.image.tobytes() == expected.image.tobytes()


def _hat(top: int) -> Image.Image:
    """top 까지 올라오는 빨간 모자를 쓴 파란 몸."""
    image = Image.new("RGBA", (300, 300))
    image.paste((30, 30, 200, 255), (130, 140, 170, 200))
    image.paste((*_RED, 255), (140, top, 160, top + 6))
    return image


@pytest.mark.parametrize("top", [130, 60, 20])
def test_a_tall_hat_is_never_cut(top):
    """자리를 넘으면 자르지 않고 캐릭터를 줄인다."""
    canvas = Canvas(300, 300)
    canvas.character(_hat(top), 150, 280, zoom=3, room=220)
    left, high, right, low = painted(canvas.image, _RED)
    assert high >= 280 - 220 - 1
    _, _, _, floor = painted(canvas.image, (30, 30, 200))
    assert floor == pytest.approx(280, abs=1)
    tall = 200 - top
    assert (right - left) == pytest.approx(20 * min(3, 220 / tall), abs=1)


@pytest.mark.parametrize("top", [100, 80])
def test_a_small_face_holds_the_whole_head(top):
    canvas = Canvas(64, 64)
    canvas.face(_hat(top), 32, 32, 30)
    assert painted(canvas.image, _RED) is not None


async def test_walk_frames_is_all_or_nothing():
    urls: list[str] = []

    async def fetch_image(url, **kwargs):
        urls.append(url)
        if fail and "A02.2" in url:
            raise NexonAPIError(
                "IMAGE_FETCH", "x", http_status=None, error_class=ErrorClass.TIMEOUT
            )
        return b"PNG"

    nexon = SimpleNamespace(fetch_image=fetch_image)
    fail = False
    assert await motion.walk_frames(nexon, "https://img/a", "E03") == [b"PNG"] * 4
    assert all("emotion=E03" in u and "wmotion=W04" in u for u in urls)
    fail = True
    assert await motion.walk_frames(nexon, "https://img/a", "E03") == []
    assert await motion.walk_frames(nexon, None, "E03") == []
