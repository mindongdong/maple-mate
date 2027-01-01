"""일일 소식 카드 (#126, #301) — 인원에 따른 모양, 순서, 주황, 움직임, 상대 이름 줄이기, 긴 이름."""

from __future__ import annotations

import time

import pytest

from maple_mate.bot import daily_card
from maple_mate.bot.canvas import ACCENT, PAD, SIZE_TITLE, WIDTH, Canvas
from maple_mate.bot.daily_card import MAX_STARS, Deed, Star, _joined, render_daily

from .card_helpers import (
    PICTURE,
    bodies,
    colors,
    far,
    frames,
    opened,
    text_boxes,
    texts,
)

_LONG = "W" * 32
_FULL = ("Lv.300", "전투력 10억", "유니온 12,000")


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


def _orange(drawn) -> set[str]:
    return {text for text, *_, fill in drawn if colors(fill) & set(ACCENT)}


# ── 한 명 ───────────────────────────────────────────────────────────────────


def test_one_level_up_is_a_big_number_over_a_bar(monkeypatch):
    drawn = texts(monkeypatch)
    assert opened(_still(_star())).size == (1560, 640)
    assert [text for text, *_ in drawn] == [
        "민지",
        "단풍이",
        "Lv.288",
        "287",
        "288 달성",
    ]
    size = {text: size for text, *_, size, _ in drawn}
    assert size["Lv.288"] == max(size.values()) and _orange(drawn) == {"Lv.288"}


def test_the_bar_fills_up_and_the_words_are_there_from_the_start(monkeypatch):
    filled = []
    monkeypatch.setattr(
        daily_card,
        "exp_bar",
        lambda c, x1, x2, y, ratio, *_, **__: filled.append(ratio),
    )
    shown = frames(render_daily([_star()], motion=True))
    assert filled == sorted(filled) and filled[0] < 0.7 and filled[-1] == 1
    words = (700, 120, 1512, 400)
    assert far(shown[0][0].crop(words), shown[-1][0].crop(words)) < 60


@pytest.mark.parametrize("deed", ["전투력 10억", "유니온 12,000"])
def test_another_record_is_one_big_line(monkeypatch, deed):
    drawn = texts(monkeypatch)
    _still(_star(deeds=[deed]))
    assert [text for text, *_ in drawn][2:] == [deed, "달성"]
    assert _orange(drawn) == {deed}


def test_many_deeds_are_a_line_each_and_the_first_is_orange(monkeypatch):
    drawn = texts(monkeypatch)
    _still(_star(deeds=_FULL, more=1))
    assert [text for text, *_ in drawn][2:] == [*_FULL, "외 1건"]
    assert _orange(drawn) == {"Lv.300"}
    [size] = {size for text, *_, size, _ in drawn if text in _FULL}
    assert size > SIZE_TITLE


@pytest.mark.parametrize(
    ("deed", "expected"),
    [
        (_passed(), None),
        (_passed("지우", " 외 1명"), None),
        (_passed(_LONG, " 외 10명"), "… 님 외 10명을 역전"),
    ],
)
def test_an_overtake_shrinks_before_the_friends_name_is_cut(
    monkeypatch, deed, expected
):
    boxes, drawn = text_boxes(monkeypatch), texts(monkeypatch)
    _still(_star(deeds=[deed]))
    text, *_ = drawn[2]
    assert text.endswith(expected or str(deed)) and _orange(drawn) == {text}
    assert boxes[2][1][2] <= (WIDTH - PAD) * 2


# ── 두세 명 ─────────────────────────────────────────────────────────────────


def test_two_or_three_stand_side_by_side_with_one_deed_a_line(monkeypatch):
    drawn = texts(monkeypatch)
    _still(_star(deeds=_FULL), _star("하늘", ("Lv.286",), character="하늘"))
    at = {text: (x, y, size) for text, x, y, size, _ in drawn}
    left = [at[deed] for deed in _FULL]
    assert len({x for x, *_ in left}) == 1 and left == sorted(left, key=lambda v: v[1])
    assert left[0][2] > left[1][2] == left[2][2]  # 첫 일만 크다
    assert at["Lv.286"][0] > 390 > left[0][0] and at["Lv.286"][1] == left[0][1]
    assert [text for text, *_ in drawn].count("하늘") == 1


