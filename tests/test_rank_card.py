"""전체 순위 한 쪽과 순위 얼굴 칸 (#97)."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, DARK, MUTED, NAME, NEUTRAL, TILE
from maple_mate.bot.rank_card import RankCell, render_rank_page

from .card_helpers import PICTURE, opened, painted, texts


def _cells(count: int, **kwargs) -> list[RankCell]:
    return [RankCell(i + 1, f"친구{i + 1}", "1억", **kwargs) for i in range(count)]


@pytest.mark.parametrize(
    ("count", "left", "height"), [(1, 1, 164), (3, 2, 244), (10, 5, 484)]
)
def test_page_fills_the_left_column_first(monkeypatch, count, left, height):
    drawn = texts(monkeypatch)
    image = opened(render_rank_page("전투력 전체 순위", 13, _cells(count)))
    assert (image.width / 2, image.height / 2) == (780, height)
    names = [(x, y, value) for value, x, y, *_ in drawn if value.startswith("친구")]
    assert [value for *_, value in sorted(names)] == [
        f"친구{i + 1}" for i in range(count)
    ]
    assert sum(x < 390 for x, *_ in names) == left
    assert {"전투력 전체 순위", "13명"} <= {value for value, *_ in drawn}


def test_first_place_paints_only_the_number(monkeypatch):
    drawn = texts(monkeypatch)
    cells = _cells(2)
    cells[0] = RankCell(1, "친구1", "1억", accent=True, mine=True)
    render_rank_page("레벨 전체 순위", 2, cells)
    colors = {value: fill for value, *_, fill in drawn}
    assert [value for value, fill in colors.items() if fill == ACCENT] == ["1"]
    assert colors["2"] == MUTED and colors["친구1"] == NAME and colors["나"] == DARK


def test_rank_one_is_not_painted_unless_asked():
    """주황은 부르는 쪽이 정한다."""
    assert painted(opened(render_rank_page("순위", 1, _cells(1))), ACCENT) is None


def test_me_pill_does_not_cover_the_name(monkeypatch):
    drawn = texts(monkeypatch)
    name = "WWMMWWMMWWMM"
    cell = RankCell(10, name, "1234억 5678만", PICTURE, mine=True)
    image = opened(render_rank_page("전투력 전체 순위", 14, [cell]))
    at = {value: x for value, x, *_ in drawn}
    pill = 2 * (24 + 362 - 8 - at["나"])  # 칸 오른쪽 끝에서 8 떨어진다
    left = at["나"] - pill / 2
    assert painted(image, NEUTRAL, (left, 68, 386, 140))[0] <= left + 1
    [shown] = [value for value in at if value.startswith("WW")]
    assert shown.endswith("…")
    assert painted(image, NAME, (at[shown], 78, 386, 106))[2] <= left


def test_tied_rank_keeps_the_name_in_place(monkeypatch):
    drawn = texts(monkeypatch)
    plain, tied = RankCell(10, "가", "1억"), RankCell(10, "나무", "1억", tied=True)
    render_rank_page("순위", 2, [plain, tied])
    at = {value: x for value, x, *_ in drawn}
    assert "공동" in at and "공동 10위" not in at
    assert at["나무"] - at["가"] == (780 - 48 + 8) / 2


def test_picture_is_optional_and_badge_adds_a_row():
    cells = [
        RankCell(1, "가", "1억", PICTURE),
        RankCell(2, "나", "1억", b"broken"),
        RankCell(100, "다🍁", "1억"),
    ]
    plain = opened(render_rank_page("순위", 3, cells))
    badge = opened(render_rank_page("순위", 3, cells, badge="챌린저스"))
    assert badge.height > plain.height
    assert painted(badge, TILE, near=3) == painted(plain, TILE, near=3)
