"""경험치 그래프 PNG 렌더 — 레벨 추이 선 + 오른쪽 얼굴 순위 (순수 렌더, `asyncio.to_thread` 전제).

진행도(= 레벨 + exp%/100)를 **절대값 그대로** 그린다 — 선 높이 = 총 레벨이라 그래프 순위가 곧
레벨 순위다(ADR-0011). 선 끝마다 가는 선으로 얼굴·이름·레벨을 이어, 오른쪽을 위에서부터 읽으면
순위표가 된다(ADR-0033). X축은 샘플 날짜의 실제 날짜 비례. None 구간은 선이 끊기고, 그릴 점이
하나도 없는 사람도 얼굴과 레벨은 순위 자리에 나온다. 인원(최대 10명)은 호출측이 정한다.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from PIL import Image, ImageDraw

from . import texts
from .canvas import CHALLENGERS, MUTED, SCALE, TEXT, Canvas, load_character

# 라인 색 팔레트(순환) — 다크 배경 대비 좋은 톤. 10색 모두 고유라 상위 10개 라인은 색만으로 구별된다.
_LINE_COLORS = (
    (255, 168, 76),  # 메이플 오렌지
    (74, 165, 225),  # 블루
    (121, 201, 64),  # 그린
    (240, 110, 170),  # 핑크
    (159, 112, 216),  # 퍼플
    (250, 204, 21),  # 골드
    (96, 214, 200),  # 틸
    (225, 96, 96),  # 레드
    (184, 212, 74),  # 라임
    (122, 140, 255),  # 인디고
)
_GRID = (58, 61, 67)

# ── 치수(논리 픽셀) ──────────────────────────────────────────────────────────
_W = 780
_PAD = 28
_X1, _X2 = 80, 514  # 첫 날짜 · 오늘
_ROW_X = 574  # 얼굴 왼쪽
_ROW_H, _MIN_H = 53, 300
_AXIS_H = 30  # 날짜 글씨 자리
_TAG_W = 18  # "챌" 표시 자리
_SMOOTH = 2  # 선만 더 크게 그려 줄인다(계단 방지)


@dataclass(frozen=True)
class ExpEntry:
    """그래프 한 줄. points = [(날짜, 진행도|None)] — 모든 사람의 날짜는 같다."""

    name: str
    level: int
    percent: int | None
    points: Sequence[tuple[date, float | None]] = ()
    face: bytes | None = None  # 캐릭터 PNG(300×300)
    challengers: bool = False  # 본서버와 섞어 볼 때 이름 옆에 "챌" 표시


def _x_positions(dates: Sequence[date]) -> list[int]:
    """샘플 날짜 → 첫 날짜 기준 일수 오프셋(불균등 간격을 실제 날짜 비례로 배치)."""
    return [(d - dates[0]).days for d in dates]


def _tick_labels(dates: Sequence[date], xs: list[int], min_gap: float) -> list[str]:
    """X축 날짜 라벨 — 오른쪽(오늘)부터 훑어 직전 라벨과 min_gap 미만으로 붙은 날짜는 비운다."""
    labels = [""] * len(dates)
    last_x: float | None = None
    for i in range(len(dates) - 1, -1, -1):
        if last_x is None or last_x - xs[i] >= min_gap:
            labels[i] = f"{dates[i]:%m/%d}"
            last_x = xs[i]
    return labels


def _level_ticks(low: float, high: float) -> list[int]:
    """Y축 정수 레벨 눈금 — 많아야 6개."""
    step = max(1, math.ceil((high - low) / 6))
    return [v for v in range(math.ceil(low), math.floor(high) + 1) if v % step == 0]


def _segments(points: Sequence[tuple[float, float] | None]) -> list[list]:
    """None 에서 끊어 이어진 구간들로 나눈다."""
    out: list[list] = [[]]
    for point in points:
        if point is None:
            out.append([])
        else:
            out[-1].append(point)
    return [segment for segment in out if segment]


def render_progress_graph(entries: Sequence[ExpEntry]) -> bytes:
    """순위순 1~10명 → PNG 바이트."""
    rows_h = max(_MIN_H, _ROW_H * len(entries))
    c = Canvas(_W, rows_h + _PAD * 2)
    row_h = rows_h / len(entries)
    size = round(min(row_h - 6, 64))  # 얼굴 크기

    dates = [d for d, _ in entries[0].points]
    values = [v for e in entries for _, v in e.points if v is not None]
    ends: list[tuple[float, float] | None] = [None] * len(entries)
    if values:
        bottom = _PAD + rows_h - _AXIS_H
        # 데이터 실범위에 맞춘다(작은 레벨차도 보이게) — 전원 같은 값이면 1레벨 폭.
        pad = max((max(values) - min(values)) * 0.08, 0.1)
        low, high = min(values) - pad, max(values) + pad
        if not _level_ticks(low, high):  # 한 레벨 안에서만 움직였으면 눈금이 없다
            low = math.floor(low)
        xs = _x_positions(dates)
        span = xs[-1] or 1

        def at(x: int, value: float) -> tuple[float, float]:
            return (
                _X1 + (_X2 - _X1) * x / span if xs[-1] else _X2,
                bottom - (value - low) / (high - low) * (bottom - _PAD),
            )

        for level in _level_ticks(low, high):
            y = at(0, level)[1]
            c.box(_X1, y - 0.5, _X2, y + 0.5, 0, _GRID)
            c.text(_PAD, y, str(level), 16, MUTED, anchor="lm")
        for x, label in zip(xs, _tick_labels(dates, xs, span / 4)):
            anchor = "ra" if x == xs[-1] else "la" if x == 0 else "ma"
            c.text(at(x, low)[0], bottom + 10, label, 16, MUTED, anchor=anchor)

        lines = [
            _segments(
                [None if v is None else at(x, v) for x, (_, v) in zip(xs, e.points)]
            )
            for e in entries
        ]
        ends = [segments[-1][-1] if segments else None for segments in lines]
        _draw_lines(c, lines, ends, row_h)
    else:
        middle = (_X1 + _X2) / 2, _PAD + rows_h / 2
        c.text(*middle, texts.ME_LEVEL_NO_POINTS, 18, MUTED, anchor="mm")

    for i, entry in enumerate(entries):
        color = _LINE_COLORS[i % len(_LINE_COLORS)]
        middle = _PAD + row_h * (i + 0.5)
        c.face(load_character(entry.face), _ROW_X, middle - size / 2, size)
        big = 18 if len(entries) > 5 else 20
        x = _ROW_X + size + 10
        name_size, room = big, _W - x - 8
        if entry.challengers:  # 표시 자리만큼 이름을 줄인다
            name_size, room = 18, room - _TAG_W
        name = c.fit(entry.name, name_size, True, room)
        c.text(x, middle - 1, name, name_size, color, bold=True, anchor="ls")
        if entry.challengers:
            tag_x = x + c.width(name, name_size, True) + 4
            c.text(tag_x, middle - 2, "챌", 14, CHALLENGERS, bold=True, anchor="ls")
        level = f"Lv.{entry.level} "
        c.text(x, middle + 4, level, big - 2, TEXT, anchor="la")
        if entry.percent is not None:
            x += c.width(level, big - 2, False)
            c.text(x, middle + 4, f"({entry.percent}%)", big - 2, MUTED, anchor="la")
    return c.png()


def _draw_lines(c: Canvas, lines: list, ends: list, row_h: float) -> None:
    """선·끝점·얼굴로 가는 연결선. 뒤 순위부터 그려 1위 선이 맨 위에 온다."""
    k = SCALE * _SMOOTH
    layer = Image.new("RGBA", (c.image.width * _SMOOTH, c.image.height * _SMOOTH))
    draw = ImageDraw.Draw(layer)
    for i in reversed(range(len(lines))):
        color = _LINE_COLORS[i % len(_LINE_COLORS)]
        if ends[i] is None:
            continue

        def dot(point, radius):
            x, y = point
            draw.ellipse(
                [v * k for v in (x - radius, y - radius, x + radius, y + radius)],
                fill=color,
            )

        middle = _PAD + row_h * (i + 0.5)
        x, y = ends[i]
        link = [(x * k, y * k), ((_ROW_X - 8) * k, middle * k)]
        draw.line(link, fill=color, width=round(1.5 * k))
        for segment in lines[i]:
            if len(segment) == 1:
                dot(segment[0], 2.5)  # 앞뒤가 끊긴 하루는 점으로
            else:
                flat = [(x * k, y * k) for x, y in segment]
                draw.line(flat, fill=color, width=3 * k, joint="curve")
        dot(ends[i], 6)
    # 투명색이 가장자리에 섞이지 않게 배경 위에 얹은 뒤 줄인다.
    base = c.image.resize(layer.size, Image.Resampling.NEAREST)
    base.paste(layer, (0, 0), layer)
    c.image.paste(base.resize(c.image.size, Image.Resampling.LANCZOS))
