"""시상대 카드 (#97, #296) — 넘긴 순서대로 서고, 값이 가장 크고, 단상 높이는 순위만 따른다."""

from __future__ import annotations

import io

import pytest
from PIL import Image, ImageChops

from maple_mate.bot.canvas import (
    ACCENT,
    BRONZE,
    GOLD,
    NEUTRAL,
    SILVER,
    SIZE_VALUE,
    Canvas,
)
from maple_mate.bot.podium_card import Stand, render_podium
from maple_mate.bot.rank_card import RankCell, cell_row

from .card_helpers import far, frames, opened, text_boxes, texts, tinted

_BIG = "1234억 5678만"


def _stand(name="닉", rank=2, **kwargs) -> Stand:
    given = {"owner": f"별명{name}", "value": "1억"} | kwargs
    return Stand(name, rank=rank, **given)


def _podium(*stands, **kwargs) -> bytes:
    return render_podium(stands, **{"title": "전투력", "frame_ms": 180} | kwargs)


def _three(**kwargs) -> list[Stand]:
    """왼쪽부터 2위, 1위, 3위."""
    names = {2: "나", 1: "가", 3: "다"}
    return [_stand(n, r, **kwargs) for r, n in names.items()]


def _stages(monkeypatch) -> list[tuple]:
    """그린 단상을 (가운데 x, 위, 금속) 으로 모은다."""
    drawn: list[tuple] = []
    original = Canvas.stage

    def stage(self, x, width, top, floor, metal, shine):
        drawn.append((round(x), top, metal))
        original(self, x, width, top, floor, metal, shine)

    monkeypatch.setattr(Canvas, "stage", stage)
    return drawn


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_people_stand_in_the_given_order(monkeypatch, count):
    boxes = text_boxes(monkeypatch)
    names = ["가", "나", "다", "라", "마"][:count]
    _podium(
        *(_stand(name, i + 1, owner="", value="9억") for i, name in enumerate(names))
    )
    at = {value: (box[0] + box[2]) / 4 for value, box, _ in boxes}
    assert sorted(names, key=at.__getitem__) == names
    if count != 2:  # 단상의 숫자는 별명과 같은 가운데에 선다
        assert [at[str(i + 1)] for i in range(count)] == pytest.approx(
            [at[name] for name in names], abs=3
        )


