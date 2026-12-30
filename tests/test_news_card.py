"""순위 소식 카드 (#299) — 앞지르는 장면은 한 번 움직이고 멈추고, 추격과 벌리기는 전과 지금의 차이를 적는다."""

from __future__ import annotations

import io
import time
from dataclasses import replace

import pytest
from PIL import Image, ImageDraw, ImageSequence

from maple_mate.bot.canvas import (
    ACCENT,
    MUTED,
    NAME,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
)
from maple_mate.bot.level_card import Racer
from maple_mate.bot.news_card import Passing, render_gap, render_overtake

from .card_helpers import PICTURE, opened, painted, texts

RED, GREEN, BLUE = (220, 40, 40), (40, 200, 60), (60, 80, 230)
_STAGE = (0, 50, 780, 280)  # 캐릭터가 서는 곳
_WIDE = "W" * 32


def _body(color, width: int = 40) -> bytes:
    """한 색으로 칠한 300×300 그림."""
    image = Image.new("RGBA", (300, 300))
    box = (150 - width // 2, 130, 149 + width // 2, 199)
    ImageDraw.Draw(image).rectangle(box, fill=(*color, 255))
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


BEHIND = Racer("돌의정령", "지우", 288, 0.19, "2위", image=_body(BLUE))
AHEAD = Racer("핑크빈", "서준", 288, 0.54, "1위", accent=True, image=_body(RED))
PASSING = Passing(_body(GREEN), [_body(RED)] * 4, _body(RED))


def _overtake(behind=BEHIND, ahead=AHEAD, passing=PASSING, **kwargs) -> bytes:
    given = {"note": "67일 만에", "motion": True} | kwargs
    return render_overtake(behind, ahead, passing, **given)


def _frames(data: bytes) -> list[Image.Image]:
    picture = Image.open(io.BytesIO(data))
    return [frame.convert("RGB") for frame in ImageSequence.Iterator(picture)]


def _left(image: Image.Image, color) -> float | None:
    found = painted(image, color, _STAGE)
    return found and found[0]


# ── 역전 ────────────────────────────────────────────────────────────────────


def test_it_stops_within_two_seconds():
    started = time.perf_counter()
    data = _overtake()
    assert time.perf_counter() - started < 3  # 기준은 1초. 느린 CI 를 보고 넉넉히
    picture = Image.open(io.BytesIO(data))
    assert picture.format == "GIF" and "loop" not in picture.info
    assert picture.size == (1560, 892) and picture.n_frames == 12
    times = [frame.info["duration"] for frame in ImageSequence.Iterator(picture)]
    assert times[-1] == 655_350 and sum(times[:-1]) < 2000


def test_the_winner_walks_past_and_ends_on_the_right():
    frames = _frames(_overtake())
    winner = [_left(frame, RED) for frame in frames]
    assert winner[:8] == sorted(winner[:8]) and winner[0] == 0
    left, _, right, bottom = painted(frames[-1], RED, _STAGE)
    assert (left + right) / 2 == pytest.approx(610, abs=1) and bottom == 280
    # 폴짝 뛰는 세 장만 발이 뜬다
    floor = [painted(f, RED, (0, 50, 780, 283))[3] for f in frames]
    assert floor[8:] == pytest.approx([268, 258, 268, 283], abs=1)


def test_the_other_one_changes_only_after_being_passed():
    frames = _frames(_overtake())
    smiling = [_left(frame, GREEN) is not None for frame in frames]
    crying = [_left(frame, BLUE) is not None for frame in frames]
    assert smiling == [True] * 2 + [False] * 10
    assert crying == [False] * 2 + [True] * 10
    left, _, right, _ = painted(frames[-1], BLUE, _STAGE)
    assert (left + right) / 2 == pytest.approx(170, abs=1)


def test_words_are_the_same_from_the_first_frame_to_the_last(monkeypatch):
    drawn = texts(monkeypatch)
    first, *_, last = _frames(_overtake(again=True, note="사흘 만에"))
    big = [value for value, *_, size, _ in drawn if size == SIZE_MOMENT]
    assert big == ["역전!"] * 12
    written = {(value, size, color) for value, _, _, size, color in drawn}
    assert written >= {
        ("레벨", SIZE_TITLE, NAME),
        ("다시", SIZE_NAME, ACCENT),
        ("역전!", SIZE_MOMENT, ACCENT),
        ("사흘 만에", SIZE_TITLE, TEXT),
        ("지우", SIZE_NAME, NAME),
        ("서준", SIZE_NAME, ACCENT),
        ("Lv.288", SIZE_VALUE, NAME),
    }
    # 이름표부터 아래, 제목 줄, 가운데 글은 두 장에서 같다
    for box in ((0, 580, 1560, 892), (0, 0, 1560, 90), (640, 140, 920, 440)):
        assert first.crop(box).tobytes() == last.crop(box).tobytes()


def test_again_is_written_only_when_taking_it_back(monkeypatch):
    drawn = texts(monkeypatch)
    _overtake()
    assert "다시" not in {value for value, *_ in drawn}


@pytest.mark.parametrize(
    "passing",
    [
        None,
        replace(PASSING, walk=[]),
        replace(PASSING, walk=[PICTURE, b"broken", PICTURE, PICTURE]),
        replace(PASSING, jump=None),
        replace(PASSING, before=None),
    ],
)
def test_without_a_moving_picture_the_last_frame_is_left(passing):
    data = _overtake(passing=passing)
    assert data.startswith(b"\x89PNG")
    assert opened(data).tobytes() == opened(_overtake(motion=False)).tobytes()
    image = opened(data)
    assert _left(image, BLUE) and _left(image, RED) > 400 and not _left(image, GREEN)


def test_a_wide_picture_does_not_leave_a_cut_edge():
    """날개처럼 넓은 그림은 양 끝이 점점 옅어진다."""
    wide = replace(AHEAD, image=_body(RED, width=200))
    image = opened(_overtake(ahead=wide, motion=False))
    left, _, right, _ = painted(image, RED, _STAGE)
    assert 430 < left < 470 and 750 < right <= 780


# ── 추격과 벌리기 ───────────────────────────────────────────────────────────


def test_gap_card_writes_before_and_now(monkeypatch):
    drawn = texts(monkeypatch)
    data = render_gap(BEHIND, AHEAD, "레벨 · 추격", "0.8레벨 차", "0.3레벨 차")
    assert data.startswith(b"\x89PNG") and opened(data).size == (1560, 892)
    middle = [(v, size, color) for v, x, _, size, color in drawn if x == 390]
    shown = [one for one in middle if one[2] in (MUTED, ACCENT, TEXT)]
    assert shown == [
        ("0.8레벨 차", SIZE_TITLE, MUTED),
        ("0.3", SIZE_MOMENT, ACCENT),
        ("레벨 차", SIZE_TITLE, TEXT),
    ]
    assert painted(opened(data), MUTED, (370, 118, 410, 134))  # 아래로 향한 세모


def test_nearly_tied_is_only_words(monkeypatch):
    drawn = texts(monkeypatch)
    behind, ahead = replace(BEHIND, ratio=0.5009), replace(AHEAD, ratio=0.503)
    render_gap(behind, ahead, "레벨 · 추격", "0.2레벨 차", "거의 동률")
    written = {(value, size) for value, *_, size, _ in drawn}
    assert ("거의 동률", SIZE_VALUE) in written
    assert SIZE_MOMENT not in {size for _, size in written}
    shown = {value.strip() for value, _ in written}
    assert {"50.09%", "50.30%"} <= shown  # 같은 % 로 보이지 않는다


# ── 이름과 표시 ─────────────────────────────────────────────────────────────


def test_only_the_one_ahead_is_orange():
    image = opened(
        render_gap(BEHIND, AHEAD, "레벨 · 벌리기", "0.1레벨 차", "0.3레벨 차")
    )
    left, *_ = painted(image, ACCENT, (0, 290, 780, 446))
    assert left > 460


def test_challengers_sits_beside_the_title(monkeypatch):
    drawn = texts(monkeypatch)
    _overtake(challengers=True, motion=False)
    [(x, y)] = [(x, y) for value, x, y, *_ in drawn if value == "챌린저스"]
    assert x < 200 and y < 40


def test_long_names_stay_on_their_own_side(monkeypatch):
    drawn = texts(monkeypatch)
    long = {"name": "WWMMWWMMWWMM", "owner": _WIDE, "rank": "119위", "image": None}
    _overtake(replace(BEHIND, **long), replace(AHEAD, **long), None)
    assert sum(value.startswith("WWW") and "…" in value for value, *_ in drawn) == 2


def test_invisible_owner_falls_back_to_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    _overtake(replace(BEHIND, owner="\u3164\u3164"), motion=False)
    assert "돌의정령" in {value for value, *_, size, _ in drawn if size == SIZE_NAME}
