"""순위 소식 카드 (#299) — 앞지르는 장면은 한 번 움직이고 멈추고, 추격과 벌리기는 전과 지금의 차이를 적는다."""

from __future__ import annotations

import io
import time
from dataclasses import replace

import pytest
from PIL import Image, ImageDraw

from maple_mate.bot import texts as texts_
from maple_mate.bot.canvas import ACCENT, PAD
from maple_mate.bot.level_card import PAIR_X, Racer
from maple_mate.bot.news_card import Passing, render_gap, render_overtake

from .card_helpers import (
    PICTURE,
    bodies,
    colors,
    far,
    frames,
    opened,
    painted,
    tall,
    text_boxes,
    texts,
    zooms,
)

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


BEHIND = Racer("돌의정령", "지우", 288, 0.19, 2, image=_body(BLUE))
AHEAD = Racer("핑크빈", "서준", 288, 0.54, 1, image=_body(RED))
PASSING = Passing(_body(GREEN), [_body(RED)] * 4, _body(RED))


def _overtake(behind=BEHIND, ahead=AHEAD, passing=PASSING, **kwargs) -> bytes:
    given = {"note": "67일 만에", "motion": True} | kwargs
    return render_overtake(behind, ahead, passing, **given)


def _seen(image: Image.Image, color) -> tuple[float, ...] | None:
    """color 로 칠한 캐릭터가 선 자리. 압축하며 색이 조금 달라진다."""
    return painted(image, color, _STAGE, near=24)


# ── 역전 ────────────────────────────────────────────────────────────────────


def test_it_stops_within_two_seconds():
    started = time.process_time()
    data = _overtake()
    assert time.process_time() - started < 2  # 기준은 1초. 느린 CI 를 보고 넉넉히
    picture = Image.open(io.BytesIO(data))
    assert picture.format == "WEBP" and picture.info["loop"] == 1
    assert picture.width == 1560 and picture.n_frames == 12
    assert sum(ms for _, ms in frames(data)[:-1]) < 2000


def test_the_winner_walks_past_hops_once_and_ends_on_the_right(monkeypatch):
    drawn = bodies(monkeypatch)
    _overtake()
    lost, won = drawn[::2], drawn[1::2]
    places = [x for _, x, _ in won]
    assert places[:9] == sorted(set(places)) and places[0] == 0
    assert {x for _, x, _ in lost} == {PAIR_X[0]} and places[-1] == PAIR_X[1]
    ups = [up for *_, up in won]
    assert ups[:8] == [0] * 8 and all(ups[8:11]) and ups[11] == 0


def test_the_size_stays_all_the_way(monkeypatch):
    """걷고 뛰고 서는 그림의 키가 달라도 몸의 크기는 같다."""
    drawn = zooms(monkeypatch)
    behind, ahead = replace(BEHIND, image=tall(125)), replace(AHEAD, image=tall(112))
    _overtake(behind, ahead, Passing(tall(115), [tall(118)] * 4, tall(122)))
    lost = drawn.pop(PAIR_X[0])
    assert len(lost) == 1 and len(set().union(*drawn.values())) == 1


def test_the_other_one_changes_only_after_being_passed():
    shown = [frame for frame, _ in frames(_overtake())]
    smiling = [_seen(frame, GREEN) is not None for frame in shown]
    crying = [_seen(frame, BLUE) is not None for frame in shown]
    assert smiling.index(False) > 0 and smiling == sorted(smiling, reverse=True)
    assert crying == [not smile for smile in smiling]


def test_words_are_the_same_from_the_first_frame_to_the_last(monkeypatch):
    drawn = texts(monkeypatch)
    (first, _), *_, (last, _) = frames(_overtake(again=True, note="사흘 만에"))
    written = [value for value, *_ in drawn]
    for word in ("다시", "역전", "사흘 만에"):
        assert written.count(word) == 12
    assert {"레벨", "지우", "서준", "돌의정령", "핑크빈"} <= set(written)
    size = {value: size for value, *_, size, _ in drawn}
    assert size["역전"] == max(size.values())
    names = (0, 590, 1560, first.height)
    assert far(first.crop(names), last.crop(names)) < 60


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
    assert data == _overtake(motion=False) and len(frames(data)) == 1
    image = opened(data)
    assert _seen(image, BLUE) and _seen(image, RED)[0] > 400
    assert not _seen(image, GREEN)


def test_a_wide_picture_does_not_leave_a_cut_edge():
    """날개처럼 넓은 그림은 양 끝이 점점 옅어진다."""
    wide = replace(AHEAD, image=_body(RED, width=200))
    left, _, right, _ = _seen(opened(_overtake(ahead=wide, motion=False)), RED)
    assert 432 + 6 < left < 480 and 740 < right <= 780


# ── 추격과 벌리기 ───────────────────────────────────────────────────────────


def _gap(behind=BEHIND, ahead=AHEAD, now="0.3레벨", **marks) -> bytes:
    return render_gap(behind, ahead, "추격", "0.8레벨", now, **marks)


def test_gap_card_writes_before_and_now(monkeypatch):
    drawn = texts(monkeypatch)
    assert len(frames(_gap())) == 1
    at = {value: (y, size) for value, _, y, size, _ in drawn}
    assert at["0.8레벨"][0] < at["0.3레벨"][0]
    assert at["0.3레벨"][1] == max(size for _, size in at.values())
    assert {"레벨", "추격"} <= set(at)


def test_nearly_tied_is_only_words(monkeypatch):
    drawn = texts(monkeypatch)
    behind, ahead = replace(BEHIND, ratio=0.5009), replace(AHEAD, ratio=0.503)
    _gap(behind, ahead, texts_.COMPARE_TIED)
    shown = {value.strip() for value, *_ in drawn}
    assert texts_.COMPARE_TIED in shown and texts_.CARD_GAP not in shown
    assert {"50.09%", "50.30%"} <= shown  # 같은 % 로 보이지 않는다


# ── 이름과 표시 ─────────────────────────────────────────────────────────────


def test_only_the_gap_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    _gap()
    assert {v for v, *_, fill in drawn if colors(fill) & set(ACCENT)} == {"0.3레벨"}


def test_challengers_sits_beside_the_title(monkeypatch):
    drawn = texts(monkeypatch)
    _overtake(challengers=True, motion=False)
    [(x, y)] = [(x, y) for value, x, y, *_ in drawn if value == "챌린저스"]
    [title] = [y for value, _, y, *_ in drawn if value == "레벨"]
    assert x < 200 and y == pytest.approx(title, abs=1)


def test_long_names_stay_on_their_own_side(monkeypatch):
    drawn = text_boxes(monkeypatch)
    long = {"name": "WWMMWWMMWWMM", "owner": _WIDE, "rank": 119, "image": None}
    _overtake(replace(BEHIND, **long), replace(AHEAD, **long), None)
    names = [(box[0] / 2, box[2] / 2) for v, box, _ in drawn if v.startswith("WWW")]
    assert len(names) == 2
    assert names[0][1] < 390 < names[1][0] and names[1][1] <= 780 - PAD


def test_invisible_owner_falls_back_to_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    _overtake(replace(BEHIND, owner="\u3164\u3164"), motion=False)
    assert [value for value, *_ in drawn].count("돌의정령") == 1