def test_the_rank_and_the_value_are_bigger_than_names(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(*_three(value="4억 1050만", sub="−7160만"))
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["1"] > size["2"] == size["3"] > size["4억 1050만"] > size["별명가"]
    assert size["별명가"] > size["가"] == size["−7160만"]


def test_one_long_value_makes_all_values_smaller(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(*(_stand(str(i), i + 1, value=_BIG if i else "1억") for i in range(5)))
    [size] = {size for value, _, _, size, _ in drawn if value in ("1억", _BIG)}
    assert size < SIZE_VALUE


@pytest.mark.parametrize("count", [1, 2, 3, 4, 5])
def test_the_longest_words_stay_on_their_own_stand(monkeypatch, count):
    stages, boxes = _stages(monkeypatch), text_boxes(monkeypatch)
    sub = "9,999+번 중 9,999+번 성공"
    given = {"value": _BIG, "sub": sub, "owner": "W" * 32, "place": "서버 119위"}
    _podium(*(_stand("W" * 12, i + 1, **given) for i in range(count)))
    centers = [x for x, *_ in stages]
    half = (centers[1] - centers[0]) / 2 if count > 2 else 780 / 2 / max(count, 1)
    for word, (x1, _, x2, _), _ in boxes:
        if word != "전투력":
            middle = min(centers, key=lambda x: abs(x - (x1 + x2) / 4))
            assert middle - half <= x1 / 2 and x2 / 2 <= middle + half, word


def test_the_first_three_stand_on_gold_silver_and_bronze(monkeypatch):
    stages, drawn = _stages(monkeypatch), texts(monkeypatch)
    _podium(*_three())
    assert [metal for *_, metal in stages] == [SILVER, GOLD, BRONZE]
    silver, gold, bronze = (top for _, top, _ in stages)
    assert gold < silver < bronze  # 작을수록 높다
    color = {value: fill for value, *_, fill in drawn}
    for number, metal in (("1", GOLD), ("2", SILVER), ("3", BRONZE)):
        assert set(color[number][1:]) <= set(metal)


def test_the_fourth_has_no_metal(monkeypatch):
    stages = _stages(monkeypatch)
    _podium(*(_stand(str(i), i + 1) for i in range(5)))
    assert [metal for *_, metal in stages] == [GOLD, SILVER, BRONZE, *[NEUTRAL] * 2]
    tops = [top for _, top, _ in stages]
    assert tops == sorted(tops) and len(set(tops)) == 5


def test_tied_people_stand_on_the_same_metal(monkeypatch):
    """공동 1위는 둘 다 금색이다. `공동` 이라고 따로 적지 않는다."""
    stages, drawn = _stages(monkeypatch), texts(monkeypatch)
    _podium(_stand("나", 1), _stand("가", 1), _stand("다", 3))
    (_, a, one), (_, b, two), _ = stages
    assert a == b and one == two == GOLD
    assert [value for value, *_ in drawn].count("1") == 2


# ── 두 명 ───────────────────────────────────────────────────────────────────


def test_the_leader_of_two_is_orange_higher_and_bigger(monkeypatch):
    """서버 1위가 아니어도 둘 가운데 앞선 사람이다."""
    stages, drawn = _stages(monkeypatch), texts(monkeypatch)
    _podium(_stand("뒤", 7, place="서버 7위"), _stand("앞", 3, place="서버 3위"))
    (_, low, grey), (_, high, orange) = stages
    assert high < low and (grey, orange) == (NEUTRAL, ACCENT)
    small, big = (size for value, _, _, size, _ in drawn if value == "1억")
    assert small < big
    assert {"서버 7위 · 뒤", "서버 3위 · 앞"} <= {value for value, *_ in drawn}


def test_a_tie_of_two_has_no_leader(monkeypatch):
    stages, drawn = _stages(monkeypatch), texts(monkeypatch)
    _podium(_stand(rank=1), _stand(rank=1), gap="동률")
    assert len({(top, metal) for _, top, metal in stages}) == 1
    assert not any(tinted(fill, ACCENT) for *_, fill in drawn)
    assert "동률" in [value for value, *_ in drawn]


def test_the_gap_of_two_is_the_biggest_word(monkeypatch):
    drawn = texts(monkeypatch)
    _podium(
        _stand(rank=2),
        _stand(rank=1),
        gap="+7160만",
        gap_note=("별명닉", " 님이 앞서요"),
    )
    size = {value: size for value, _, _, size, _ in drawn}
    assert size["+7160만"] == max(size.values())
    [(x, color)] = {(x, fill) for v, x, *_, fill in drawn if v == "+7160만"}
    assert x == 390 and tinted(color, ACCENT)
    assert "별명닉 님이 앞서요" in size


def test_a_long_nickname_is_cut_and_loses_what_cannot_be_drawn(monkeypatch):
    drawn = texts(monkeypatch)
    owner = "아주아주아주아주 긴 서버 별명이에요 정말로🍁"
    _podium(_stand(owner=owner), _stand(rank=1))
    words = [value for value, *_ in drawn]
    [shown] = [word for word in words if word.startswith("아주아주")]
    assert shown.endswith("…") and not any("🍁" in word for word in words)


# ── 얼굴 칸 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("count", "rows"), [(0, 0), (1, 1), (3, 1), (4, 2), (6, 2), (7, 3)]
)
def test_cells_sit_below_and_gather_in_the_middle(monkeypatch, count, rows):
    drawn = texts(monkeypatch)
    bare = opened(_podium(*_three())).height / 2
    cells = [RankCell(4 + i, f"칸{i}", "", "2억") for i in range(count)]
    image = opened(_podium(*_three(), cells=cells))
    assert image.height / 2 == bare + (rows * cell_row(cells) + 10 if rows else 0)
    at = {value: (x, y) for value, x, y, *_ in drawn}
    assert len({at[f"칸{i}"][1] for i in range(count)}) == rows
    assert all(at[f"칸{i}"][1] > at["별명가"][1] for i in range(count))
    if count in (4, 7):  # 혼자 남은 칸은 가운데
        assert at[f"칸{count - 1}"][0] == pytest.approx(at["칸1"][0])


def _far(a: Image.Image, b: Image.Image) -> int:
    """가장 많이 다른 곳의 차이. 압축하며 조금씩 흔들린다."""
    return max(high for _, high in ImageChops.difference(a, b).getextrema())


def test_cells_are_drawn_once_and_stay_still(monkeypatch):
    drawn = texts(monkeypatch)
    stands = [_stand(frames=[_frame(i) for i in range(4)])] * 3
    cells = [RankCell(4 + i, f"칸{i}", "", "2억") for i in range(7)]
    moving = Image.open(io.BytesIO(_podium(*stands, cells=cells)))
    assert [value for value, *_ in drawn].count("칸6") == 1
    below = []
    for i in range(4):
        moving.seek(i)
        below.append(moving.convert("RGB").crop((0, 1100, *moving.size)))
    assert moving.n_frames == 4
    assert all(_far(below[0], frame) <= 40 for frame in below)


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
    moving = Image.open(io.BytesIO(_podium(*stands)))
    assert (moving.n_frames, moving.info["loop"]) == (4, 0)  # 걷기는 이어진다
    assert getattr(Image.open(io.BytesIO(_podium(_stand()))), "n_frames", 1) == 1


@pytest.mark.parametrize("count", [1, 2, 3, 5])
def test_without_motion_it_is_one_step_of_the_walk(count):
    """`CARD_MOTION=0` 이면 걷는 그림의 둘째 장(`A02.1`) 그대로 멈춘다."""
    walk = [_frame(i * 6) for i in range(4)]
    stands = [_stand(rank=i + 1, frames=walk) for i in range(count)]
    walking, still = frames(_podium(*stands)), frames(_podium(*stands, motion=False))
    assert len(walking) == 4 and len(still) == 1
    off = [far(still[0][0], frame) for frame, _ in walking]
    assert off[1] < 60 < min(off[0], off[2], off[3])
