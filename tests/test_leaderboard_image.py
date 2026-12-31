"""경험치 그래프 (#268) — 한 사람에 한 줄. 줄 순서, 선의 높이, 주황, 빠진 날, 날 수."""

from __future__ import annotations

import io
import math
import time
from datetime import date, timedelta

import pytest
from PIL import Image

from maple_mate.bot import texts
from maple_mate.bot.canvas import GOLD, NEUTRAL, SCALE, WIDTH, Canvas
from maple_mate.bot.leaderboard_image import ExpEntry, Graph, render_progress_graph

from . import card_helpers
from .card_helpers import PICTURE, far, frames, opened

_TODAY = date(2026, 6, 13)


def _entry(rank: int, *values: float | None, **kwargs) -> ExpEntry:
    """values = 하루에 하나씩, 끝이 오늘."""
    days = [_TODAY - timedelta(days=i) for i in reversed(range(len(values)))]
    now = next((v for v in reversed(values) if v is not None), 280.5)
    given = {
        "name": f"유저{rank}",
        "level": int(now),
        "percent": 50,
        "rank": rank,
        "points": list(zip(days, values, strict=True)),
        "face": PICTURE,
    }
    return ExpEntry(**given | kwargs)


def _graph(*entries: ExpEntry, period: int = 7, **kwargs) -> Graph:
    return Graph(entries, period=period, **kwargs)


def _rise(graph: Graph, i: int) -> float:
    """선이 칸에서 차지한 높이의 비율."""
    _, top, _, floor = graph.plot(i)
    ys = [y for _, y in graph.lines[i]]
    return (max(ys) - min(ys)) / (floor - top)


@pytest.fixture
def written(monkeypatch) -> list[str]:
    """그린 글."""
    drawn = card_helpers.texts(monkeypatch)

    class Words:
        def __iter__(self):
            return iter([value for value, *_ in drawn])

    return Words()


# ── 크기와 자리 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", range(1, 11))
def test_height_fits_an_attachment_on_a_pc(count):
    entries = [_entry(i, 280.1, 280.9) for i in range(1, count + 1)]
    image = opened(render_progress_graph(entries, period=7))
    assert image.width == WIDTH * SCALE and image.height <= 540 * SCALE


def test_rows_follow_the_given_order_and_six_people_fill_the_left_column_first():
    five = _graph(*(_entry(i, 280.0, 281.0) for i in range(1, 6)))
    assert len({five.corner(i)[0] for i in range(5)}) == 1
    assert [five.corner(i)[1] for i in range(5)] == sorted(
        five.corner(i)[1] for i in range(5)
    )
    six = _graph(*(_entry(i, 280.0, 281.0) for i in range(1, 7)))
    lefts = [six.corner(i)[0] for i in range(6)]
    assert lefts[0] == lefts[1] == lefts[2] < lefts[3] == lefts[4] == lefts[5]
    assert six.corner(0)[1] == six.corner(3)[1]


# ── 금색과 메달 ─────────────────────────────────────────────────────────────


def _tints(graph: Graph, monkeypatch) -> list[tuple]:
    """줄마다 선의 색."""
    drawn = []
    with monkeypatch.context() as patch:
        curve = lambda self, points, metal, *_, **__: drawn.append(metal)  # noqa: E731
        patch.setattr(Canvas, "curve", curve)
        graph.render()
    return drawn


@pytest.fixture
def medals(monkeypatch) -> list[int]:
    drawn: list[int] = []
    monkeypatch.setattr(Canvas, "medal", lambda self, x, y, r, rank: drawn.append(rank))
    return drawn


def test_only_the_first_place_is_gold(monkeypatch, medals, written):
    entries = [_entry(i, 280.0, 281.2) for i in range(1, 5)]
    assert _tints(_graph(*entries), monkeypatch) == [GOLD] + [NEUTRAL] * 3
    assert medals == [1, 2, 3] and "4" in list(written)


def test_everyone_tied_for_first_is_gold(monkeypatch, medals):
    entries = [_entry(1, 280.0, 281.2)] * 2 + [_entry(3, 279.0, 280.2)]
    assert _tints(_graph(*entries), monkeypatch) == [GOLD, GOLD, NEUTRAL]
    assert medals == [1, 1, 3]


def test_nothing_is_gold_from_the_eleventh_place(monkeypatch, medals):
    entries = [_entry(i, 280.0, 281.2) for i in range(11, 21)]
    assert set(_tints(_graph(*entries), monkeypatch)) == {NEUTRAL} and not medals


def test_alone_has_no_rank_and_no_gold(monkeypatch, medals, written):
    assert _tints(_graph(_entry(1, 280.0, 281.2)), monkeypatch) == [NEUTRAL]
    assert not medals and "1" not in list(written)


def test_last_page_with_one_person_keeps_the_rank(written):
    _graph(_entry(11, 280.0, 281.2)).render()
    assert "11" in list(written)


# ── 선 ──────────────────────────────────────────────────────────────────────


