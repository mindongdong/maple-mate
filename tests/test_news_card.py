"""레벨 카드 (#97) — 이름·점·격차의 주황이 따로 움직이고, 그림이 없어도 그린다."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, BADGE_BG, DARK, NAME, TEXT
from maple_mate.bot.news_card import Gap, RaceCard, Runner, render_race_card

from .card_helpers import PICTURE, opened, painted, texts

_NAMES, _GAPS, _BAR = (0, 262, 780, 300), (0, 0, 780, 70), (0, 353, 780, 375)
_STALE = "챌린저스 · 12월 28일 09:40 기준 · 지금 값이 아니에요"


def _runners(count=3, **last) -> list[Runner]:
    people = [Runner(f"친구{i}", "Lv.287", 287 + i / 2, PICTURE) for i in range(count)]
    people[-1] = Runner("친구", "Lv.288", 288.4, PICTURE, **last)
    return people


@pytest.mark.parametrize("part", ["name", "dot", "gap", None])
def test_name_dot_and_gap_are_painted_separately(part):
    runners = _runners(accent_name=part == "name", accent_dot=part == "dot")
    gaps = [Gap("0.5레벨 차"), Gap("0.4레벨 차", accent=part == "gap")]
    image = opened(render_race_card(RaceCard(runners, gaps)))
    painted_parts = {
        name
        for name, box in (("name", _NAMES), ("dot", _BAR), ("gap", _GAPS))
        if painted(image, ACCENT, box)
    }
    assert painted_parts == ({part} if part else set())


def test_missing_or_broken_picture_becomes_silhouette():
    runners = [
        Runner("가", "Lv.287", 287.1, None),
        Runner("나", "Lv.287", 287.2, b"broken"),
    ]
    assert opened(render_race_card(RaceCard(runners, [Gap("동률")]))).size == (
        1560,
        840,
    )


@pytest.mark.parametrize("count", [2, 3])
@pytest.mark.parametrize("caption", ["", "지난 7일 동안 0.4레벨 올랐어요"])
def test_long_badge_covers_neither_character_nor_caption(monkeypatch, count, caption):
    drawn = texts(monkeypatch)
    gaps = [Gap("0.5레벨 차")] * (count - 1)
    card = RaceCard(_runners(count), gaps, caption=caption, badge=_STALE)
    image = opened(render_race_card(card))
    _, top, _, bottom = painted(image, BADGE_BG)
    assert top > 370  # 막대 아래
    assert bottom < image.height / 2
    if caption:
        [y] = [y for value, _, y, *_ in drawn if value == caption]
        assert top > y + 18


def test_text_colors_stay_readable(monkeypatch):
    drawn = texts(monkeypatch)
    render_race_card(RaceCard(_runners(2), [Gap("0.5레벨 차")]))
    colors = {value: fill for value, *_, fill in drawn}
    assert colors["친구"] == NAME and colors["Lv.288"] in (TEXT, DARK)


def test_invisible_owner_falls_back_to_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    runners = _runners(2)
    runners[0] = Runner("\u3164\u3164", "Lv.287", 287, PICTURE, alt_name="단풍이")
    render_race_card(RaceCard(runners, [Gap("동률")]))
    assert "단풍이" in {value for value, *_ in drawn}
