"""경험치 그래프 (#268) — 한 사람에 한 줄. 줄 순서, 선의 높이, 주황, 빠진 날, 날 수."""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT, SCALE, WIDTH
from maple_mate.bot.leaderboard_image import ExpEntry, Graph, render_progress_graph

from . import card_helpers
from .card_helpers import PICTURE, opened, painted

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


@pytest.mark.parametrize(
    ("count", "height"),
    [(1, 308), (2, 408), (3, 482), *((n, 496) for n in range(4, 11))],
)
def test_height_fits_the_largest_attachment_on_a_pc(count, height):
    entries = [_entry(i, 280.1, 280.9) for i in range(1, count + 1)]
    image = opened(render_progress_graph(entries, period=7))
    assert image.size == (WIDTH * SCALE, height * SCALE)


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


# ── 주황 ────────────────────────────────────────────────────────────────────


def _accent_rows(graph: Graph) -> list[int]:
    image = graph.render().image
    rows = []
    for i in range(len(graph.entries)):
        x, y = graph.corner(i)
        if painted(image, ACCENT, (x, y, x + graph.row_w, y + graph.row_h), near=2):
            rows.append(i)
    return rows


def test_only_the_first_place_is_accented():
    entries = [_entry(i, 280.0, 281.2) for i in range(1, 5)]
    assert _accent_rows(_graph(*entries)) == [0]


def test_everyone_tied_for_first_is_accented():
    entries = [_entry(1, 280.0, 281.2, tied=True)] * 2 + [_entry(3, 279.0, 280.2)]
    assert _accent_rows(_graph(*entries)) == [0, 1]


def test_nothing_is_accented_from_the_eleventh_place():
    entries = [_entry(i, 280.0, 281.2) for i in range(11, 21)]
    assert _accent_rows(_graph(*entries)) == []


def test_alone_has_no_rank_and_no_accent(written):
    graph = _graph(_entry(1, 280.0, 281.2))
    assert _accent_rows(graph) == []
    assert "1" not in list(written)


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
    image = graph.render().image
    (xa, ya), (xb, yb) = graph.lines[0]
    x, y = (xa + xb) / 2, (ya + yb) / 2
    assert painted(image, ACCENT, (x - 3, y - 3, x + 3, y + 3))


def test_every_level_up_gets_a_dot_but_dots_never_touch(written):
    slow = _graph(_entry(1, 280.5, 281.2, 282.3, 282.4), _entry(2, *[279.0] * 4))
    assert len(slow._level_ups[0]) == 2
    fast = _graph(_entry(1, 200.0, 272.4), _entry(2, 199.0, 199.0))
    dots = fast._level_ups[0]
    assert 2 < len(dots) < 72
    assert all(b[0] - a[0] > 8 for a, b in zip(dots, dots[1:]))
    slow.render()
    assert texts.GRAPH_LEVEL_UP in list(written)


def test_level_up_note_is_left_out_without_dots(written):
    _graph(_entry(1, 280.1, 280.2), _entry(2, 279.1, 279.2)).render()
    assert texts.GRAPH_LEVEL_UP not in list(written)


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


def test_climbed_ranks_are_shown_unless_tied(written):
    _graph(
        _entry(1, 280.0, 281.0, climbed=2),
        _entry(2, 280.0, 280.5, tied=True, climbed=1),
        _entry(2, 280.0, 280.5, tied=True),
    ).render()
    words = list(written)
    assert "▲2" in words and "▲1" not in words
    assert words.count("공동") == 2


def test_marks_beside_the_name_and_the_title(written):
    _graph(
        _entry(1, 280.0, 281.0, mine=True),
        _entry(2, 280.0, 280.5, challengers=True),
        challengers=True,
        stale=True,
    ).render()
    assert {"나", "챌", "챌린저스", texts.CARD_STALE} <= set(written)


# ── 움직이는 그림의 재료, 예산 ───────────────────────────────────────────────


def test_faint_picture_differs_only_where_the_lines_are(written):
    """첫 장에 글이 모두 있고, 다 그린 그림과 겹쳐 놓을 수 있다."""
    entries = [_entry(i, 280.0, 281.5, 281.7) for i in range(1, 11)]
    graph = _graph(*entries)
    done = graph.render().image
    words = list(written)
    faint = graph.render(faint=True).image
    assert list(written) == words * 2
    assert painted(done, ACCENT) and faint.size == done.size
    for i in range(10):
        left, _, _, _ = graph.plot(i)
        y = graph.corner(i)[1]
        box = [round(v * SCALE) for v in (left + 100, y, left + 200, y + graph.row_h)]
        assert faint.crop(box).tobytes() != done.crop(box).tobytes()
        box = [round(v * SCALE) for v in (left - 60, y, left - 8, y + graph.row_h)]
        assert faint.crop(box).tobytes() == done.crop(box).tobytes()


def test_ten_people_fit_the_budget():
    entries = [_entry(i, *(280 + d * 0.3 for d in range(12))) for i in range(1, 11)]
    render_progress_graph(entries, period=30)  # 글꼴을 읽는 첫 번은 뺀다
    start = time.perf_counter()
    png = render_progress_graph(entries, period=30)
    assert time.perf_counter() - start < 0.5
    assert len(png) < 300_000