def test_everyone_who_rose_climbs_a_quarter_even_next_to_thirty_levels():
    gains = (0.02, 0.4, 1.9, 30)
    graph = _graph(
        *(_entry(i, 280 - g, 280.0) for i, g in enumerate(gains, start=1)),
        _entry(5, 270.0, 270.0),
    )
    rises = [_rise(graph, i) for i in range(5)]
    assert all(rise >= 0.25 for rise in rises[:4])
    assert rises[:4] == sorted(rises[:4])
    assert rises[3] == pytest.approx(1)
    assert rises[4] == 0  # 그대로인 사람은 평평하다


def test_line_stays_in_its_cell_when_the_level_dropped():
    graph = _graph(
        _entry(1, 280.0, 280.4),
        _entry(2, 279.9, 278.2, 281.0, 280.3),
        _entry(3, 280.5, 281.0, 279.1),
    )
    for i in range(3):
        left, top, right, floor = graph.plot(i)
        for x, y in graph.lines[i]:
            assert left <= x <= right and top <= y <= floor


def test_dropped_or_unchanged_level_has_no_number(written):
    _graph(_entry(1, 280.0, 280.0), _entry(2, 280.5, 279.1)).render()
    assert not [word for word in written if "레벨" in word or word[:1] in "+-"]


def test_gain_is_written_in_levels(written):
    _graph(_entry(1, 280.0, 280.41), _entry(2, 278.0, 279.32)).render()
    assert {"+0.41레벨", "+1.32레벨"} <= set(written)


def test_line_goes_on_over_a_missing_day():
    graph = _graph(_entry(1, 280.0, None, None, 281.0), _entry(2, *[279.0] * 4))
    assert len(graph.lines[0]) == 2


def test_every_level_up_gets_a_dot_but_dots_never_touch():
    slow = _graph(_entry(1, 280.5, 281.2, 282.3, 282.4), _entry(2, *[279.0] * 4))
    assert len(slow._level_ups[0]) == 2
    fast = _graph(_entry(1, 200.0, 272.4), _entry(2, 199.0, 199.0))
    dots = fast._level_ups[0]
    assert 2 < len(dots) < 72
    assert all(math.dist(a, b) > 8 for a, b in zip(dots, dots[1:], strict=False))


@pytest.mark.parametrize("count", [2, 6], ids=["한 칸", "두 칸"])
def test_a_level_up_today_stands_just_before_the_end(count):
    """빼면 어제오늘 오른 레벨이 보이지 않는다."""
    days = [279.5 + i * 0.01 for i in range(30)]
    entries = [_entry(1, *days, 280.02)]
    entries += [_entry(i, *[270.0] * 31) for i in range(2, count + 1)]
    graph = _graph(*entries, period=30)
    [dot], line = graph._level_ups[0], graph.lines[0]
    assert 10 < line[-1][0] - dot[0] < 20
    assert line[-1][1] < dot[1] < line[0][1]


# ── 기록이 적을 때 ───────────────────────────────────────────────────────────


def test_note_says_the_days_actually_drawn(written):
    full = [_entry(i, *[280.0] * 8) for i in (1, 2)]
    _graph(*full).render()
    assert "지난 7일" in list(written)
    short = [_entry(i, *[None] * 6, 280.0, 280.1) for i in (1, 2)]
    graph = _graph(*short)
    graph.render()
    assert "지난 2일" in list(written)
    left, _, right, _ = graph.plot(0)  # 가로축도 첫 기록일부터
    assert [x for x, _ in graph.lines[0]] == [left, right]


def test_new_friend_starts_midway():
    graph = _graph(_entry(1, *[280.0] * 8), _entry(2, *[None] * 6, 279.0, 279.4))
    left, _, right, _ = graph.plot(1)
    xs = [x for x, _ in graph.lines[1]]
    assert left < xs[0] < xs[-1] == right


def test_one_day_of_history_says_it_starts_tomorrow(written):
    graph = _graph(*(_entry(i, *[None] * 7, 280.0) for i in (1, 2)))
    graph.render()
    assert list(written).count(texts.GRAPH_FIRST_DAY) == 1
    assert not [word for word in written if "지난" in word]
    assert graph.lines == [[], []]


def test_person_without_records_keeps_the_row(written):
    _graph(_entry(1, 280.0, 280.4), _entry(2, None, None, percent=None)).render()
    assert list(written).count(texts.GRAPH_NO_POINTS) == 1
    assert "유저2" in list(written)


def test_nobody_has_records(written):
    _graph(_entry(1, None, None), _entry(2, None, None)).render()
    assert list(written).count(texts.GRAPH_NO_POINTS) == 2


# ── 표시 ────────────────────────────────────────────────────────────────────


def test_climbed_ranks_are_shown(written):
    _graph(_entry(1, 280.0, 281.0, climbed=2), _entry(2, 280.0, 280.5)).render()
    assert [word for word in written if "▲" in word] == ["▲2"]


def test_marks_beside_the_name_and_the_title(written):
    _graph(
        _entry(1, 280.0, 281.0),
        _entry(2, 280.0, 280.5, challengers=True),
        challengers=True,
        stale=True,
    ).render()
    assert {"챌", "챌린저스", texts.CARD_STALE} <= set(written)


