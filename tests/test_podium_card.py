"""시상대 카드 (#97, #296) — 넘긴 순서대로 서고, 값이 가장 크고, 단상 높이는 순위만 따른다."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from maple_mate.bot.canvas import ACCENT, DARK, MUTED, NAME, STAND, TEXT, TILE
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.rank_card import RankCell

from .card_helpers import opened, painted, text_boxes, texts

_BIG = "1234억 5678만"
_FLOOR = 392


def _stand(name="닉", rank=2, **kwargs) -> Stand:
    given = {"owner": f"별명{name}", "value": "1억"} | kwargs
    return Stand(name, rank=rank, **given)


def _podium(*stands, **kwargs) -> bytes:
    return render_podium(stands, **{"title": "전투력", "frame_ms": 180} | kwargs)


def _three(**kwargs) -> list[Stand]:
    """왼쪽부터 2위, 1위, 3위."""
    names = {2: "나", 1: "가", 3: "다"}
    return [_stand(n, r, accent=r == 1, **kwargs) for r, n in names.items()]


def _heights(image: Image.Image, colors, centers, floor: int) -> list[int]:
    """단상마다 바닥에서 위 모서리까지. 실루엣이 닿지 않는 왼쪽 끝 가까이를 잰다."""
    found = []
    for color, x in zip(colors, centers, strict=True):
        box = painted(image, color, (x - 100, floor - 140, x - 90, floor))
        found.append(round(floor - box[1]))
    return found


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_people_stand_in_the_given_order(monkeypatch, count):
    drawn = texts(monkeypatch)
    names = ["가", "나", "다", "라", "마"][:count]
    _podium(*(_stand(name, i + 1, owner="") for i, name in enumerate(names)))
    at = {value: x for value, x, *_ in drawn}
    assert sorted(names, key=at.__getitem__) == names
    middles = [at[name] - at[names[0]] for name in names]
    assert [at[f"{i + 1}위"] - at["1위"] for i in range(count)] == pytest.approx(
        middles, abs=6
    )


def test_the_value_is_the_biggest_and_the_nickname_beats_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    stands = _three(value="4억 1050만", sub="1위와 7160만 차")
    _podium(*stands, cells=[RankCell(4, "라", "별명라", "3억")])
    size = {value: size for value, _, _, size, _ in drawn}
    assert size.pop("4억 1050만") > max(size.values())
    assert size["별명가"] > size[" · 가"]
    assert size["1위와 7160만 차"] == 20


def test_one_long_value_makes_all_values_smaller(monkeypatch):
    drawn = texts(monkeypatch)
    two, one, three = _three()
    _podium(two, _stand("가", 1, value=_BIG, accent=True), three)
    assert {size for value, _, _, size, _ in drawn if value in ("1억", _BIG)} == {28}


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_the_longest_power_fits_its_stand(monkeypatch, count):
    boxes = text_boxes(monkeypatch)
    stands = [_stand("가", i + 1, value=_BIG) for i in range(count)]
    image = opened(_podium(*stands))
    found = sorted(box for value, box, _ in boxes if value == _BIG)
    assert len(found) == count
    for left, top, right, bottom in found:
        middle = (left + right) / 4, (top + bottom) / 4
        stand = painted(
            image, STAND, (middle[0] - 130, 385, middle[0] + 130, 390), near=3
        )
        assert stand[0] <= left / 2 - 3 and right / 2 + 3 <= stand[2]


@pytest.mark.parametrize("accents", [(), (1,), (0, 1)])
def test_only_accent_stands_are_orange(accents):
    """1위가 없는 카드는 아무도, 공동 1위는 모두 칠한다."""
    stands = [_stand(accent=i in accents) for i in range(3)]
    image = opened(_podium(*stands))
    for i in range(3):
        x = 36 + i * 240  # 단상 폭 228, 사이 12
        box = (x, _FLOOR - 10, x + 228, _FLOOR)
        assert (painted(image, ACCENT, box) is not None) == (i in accents)
        assert (painted(image, STAND, box) is None) == (i in accents)


def test_only_the_rank_sets_the_height():
    image = opened(_podium(*_three(value="1억")))
    assert image.size == (1560, 960)
    colors, centers = (STAND, ACCENT, STAND), (150, 390, 630)
    assert _heights(image, colors, centers, _FLOOR) == [110, 132, 92]


def test_tied_people_stand_at_the_same_height():
    tied = {"rank": 2, "tied": True}
    image = opened(_podium(_stand("나", **tied), _three()[1], _stand("다", **tied)))
    colors, centers = (STAND, ACCENT, STAND), (150, 390, 630)
    assert _heights(image, colors, centers, _FLOOR) == [110, 132, 110]


@pytest.mark.parametrize(
    ("ranks", "heights"), [((7, 6), [70, 92]), ((1, 2), [92, 70]), ((3, 3), [92, 92])]
)
def test_the_leader_of_two_stands_higher(ranks, heights):
    """누가 앞선 사람인지는 이 두 사람 가운데서 본다."""
    image = opened(_podium(*(_stand(rank=rank) for rank in ranks)))
    assert image.size == (1560, 1000)
    assert _heights(image, (STAND, STAND), (170, 610), 412) == heights


def test_the_gap_sits_between_two(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(_podium(_stand(), _stand(rank=1), gap="7160만 차"))
    [(x, color)] = {(x, color) for v, x, *_, color in drawn if v == "7160만 차"}
    assert (x, color) == (390, DARK)
    left, _, right, bottom = painted(image, ACCENT)
    assert 295 < left < right < 485 and bottom < 412
    assert painted(opened(_podium(_stand(), _stand(rank=1))), ACCENT) is None


def test_colors_on_the_stands(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(*_three(value="1억", sub="차이"))
    colors = {(value, color) for value, *_, color in drawn}
    assert {("1억", DARK), ("1억", NAME), ("차이", DARK), ("차이", TEXT)} <= colors


def test_me_survives_a_long_nickname(monkeypatch):
    drawn = texts(monkeypatch)
    owner = "아주아주아주아주 긴 서버 별명이에요🍁"
    _podium(_stand(owner=owner, mine=True), _stand(rank=1))
    words = [value for value, *_ in drawn]
    assert " (나)" in words
    [shown] = [word for word in words if word.startswith("아주아주")]
    assert shown.endswith("…") and not any("🍁" in word for word in words)


def test_tied_rank_is_written_as_shared(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(_stand("가", 1, tied=True, accent=True), _stand("나", 3))
    colors = {value: fill for value, *_, fill in drawn}
    assert colors["공동 1위"] == colors["별명가"] == ACCENT
    assert (colors["3위"], colors["별명나"], colors[" · 나"]) == (TEXT, NAME, MUTED)


# ── 얼굴 칸 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_face_cells_sit_below_and_gather_in_the_middle(monkeypatch, count):
    drawn = texts(monkeypatch)
    cells = [RankCell(5 + i, "별사탕", "", "2억", mine=i == 1) for i in range(count)]
    image = opened(_podium(*_three(), cells=cells))
    assert image.height / 2 == (572 if count else 480)
    if count:
        box = painted(image, TILE, (0, 470, 780, 572), near=3)
        left, top, right, bottom = box
        assert (top, bottom) == pytest.approx((476, 548), abs=1)
        assert left == pytest.approx(780 - right, abs=1)
        assert right - left == pytest.approx(count * 238.7 + (count - 1) * 8, abs=2)
    assert ("나" in [value for value, *_ in drawn]) == (count > 1)


@pytest.mark.parametrize(("count", "rows"), [(4, 2), (6, 2), (7, 3)])
def test_more_cells_take_more_rows(monkeypatch, count, rows):
    drawn = texts(monkeypatch)
    cells = [RankCell(4 + i, f"칸{i}", "", "2억") for i in range(count)]
    image = opened(_podium(*_three(), cells=cells))
    assert image.height / 2 == 492 + rows * 80
    at = {value: (x, y) for value, x, y, *_ in drawn}
    rows_of = [{at[f"칸{i}"][1] for i in range(k, min(k + 3, count))} for k in (0, 3)]
    assert [len(ys) for ys in rows_of] == [1, 1]
    if count in (4, 7):  # 혼자 남은 칸은 가운데
        assert at[f"칸{count - 1}"][0] == pytest.approx(at["칸1"][0])


def test_cells_are_drawn_once_and_stay_still(monkeypatch):
    drawn = texts(monkeypatch)
    stands = [_stand(frames=[_frame(i) for i in range(4)])] * 3
    cells = [RankCell(4 + i, f"칸{i}", "", "2억") for i in range(7)]
    gif = Image.open(io.BytesIO(_podium(*stands, cells=cells)))
    assert [value for value, *_ in drawn].count("칸6") == 1
    below = []
    for i in range(4):
        gif.seek(i)
        below.append(gif.convert("RGB").crop((0, 790, *gif.size)).tobytes())
    assert gif.n_frames == 4 and len(set(below)) == 1


# ── 제목 줄과 걷기 ──────────────────────────────────────────────────────────


def test_marks_share_the_title_row_and_keep_the_height(monkeypatch):
    drawn = texts(monkeypatch)
    plain = opened(_podium(*_three()))
    marked = opened(_podium(*_three(), challengers=True, stale=True, note="최근 7일"))
    assert marked.size == plain.size
    rows = {value: y for value, _, y, *_ in drawn}
    words = ("전투력", "챌린저스", "최근 7일", "지금 값이 아니에요")
    assert all(rows[word] < 60 for word in words)


def _frame(shift: int) -> bytes:
    frame = Image.new("RGBA", (300, 300))
    frame.paste((200, 30, 30, 255), (130 + shift, 140, 170 + shift, 200))
    out = io.BytesIO()
    frame.save(out, "PNG")
    return out.getvalue()


def test_walks_when_any_picture_arrived():
    walk = [_frame(i) for i in range(4)]
    stands = [_stand(frames=walk), _stand(frames=[b"broken"] * 4)]
    gif = Image.open(io.BytesIO(_podium(*stands)))
    assert (gif.n_frames, gif.info["loop"]) == (4, 0)  # 걷기는 이어진다
    assert Image.open(io.BytesIO(_podium(_stand()))).n_frames == 1