def test_an_overtake_breaks_before_the_friends_name(monkeypatch):
    """세 명이 서면 칸이 좁다. 이름을 지우는 대신 줄을 바꾼다."""
    drawn = texts(monkeypatch)
    _still(_star(deeds=[_passed("초록달팽이"), "Lv.288"], more=2), *_stars(2))
    x = next(x for text, x, *_ in drawn if text == "전투력으로")
    lines = [text for text, at, *_ in drawn if at == x]
    assert lines[-4:] == ["전투력으로", "초록달팽이 님을 역전", "Lv.288", "외 2건"]
    drawn.clear()
    _still(_star(deeds=[_passed("도윤")]), *_stars(1))
    assert "전투력으로 도윤 님을 역전" in [text for text, *_ in drawn]


@pytest.mark.parametrize("count", [2, 3])
def test_they_hop_one_after_another_from_the_left(monkeypatch, count):
    drawn = bodies(monkeypatch)
    render_daily(_stars(count), motion=True)
    turns = []
    for i in range(0, len(drawn), count):
        up = [up > 0 for *_, up in drawn[i : i + count]]
        assert sum(up) <= 1  # 한 번에 한 사람
        turns += [up.index(True)] if any(up) else []
    assert turns == [i for i in range(count) for _ in range(3)]
    assert {up for *_, up in drawn[-count:]} == {0}


def test_someone_without_a_picture_stays_put_and_the_rest_still_hop():
    lost = _star("하늘", image=None, jump=None)
    assert len(frames(render_daily([_star(), lost], motion=True))) > 1
    assert len(frames(render_daily([lost, lost], motion=True))) == 1


# ── 네 명부터 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [4, 5, 6, 10])
def test_rows_are_one_a_line_up_to_five_and_two_from_six(monkeypatch, count):
    drawn = texts(monkeypatch)
    data = render_daily(_stars(count), motion=True)
    assert len(frames(data)) == 1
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
    names = ("친구", "민지", "WW", "오늘의 소식")
    written = [text for text, *_ in drawn if not text.startswith(names)]
    return [text for text in written if not text.endswith("명")]


def test_what_does_not_fit_a_row_is_counted_not_cut(monkeypatch):
    """기록과 역전이 함께면 줄 끝이 `전투력 1…` 로 잘렸다."""
    drawn = texts(monkeypatch)
    deeds = [_passed("초록달팽이", " 외 1명"), *_FULL[:2]]
    _still(_star("민지", deeds, more=1), rows=True)
    _still(_star("민지", _FULL), *_stars(5))
    row, *cells = _deeds_of(drawn)
    assert row == "전투력으로 초록달팽이 님 외 1명을 역전 · Lv.300 외 2건"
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
    [name] = [text for text, *_ in drawn if text.startswith("WWW")]
    assert deeds.startswith("전투력으로 WW")
    assert deeds.endswith("… 님 외 10명을 역전 외 2건") and name.endswith("…")


@pytest.mark.parametrize("count", [1, 2, 3, 6])
def test_rows_can_be_asked_for_any_number(monkeypatch, count):
    drawn = texts(monkeypatch)
    data = render_daily(_stars(count), rows=True, motion=True)
    assert len(frames(data)) == 1 and not _orange(drawn)
    assert drawn[0][0] == "오늘의 소식"


# ── 모두 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [2, 3, 4, MAX_STARS])
def test_nobody_is_orange_when_everyone_is_celebrated(monkeypatch, count):
    drawn = texts(monkeypatch)
    _still(*_stars(count))
    assert not _orange(drawn)
    assert [text for text, *_ in drawn if text.startswith("친구")] == [
        f"친구{i}" for i in range(count)
    ]


@pytest.mark.parametrize("count", [1, 3, 4, 6])
def test_long_names_are_cut_and_emoji_names_use_the_character(monkeypatch, count):
    drawn = texts(monkeypatch)
    _still(*_stars(count - 1, _FULL), _star(_LONG, _FULL, image=None))
    _still(*_stars(count - 1, _FULL), _star("🔥🔥", _FULL, image=None))
    written = [text for text, *_ in drawn]
    assert any(text.startswith("WW") and text.endswith("…") for text in written)
    assert "단풍이" in written and not any("🔥" in text for text in written)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_moves_once_and_stops_within_the_budget(count):
    spent = []
    for _ in range(3):
        start = time.process_time()
        data = render_daily(_stars(count, _FULL), badge="챌린저스", motion=True)
        spent.append(time.process_time() - start)
    times = [ms for _, ms in frames(data)]
    assert 1 < len(times) <= 13 and sum(times[:-1]) <= 1500
    assert len(data) <= 1_000_000 and min(spent) < 1


@pytest.mark.parametrize("count", [1, 2, 3])
def test_motion_off_is_the_last_frame(count):
    stars = _stars(count)
    off = _still(*stars)
    assert len(frames(off)) == 1 and len(off) <= 300_000
    last, _ = frames(render_daily(stars, motion=True))[-1]
    assert far(last, opened(off)) < 90
