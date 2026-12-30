"""일일 소식 카드 (#126, #301) — 인원에 따른 모양, 순서, 주황, 움직임, 상대 이름 줄이기, 긴 이름."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageSequence

from maple_mate.bot.canvas import (
    ACCENT,
    LINE,
    MUTED,
    NAME,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    WIDTH,
    Canvas,
)
from maple_mate.bot.daily_card import MAX_STARS, Deed, Star, _joined, render_daily
from maple_mate.bot.tokens import COLOR

from .card_helpers import PICTURE, opened, painted, texts

_LONG = "W" * 32
_FULL = ("Lv.300", "전투력 10억", "유니온 12,000")
_BAR = (300, 194, 756, 208)


def _record(text: str) -> Deed:
    return Deed(text, reached=True, level=int(text[3:]) if text[0] == "L" else 0)


def _passed(friend="지우", more="") -> Deed:
    who = f"{{name}} 님{more}을 역전"
    return Deed(f"전투력으로 {who}", friend, brief=f"전투력 {who}")


def _star(name="민지", deeds=("Lv.288",), **kwargs) -> Star:
    deeds = [_record(deed) if isinstance(deed, str) else deed for deed in deeds]
    given = {"character": "단풍이", "image": PICTURE, "jump": PICTURE} | kwargs
    return Star(name, deeds=deeds, **given)


def _stars(count: int, deeds=("Lv.288",), **kwargs) -> list[Star]:
    return [_star(f"친구{i}", deeds, **kwargs) for i in range(count)]


def _still(*stars: Star, **kwargs) -> bytes:
    return render_daily(stars, motion=False, **kwargs)


def _frames(data: bytes) -> list[Image.Image]:
    picture = Image.open(io.BytesIO(data))
    return [frame.convert("RGB") for frame in ImageSequence.Iterator(picture)]


# ── 한 명 ───────────────────────────────────────────────────────────────────


def test_one_level_up_is_a_big_number_over_a_bar(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(_still(_star()))
    assert image.size == (1560, 632)
    assert [(text, size, color) for text, _, _, size, color in drawn] == [
        ("민지", SIZE_NAME, NAME),
        ("단풍이", SIZE_BODY, MUTED),
        ("Lv.288", SIZE_MOMENT, ACCENT),
        ("달성!", SIZE_NAME, ACCENT),
        ("Lv.287", SIZE_BODY, MUTED),
        ("Lv.288", SIZE_BODY, MUTED),
    ]


def test_the_bar_fills_up_and_the_words_are_there_from_the_start():
    data = render_daily([_star()], motion=True)
    frames = _frames(data)
    filled = [painted(frame, ACCENT, _BAR) for frame in frames]
    widths = [right - left for left, _, right, _ in filled]
    assert widths == sorted(widths) and widths[0] < 300
    assert filled[-1] == _BAR and painted(frames[-1], LINE, _BAR, near=2) is None
    for box in ((300, 60, 756, 190), (300, 212, 756, 250)):
        area = [v * 2 for v in box]
        assert frames[0].crop(area).tobytes() == frames[-1].crop(area).tobytes()


@pytest.mark.parametrize("deed", ["전투력 10억", "유니온 12,000"])
def test_another_record_is_one_big_line_without_a_bar(monkeypatch, deed):
    drawn = texts(monkeypatch)
    image = opened(_still(_star(deeds=[deed])))
    assert [(text, size) for text, _, _, size, _ in drawn][2:] == [
        (deed, SIZE_MOMENT),
        ("달성!", SIZE_NAME),
    ]
    assert painted(image, ACCENT)[2] <= WIDTH - 24


def test_many_deeds_are_a_line_each_and_the_first_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    _still(_star(deeds=_FULL, more=1))
    lines = [(text, size, color) for text, _, _, size, color in drawn][2:]
    assert lines == [
        ("Lv.300", SIZE_VALUE, ACCENT),
        ("전투력 10억", SIZE_VALUE, NAME),
        ("유니온 12,000", SIZE_VALUE, NAME),
        ("외 1건", SIZE_TITLE, TEXT),
    ]


@pytest.mark.parametrize(
    ("deed", "size", "expected"),
    [
        (_passed(), SIZE_VALUE, "전투력으로 지우 님을 역전"),
        (_passed("지우", " 외 1명"), SIZE_NAME, "전투력으로 지우 님 외 1명을 역전"),
        (_passed("초록달팽이", " 외 1명"), SIZE_TITLE, None),
        (_passed(_LONG, " 외 10명"), SIZE_TITLE, "님 외 10명을 역전"),
    ],
)
def test_an_overtake_shrinks_before_the_friends_name_is_cut(
    monkeypatch, deed, size, expected
):
    drawn = texts(monkeypatch)
    _still(_star(deeds=[deed]))
    [(text, x, _, used, color)] = drawn[2:]
    assert (used, color) == (size, ACCENT) and text.endswith(expected or str(deed))
    assert ("…" in text) is (deed.friend == _LONG)
    assert x + Canvas(1, 1).width(text, used, True) <= WIDTH - 24


# ── 두세 명 ─────────────────────────────────────────────────────────────────


def test_two_or_three_stand_side_by_side_with_one_deed_a_line(monkeypatch):
    drawn = texts(monkeypatch)
    _still(_star(deeds=_FULL), _star("하늘", ("Lv.286",), character="하늘"))
    lines = [(text, x, size) for text, x, _, size, _ in drawn if x in (210, 570)]
    assert lines == [
        ("Lv.300", 210, SIZE_VALUE),
        ("전투력 10억", 210, SIZE_TITLE),
        ("유니온 12,000", 210, SIZE_TITLE),
        ("Lv.286", 570, SIZE_VALUE),
    ]
    names = [text for text, *_, size, _ in drawn if size in (SIZE_NAME, SIZE_SMALL)]
    assert names == ["민지", "단풍이", "하늘"]


def test_an_overtake_breaks_before_the_friends_name(monkeypatch):
    """세 명이 서면 칸이 좁다. 이름을 지우는 대신 줄을 바꾼다."""
    drawn = texts(monkeypatch)
    _still(_star(deeds=[_passed(), "Lv.288"], more=2), *_stars(2))
    lines = [(text, size) for text, x, _, size, _ in drawn if x == 140]
    assert lines == [
        ("전투력으로", SIZE_TITLE),
        ("지우 님을 역전", SIZE_VALUE),
        ("Lv.288", SIZE_TITLE),
        ("외 2건", SIZE_TITLE),
    ]
    drawn.clear()
    _still(_star(deeds=[_passed("도윤")]), *_stars(1))
    assert "전투력으로 도윤 님을 역전" in [text for text, *_ in drawn]


@pytest.mark.parametrize("count", [2, 3])
def test_they_hop_one_after_another_from_the_left(count):
    data = render_daily(_stars(count), motion=True)
    frames = _frames(data)
    assert len(frames) == 4 * count + 1
    last, middle = frames[-1], WIDTH / count
    moved = []
    for frame in frames:
        apart = [
            frame.crop(box).tobytes() != last.crop(box).tobytes()
            for i in range(count)
            for box in [[round(v * 2) for v in (middle * i, 60, middle * (i + 1), 280)]]
        ]
        if any(apart):
            assert sum(apart) == 1  # 한 번에 한 사람
            moved.append(apart.index(True))
    assert moved == [i for i in range(count) for _ in range(3)]


def test_someone_without_a_picture_stays_put_and_the_rest_still_hop():
    lost = _star("하늘", image=None, jump=None)
    assert len(_frames(render_daily([_star(), lost], motion=True))) == 5
    assert render_daily([lost, lost], motion=True).startswith(b"\x89PNG")


# ── 네 명부터 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("count", "height"), [(4, 400), (5, 480), (6, 332), (10, 500)])
def test_rows_are_one_a_line_up_to_five_and_two_from_six(monkeypatch, count, height):
    drawn = texts(monkeypatch)
    data = render_daily(_stars(count), motion=True)
    assert data.startswith(b"\x89PNG") and opened(data).height == height * 2
    names = [(x, y) for text, x, y, *_ in drawn if text.startswith("친구")]
    high = count if count < 6 else (count + 1) // 2
    # 왼쪽 줄을 위에서 아래로 먼저 채운다
    assert names == sorted(names) and len({y for _, y in names}) == high


@pytest.mark.parametrize(("count", "total"), [(3, 0), (4, 0), (10, 20)])
def test_the_title_row_counts_from_four_people(monkeypatch, count, total):
    drawn = texts(monkeypatch)
    _still(*_stars(count), total=total, badge="챌린저스")
    written = [text for text, *_ in drawn]
    assert "오늘의 소식" in written and "챌린저스" in written
    counted = [text for text in written if text.endswith("명")]
    assert counted == ([f"{total or count}명"] if count > 3 else [])


def _deeds_of(drawn) -> list[str]:
    """얼굴 줄의 한 일과 `외 N건`."""
    return [text for text, *_, color in drawn if color == TEXT]


def test_what_does_not_fit_a_row_is_counted_not_cut(monkeypatch):
    """기록과 역전이 함께면 줄 끝이 `전투력 1…` 로 잘렸다."""
    drawn = texts(monkeypatch)
    deeds = [_passed("초록달팽이", " 외 1명"), *_FULL[:2]]
    _still(_star("민지", deeds, more=1), rows=True)
    _still(_star("민지", _FULL), *_stars(5))
    row, *cells = _deeds_of(drawn)
    assert row == "전투력으로 초록달팽이 님 외 1명을 역전 외 3건"
    assert cells[0] == "Lv.300 · 전투력 10억 외 1건"


def test_deeds_that_just_fit_are_not_cut():
    c = Canvas(1, 1)
    star = _star(deeds=_FULL)
    whole = " · ".join(_FULL)
    room = c.width(whole, SIZE_TITLE, True)
    assert _joined(c, star, SIZE_TITLE, room + 0.01) == (whole, "")
    assert _joined(c, star, SIZE_TITLE, room - 1)[1] == "외 1건"


def test_the_same_deed_many_times_is_counted_as_many(monkeypatch):
    drawn = texts(monkeypatch)
    many = Deed("22성 성공 10번", count=10)
    _still(_star("민지", ["전투력 10억", "유니온 12,000", many]), *_stars(5))
    assert _deeds_of(drawn)[0] == "전투력 10억 외 11건"


def test_a_narrow_cell_keeps_the_friends_name(monkeypatch):
    drawn = texts(monkeypatch)
    deeds = [_passed("지우", " 외 1명"), "Lv.288"]
    _still(_star("민지", deeds, more=1), *_stars(5))
    rest, deed = _deeds_of(drawn)[:2]
    assert (rest, deed) == ("외 2건", "전투력 지우 님 외 1명을 역전")


def test_a_long_row_keeps_room_for_the_name(monkeypatch):
    drawn = texts(monkeypatch)
    _still(_star(_LONG, [_passed(_LONG, " 외 10명")] * 3), rows=True)
    [deeds] = _deeds_of(drawn)
    [name] = [text for text, *_, color in drawn if color == NAME][1:]
    assert deeds.startswith("전투력으로 WW") and deeds.endswith(
        "… 님 외 10명을 역전 외 2건"
    )
    assert name.startswith("WWW") and name.endswith("…")


@pytest.mark.parametrize("count", [1, 2, 3, 6])
def test_rows_can_be_asked_for_any_number(monkeypatch, count):
    drawn = texts(monkeypatch)
    image = opened(render_daily(_stars(count), rows=True, motion=True))
    assert image.height / 2 == (332 if count == 6 else 80 + count * 80)
    assert painted(image, ACCENT) is None
    assert drawn[0][0] == "오늘의 소식"


# ── 모두 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [2, 3, 4, MAX_STARS])
def test_nobody_is_orange_when_everyone_is_celebrated(monkeypatch, count):
    drawn = texts(monkeypatch)
    image = opened(_still(*_stars(count)))
    assert painted(image, ACCENT) is None
    assert {color for *_, color in drawn} <= {NAME, TEXT, MUTED}
    assert [text for text, *_ in drawn if text.startswith("친구")] == [
        f"친구{i}" for i in range(count)
    ]


@pytest.mark.parametrize("count", [1, 3, 4, 6])
def test_long_names_are_cut_and_emoji_names_use_the_character(monkeypatch, count):
    drawn = texts(monkeypatch)
    _still(*_stars(count - 1, _FULL), _star(_LONG, _FULL, image=None))
    _still(*_stars(count - 1, _FULL), _star("🔥🔥", _FULL, image=None))
    written = [text for text, *_, size, _ in drawn if size == SIZE_NAME]
    assert any(text.startswith("WW") and text.endswith("…") for text in written)
    assert "단풍이" in written


@pytest.mark.parametrize("count", [1, 2, 3])
def test_moves_once_and_stops_within_the_budget(count):
    spent = []
    for _ in range(3):
        start = time.process_time()
        data = render_daily(_stars(count, _FULL), badge="챌린저스", motion=True)
        spent.append(time.process_time() - start)
    picture = Image.open(io.BytesIO(data))
    times = [frame.info["duration"] for frame in ImageSequence.Iterator(picture)]
    assert picture.format == "GIF" and b"NETSCAPE" not in data
    assert len(times) <= 13 and sum(times[:-1]) <= 1500 and times[-1] > 600_000
    assert len(data) <= 1_000_000 and min(spent) < 1


@pytest.mark.parametrize("count", [1, 2, 3])
def test_motion_off_is_the_last_frame(count):
    stars = _stars(count)
    off = _still(*stars)
    assert off.startswith(b"\x89PNG") and len(off) <= 300_000
    last = _frames(render_daily(stars, motion=True))[-1]
    assert painted(last, NAME) == painted(opened(off), NAME)
    lost = _still(*_stars(count, image=None, jump=None))
    assert painted(opened(lost), COLOR["silhouette"])
