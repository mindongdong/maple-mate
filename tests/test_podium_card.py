"""시상대 카드 (#97) — 넘긴 순서대로 서고, 색·순위·높이는 부르는 쪽이 정한 대로다."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageChops

from maple_mate.bot.canvas import ACCENT, MUTED, NAME, TILE
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.rank_card import RankCell

from .card_helpers import opened, painted, texts

_FLOOR = 350


def _stand(name="닉", ratio=1.0, rank=2, **kwargs) -> Stand:
    return Stand(name, kwargs.pop("owner", "별명"), "1억", ratio, rank, **kwargs)


def _podium(*stands, **kwargs) -> bytes:
    return render_podium(stands, frame_ms=180, **kwargs)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_people_stand_in_the_given_order(monkeypatch, count):
    drawn = texts(monkeypatch)
    names = ["가", "나", "다"][:count]
    _podium(*(_stand(name, rank=9 - i) for i, name in enumerate(names)))
    at = {value: x for value, x, *_ in drawn}
    assert sorted(names, key=at.__getitem__) == names
    assert [at[f"{9 - i}위"] for i in range(count)] == [at[n] for n in names]


@pytest.mark.parametrize("accents", [(), (1,), (0, 1)])
def test_only_accent_stands_are_orange(accents):
    """1위가 없는 카드는 아무도, 공동 1위는 모두 칠한다."""
    stands = [_stand(accent=i in accents) for i in range(3)]
    image = opened(_podium(*stands))
    for i in range(3):
        x = 91 + i * 214  # 단상 폭 170, 사이 44
        found = painted(image, ACCENT, (x, _FLOOR - 10, x + 170, _FLOOR))
        assert (found is not None) == (i in accents)


def test_ratio_sets_the_height():
    """높이는 46 + 74 × ratio. 주황으로 칠해 잰다."""
    image = opened(_podium(*(_stand(ratio=r, accent=True) for r in (0.5, 1, 0))))
    assert image.size == (1560, 900)
    for i, height in enumerate((83, 120, 46)):
        x = 91 + i * 214
        _, top, _, _ = painted(image, ACCENT, (x, 200, x + 170, _FLOOR))
        assert top == pytest.approx(_FLOOR - height, abs=1)


def test_me_survives_a_long_nickname(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(_stand(owner="아주아주아주아주 긴 서버 별명이에요🍁", mine=True), _stand())
    [mine] = [value for value, *_ in drawn if value.endswith(" (나)")]
    assert mine.startswith("아주아주") and "…" in mine
    assert not any("🍁" in value for value, *_ in drawn)


def test_me_without_a_nickname(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(_stand(owner="", mine=True))
    assert "(나)" in [value for value, *_ in drawn]


def test_tied_rank_is_written_as_shared(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(_stand(rank=1, tied=True, accent=True), _stand(rank=3))
    colors = {value: fill for value, *_, fill in drawn}
    assert colors["공동 1위"] == ACCENT and colors["3위"] == MUTED
    assert colors["닉"] == NAME


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_face_cells_sit_below_and_gather_in_the_middle(monkeypatch, count):
    drawn = texts(monkeypatch)
    cells = [RankCell(5 + i, "별사탕", "2억", mine=i == 1) for i in range(count)]
    image = opened(_podium(*[_stand()] * 3, cells=cells))
    assert image.height / 2 == (546 if count else 450)
    if count:
        left, top, right, bottom = painted(image, TILE, (0, 450, 780, 546), near=3)
        assert (top, bottom) == pytest.approx((450, 522), abs=1)
        assert left == pytest.approx(780 - right, abs=1)
        assert right - left == pytest.approx(count * 238.7 + (count - 1) * 8, abs=2)
    assert ("나" in [value for value, *_ in drawn]) == (count > 1)


@pytest.mark.parametrize(("count", "rows"), [(4, 2), (6, 2), (7, 3)])
def test_more_cells_take_more_rows(monkeypatch, count, rows):
    drawn = texts(monkeypatch)
    cells = [RankCell(4 + i, f"칸{i}", "2억") for i in range(count)]
    image = opened(_podium(*[_stand()] * 3, cells=cells))
    assert image.height / 2 == 466 + rows * 80
    at = {value: (x, y) for value, x, y, *_ in drawn}
    rows_of = [{at[f"칸{i}"][1] for i in range(k, min(k + 3, count))} for k in (0, 3)]
    assert [len(ys) for ys in rows_of] == [1, 1]
    if count in (4, 7):  # 혼자 남은 칸은 가운데
        assert at[f"칸{count - 1}"][0] == pytest.approx(at["칸1"][0])


def test_cells_are_drawn_once_and_stay_still(monkeypatch):
    drawn = texts(monkeypatch)
    stands = [_stand(frames=[_frame(i) for i in range(4)])] * 3
    cells = [RankCell(4 + i, f"칸{i}", "2억") for i in range(7)]
    gif = Image.open(io.BytesIO(_podium(*stands, cells=cells, badge="챌린저스")))
    assert [value for value, *_ in drawn].count("칸6") == 1
    below = []
    for i in range(4):
        gif.seek(i)
        below.append(gif.convert("RGB").crop((0, 900, *gif.size)).tobytes())
    assert gif.n_frames == 4 and len(set(below)) == 1


def test_badge_adds_a_row_and_moves_nothing_else():
    cells = [RankCell(5, "별사탕", "2억")]
    plain = opened(_podium(_stand(), _stand(), cells=cells))
    stale = opened(_podium(_stand(), _stand(), cells=cells, badge="챌린저스"))
    assert stale.height > plain.height
    kept = 522 * 2
    a, b = (image.crop((0, 0, 1560, kept)) for image in (plain, stale))
    difference = ImageChops.difference(a, b).getextrema()
    assert max(high for _, high in difference) <= 12  # GIF 팔레트 차이


def _frame(shift: int) -> bytes:
    frame = Image.new("RGBA", (300, 300))
    frame.paste((200, 30, 30, 255), (130 + shift, 140, 170 + shift, 200))
    out = io.BytesIO()
    frame.save(out, "PNG")
    return out.getvalue()


def test_walks_when_any_picture_arrived():
    walk = [_frame(i) for i in range(4)]
    stands = [_stand(frames=walk), _stand(frames=[b"broken"] * 4)]
    assert Image.open(io.BytesIO(_podium(*stands))).n_frames == 4
    assert Image.open(io.BytesIO(_podium(_stand()))).n_frames == 1