def test_a_name_that_can_not_be_drawn_gives_way_to_the_character(written):
    _graph(
        _entry(1, 280.0, 281.0, name="🍁🍁", character="단풍이"),
        _entry(2, 280.0, 280.5, name="핑크빈", character="분홍이"),
    ).render()
    assert {"단풍이", "핑크빈"} <= set(written) and "분홍이" not in list(written)


def test_percent_is_cut_like_the_level_card(written):
    """`Lv.288 54%` 를 보고 연 그래프에 55% 라고 적지 않는다."""
    _graph(_entry(1, 280.549, 281.0), _entry(2, 279.0, 279.999)).render()
    assert "280.54" in list(written) and "280.55" not in list(written)


# ── 움직이는 그림 ───────────────────────────────────────────────────────────


def _box(graph: Graph, i: int, x1: float, x2: float) -> list[int]:
    y = graph.corner(i)[1]
    return [round(v * SCALE) for v in (x1, y + 2, x2, y + graph.row_h - 2)]


@pytest.mark.parametrize("count", [1, 2, 5, 9, 10])
def test_draws_the_lines_once_and_stops(count):
    graph = _graph(*(_entry(i, 280.0, 281.5, 281.7) for i in range(1, count + 1)))
    data = graph.picture(motion=True)
    assert Image.open(io.BytesIO(data)).info["loop"] == 1
    times = [ms for _, ms in frames(data)]
    assert len(times) == 14 and 1500 <= sum(times[:-1]) <= 2200


def _not_today(rank: int) -> ExpEntry:
    """오늘 값이 없는 사람. 끝점이 선을 지나쳐 달려가지 않는다."""
    return _entry(rank, 278.0, 278.5, None)


def _steps(graph: Graph) -> list[Image.Image]:
    """압축하기 전의 장."""
    return graph._reveal(graph.render(lines=False), graph.render())


def test_the_line_goes_from_left_to_right_and_the_words_stay():
    graph = _graph(
        _entry(1, 280.0, 281.5, 281.7), _entry(2, None, 279.0, 279.4), _not_today(3)
    )
    shown = _steps(graph)
    first, half, last = shown[0], shown[4], shown[-1]
    assert last.tobytes() == graph.render().image.tobytes()
    left, _, right, _ = graph.plot(0)
    for frame in shown:  # 글과 얼굴은 언제나 같다
        for x1, x2 in ((24, left - 40), (right + 24, 756)):
            assert (
                far(
                    frame.crop(_box(graph, 0, x1, x2)),
                    last.crop(_box(graph, 0, x1, x2)),
                )
                <= 1
            )
    before = _box(graph, 0, left, left + (right - left) / 4)
    after = _box(graph, 0, right - 60, right)
    assert half.crop(before).tobytes() == last.crop(before).tobytes()
    assert half.crop(after).tobytes() == first.crop(after).tobytes()
    early = _box(graph, 1, *graph.plot(1)[::2])  # 늦게 시작한 줄은 그때까지 그대로다
    assert shown[2].crop(early).tobytes() == first.crop(early).tobytes()


def test_the_end_point_stops_where_the_records_stop():
    graph = _graph(_entry(1, 280.0, 281.5, 281.7), _not_today(2))
    right = graph.plot(1)[2]
    beyond = _box(graph, 1, graph.lines[1][-1][0] + 40, right + 12)
    crops = [frame.crop(beyond) for frame in _steps(graph)]
    assert all(far(crop, crops[-1]) <= 1 for crop in crops)


@pytest.mark.parametrize(
    "rows",
    [[(280.0, 280.0)] * 2, [(None, 280.0)] * 2, [(280.0, 279.0)] * 2],
    ids=["그대로", "하루뿐", "내려감"],
)
def test_without_a_rise_the_picture_is_still(rows):
    graph = _graph(*(_entry(i, *row) for i, row in enumerate(rows, 1)))
    assert graph.picture(motion=True) == graph.render().still()


def test_without_motion_the_picture_is_still():
    graph = _graph(_entry(1, 280.0, 281.5), _entry(2, 279.0, 279.4))
    assert graph.picture(motion=False) == graph.render().still()


def test_ten_people_fit_the_budget():
    """다른 작업과 섞이지 않게 이 프로세스가 쓴 시간만 잰다."""
    entries = [_entry(i, *(280 + d * 0.3 for d in range(12))) for i in range(1, 11)]
    render_progress_graph(entries, period=30)  # 글꼴을 읽는 첫 번은 뺀다
    spent = []
    for _ in range(3):
        start = time.process_time()
        still = render_progress_graph(entries, period=30)
        middle = time.process_time()
        moving = _graph(*entries, period=30).picture(motion=True)
        spent.append((middle - start, time.process_time() - middle))
    assert min(a for a, _ in spent) < 0.5 and len(still) < 300_000
    assert min(b for _, b in spent) < 1.2 and len(moving) < 1_000_000
