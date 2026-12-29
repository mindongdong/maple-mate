"""경험치 그래프 렌더 테스트 — 예외 없이 PNG + 순수 로직(ADR-0033)."""

from __future__ import annotations

import io
from datetime import date

from PIL import Image

from maple_mate.bot import leaderboard_image
from maple_mate.bot.leaderboard_image import ExpEntry, render_progress_graph

_COLORS = leaderboard_image._LINE_COLORS


def _open(png: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(png))
    assert image.format == "PNG"
    return image.convert("RGB")


def _entries(**users) -> list[ExpEntry]:
    dates = [date(2026, 6, 7 + i) for i in range(7)]  # 06/07..06/13
    return [
        ExpEntry(nick, int(vals[-1] or 280), 50, list(zip(dates, vals)))
        for nick, vals in users.items()
    ]


def _has(image: Image.Image, color: tuple[int, int, int], box=None) -> bool:
    """팔레트 변환 오차를 감안해 그 색이 (영역 안에) 보이는지."""
    area = image.crop(box) if box else image
    colors = [c for _, c in area.getcolors()]  # 200색으로 줄인 그림이라 금방 센다
    return any(max(abs(a - b) for a, b in zip(p, color)) <= 6 for p in colors)


# ── 7일 절대 레벨 추이 그래프 ─────────────────────────────────────────────────


def test_render_graph_multi_user():
    # progress = 레벨+exp%/100. None 구간 선 끊김, 레벨업(287→288) 연속.
    entries = _entries(
        단풍이=[287.0, 287.2, 287.5, None, 288.0, 288.3, 288.7],
        주황버섯=[290.0, 290.1, 290.3, 290.4, 290.6, 290.8, 291.0],
    )
    _open(render_progress_graph(entries))


def test_render_graph_single_user():
    entries = _entries(단풍이=[None, None, None, None, None, 287.0, 287.9])
    _open(render_progress_graph(entries))


def test_person_without_points_still_gets_a_row():
    """그릴 기록이 없어도 이름·레벨은 순위 자리에 나온다. 선은 없다."""
    image = _open(render_progress_graph(_entries(기록=[287.0] * 7, 없음=[None] * 7)))
    split = leaderboard_image._ROW_X * 2
    left, right = (0, 0, split - 20, image.height), (split, 0, *image.size)
    assert _has(image, _COLORS[0], left) and _has(image, _COLORS[0], right)
    assert not _has(image, _COLORS[1], left) and _has(image, _COLORS[1], right)


def test_nobody_has_points():
    _open(render_progress_graph(_entries(단풍이=[None] * 7, 주황버섯=[None] * 7)))


def test_single_day_of_history():
    day = [(date(2026, 6, 13), 287.5)]
    _open(render_progress_graph([ExpEntry("신규", 287, 50, day)]))


def test_growth_within_one_level_still_shows_the_scale():
    """한 레벨 안에서만 올라도 세로축에 레벨이 하나는 나온다."""
    vals = [285.40 + i * 0.01 for i in range(7)]
    image = _open(render_progress_graph(_entries(단풍이=vals)))
    axis = (0, 0, leaderboard_image._X1 * 2 - 10, image.height)
    assert len(image.crop(axis).getcolors()) > 1


def test_segments_split_at_gaps():
    a, b, c = (0, 0), (1, 1), (3, 3)
    assert leaderboard_image._segments([None, a, b, None, None, c]) == [[a, b], [c]]


def test_level_ticks_are_whole_levels_and_few():
    assert leaderboard_image._level_ticks(286.4, 288.9) == [287, 288]
    assert leaderboard_image._level_ticks(287.2, 287.6) == []
    assert len(leaderboard_image._level_ticks(200.0, 280.0)) <= 7


def test_palette_has_at_least_ten_distinct_colors():
    # Top10 라인 전원 고유색 — 9·10위가 1·2위와 색 충돌하지 않도록 10색 이상.
    colors = leaderboard_image._LINE_COLORS
    assert len(colors) >= 10
    assert len(set(colors)) >= 10  # 모두 서로 다른 색


def test_render_graph_ten_users():
    # 상위 10명 라인을 한 그래프에 — 예외 없이 PNG(10색 팔레트·끝라벨 분산 경로).
    entries = _entries(**{f"유저{i:02d}": [290.0 + i * 0.1] * 7 for i in range(1, 11)})
    _open(render_progress_graph(entries))


def test_render_graph_dual_realm_crossing_lines():
    # 교차·급상승(정규화 outlier +72레벨)·동레벨 혼합 경로 예외 없이 PNG.
    entries = _entries(
        돌의정령=[None, None, 200.0, 200.5, 262.4, 272.5, 272.5],
        리본돼지=[None, None, 262.2, 266.4, 272.1, 276.1, 276.1],
        와일드보어=[None, None, 260.6, 260.7, 262.2, 272.7, 272.7],
    )
    _open(render_progress_graph(entries))


# ── 기간 확장: 날짜 비례 X축 (docs/exp-period-work-order.md) ───────


def test_x_positions_are_day_offsets_from_first_date():
    # 불균등 샘플 간격(달력 앵커 + 기준일 + 오늘 라이브)이 실제 날짜 비례로 놓인다.
    dates = [
        date(2026, 9, 28),
        date(2026, 10, 1),
        date(2026, 10, 4),
        date(2026, 10, 5),
        date(2026, 10, 7),
    ]
    assert leaderboard_image._x_positions(dates) == [0, 3, 6, 7, 9]


def test_tick_labels_thin_crowded_dates_keeping_last():
    # 앵커 끝(10/04)·기준일(10/05)·오늘(10/07)이 붙으면 오늘 라벨은 유지하고 붙은 라벨만 비운다.
    dates = [date(2026, 10, 1), date(2026, 10, 4), date(2026, 10, 5), date(2026, 10, 7)]
    xs = leaderboard_image._x_positions(dates)
    labels = leaderboard_image._tick_labels(dates, xs, min_gap=2.5)
    assert labels == ["10/01", "10/04", "", "10/07"]


def test_tick_labels_daily_keeps_all():
    dates = [date(2026, 10, d) for d in range(1, 8)]
    xs = leaderboard_image._x_positions(dates)
    assert all(leaderboard_image._tick_labels(dates, xs, min_gap=0.9))
