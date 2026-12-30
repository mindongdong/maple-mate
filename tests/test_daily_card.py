"""일일 소식 카드 (#126) — 인원에 따른 모양, 순서, 주황, 긴 이름."""

from __future__ import annotations

import pytest

from maple_mate.bot.canvas import ACCENT, BADGE_ROW, MUTED, NAME, TEXT
from maple_mate.bot.daily_card import (
    MAX_STARS,
    EnhanceStar,
    Star,
    render_daily,
    render_enhance,
)
from maple_mate.bot.tokens import COLOR

from .card_helpers import PICTURE, opened, painted, texts

_LONG = "W" * 32
_FULL = ("Lv.300", "전투력 10억", "유니온 12,000")


def _stars(count: int, feats=("Lv.288",)) -> list[Star]:
    return [Star(f"친구{i}", feats, PICTURE) for i in range(count)]


def test_one_person_is_the_only_one_in_orange(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_daily([Star("민지", _FULL, PICTURE)]))
    assert image.size == (1560, 472)
    assert [(text, color) for text, *_, color in drawn] == [
        ("Lv.300 · 전투력 10억 · 유니온 12,000 달성!", ACCENT),
        ("민지", NAME),
    ]


@pytest.mark.parametrize("count", [2, 3, 4, MAX_STARS])
def test_nobody_is_orange_when_everyone_is_celebrated(monkeypatch, count):
    drawn = texts(monkeypatch)
    image = opened(render_daily(_stars(count)))
    assert painted(image, ACCENT) is None
    assert {color for *_, color in drawn} == {NAME, TEXT}
    assert [text for text, *_ in drawn if text.startswith("친구")] == [
        f"친구{i}" for i in range(count)
    ]


def test_two_or_three_stand_side_by_side_with_one_feat_a_line(monkeypatch):
    drawn = texts(monkeypatch)
    render_daily([Star("민지", _FULL, PICTURE), Star("하늘", ("Lv.286",), None)])
    lines = [(text, x) for text, x, *_ in drawn]
    assert lines == [
        ("민지", 234),
        *((feat, 234) for feat in _FULL),
        ("하늘", 546),
        ("Lv.286", 546),
    ]


def test_four_or_more_are_rows_from_top_to_bottom(monkeypatch):
    drawn = texts(monkeypatch)
    render_daily(_stars(4, _FULL))
    joined = [y for text, _, y, *_ in drawn if text == " · ".join(_FULL)]
    assert len(joined) == 4 and joined == sorted(joined)


@pytest.mark.parametrize("count", [1, 2, 3, 4, MAX_STARS])
def test_badge_adds_a_row_at_the_bottom(count):
    plain, marked = (
        opened(render_daily(_stars(count), badge=badge)).height / 2
        for badge in (None, "챌린저스")
    )
    # 얼굴 줄은 아래 여백이 표시 위의 여백으로 바뀐다
    assert marked - plain == BADGE_ROW - (8 if count > 3 else 0)


@pytest.mark.parametrize("count", [1, 3, 4])
def test_long_names_are_cut_and_emoji_names_use_the_character(monkeypatch, count):
    drawn = texts(monkeypatch)
    stars = [Star(_LONG, _FULL, None), *_stars(count - 1)]
    stars[-1] = Star("🔥🔥", _FULL, None, "단풍이") if count > 1 else stars[-1]
    render_daily(stars)
    written = [text for text, *_ in drawn]
    assert any(text.startswith("WW") and text.endswith("…") for text in written)
    assert count == 1 or "단풍이" in written


@pytest.mark.parametrize("count", [1, 2, 3])
def test_rows_can_be_asked_for_few_people(monkeypatch, count):
    drawn = texts(monkeypatch)
    image = opened(render_daily(_stars(count, ("22성 성공",)), rows=True))
    assert image.height / 2 == 24 * 2 + count * 80 - 8
    assert painted(image, ACCENT) is None
    assert [size for _, _, _, size, _ in drawn] == [24, 28] * count


def test_a_long_row_keeps_room_for_the_name(monkeypatch):
    drawn = texts(monkeypatch)
    render_daily(
        [Star(_LONG, ("가나다라… 님 외 10명 다시 역전",) * 3, None)], rows=True
    )
    feats, name = (text for text, *_ in drawn)
    assert feats.endswith("…") and name.startswith("WWW") and name.endswith("…")


def test_the_rest_of_a_row_is_never_cut(monkeypatch):
    """`외 N건` 은 늘 남고, 이름이 짧으면 그만큼 한 일을 더 적는다."""
    feats = ("Lv.288", "하은 님 외 1명을 다시 역전", "레전드리", "22성 성공 2번")
    drawn = texts(monkeypatch)
    stars = [Star(name, feats, None, rest="외 3건") for name in ("민지", _LONG)]
    render_daily(stars, rows=True)
    short, name, long, _ = (text for text, *_ in drawn)
    assert short.endswith("… · 외 3건") and long.endswith("… · 외 3건")
    assert len(short) > len(long) and name == "민지"


@pytest.mark.parametrize("count", [1, 2, 3, MAX_STARS])
def test_a_power_overtake_fits_the_row(monkeypatch, count):
    """긴 상대 이름은 `news/messages.py` 가 먼저 줄인다 (#285)."""
    feat = "전투력으로 WWWW… 님 외 10명을 역전"
    drawn = texts(monkeypatch)
    png = render_daily([Star(_LONG, (feat,), PICTURE)] * count, rows=True)
    assert [text for text, *_ in drawn][::2] == [feat] * count
    assert len(png) < 300_000


# ── 강화 소식 (#125) ────────────────────────────────────────────────────────


def _enhanced(**kwargs) -> EnhanceStar:
    given = {
        "name": "민지",
        "character": "단풍이",
        "first": "★ 22성 성공!",
        "color": COLOR["starforce"],
        "item": "앱솔랩스 케이프",
        "tail": "",
        "image": PICTURE,
    }
    return EnhanceStar(**given | kwargs)


def test_enhance_color_is_only_on_the_first_line(monkeypatch):
    drawn = texts(monkeypatch)
    image = opened(render_enhance(_enhanced()))
    assert image.size == (1560, 472)
    assert [(text, y, color) for text, _, y, _, color in drawn] == [
        ("★ 22성 성공!", 52, COLOR["starforce"]),
        ("민지", 88, NAME),
        ("앱솔랩스 케이프", 136, TEXT),
        ("단풍이", 166, MUTED),
    ]
    assert painted(image, ACCENT) is None


@pytest.mark.parametrize("name", ["단풍이", "🔥🔥", "단풍이 🔥"])
def test_enhance_writes_the_same_name_once_and_moves_to_the_middle(monkeypatch, name):
    drawn = texts(monkeypatch)
    render_enhance(_enhanced(name=name))
    assert [(text, y) for text, _, y, *_ in drawn] == [
        ("★ 22성 성공!", 66),
        ("단풍이", 102),
        ("앱솔랩스 케이프", 150),
    ]


def test_enhance_cuts_the_item_but_keeps_which_potential(monkeypatch):
    drawn = texts(monkeypatch)
    tail = "\u00a0·\u00a0에디셔널"
    render_enhance(_enhanced(name=_LONG, item="긴 이름 " * 20, tail=tail, image=None))
    _, name, item, _ = (text for text, *_ in drawn)
    assert name.endswith("…") and item.endswith("…" + tail)


def test_enhance_badge_adds_a_row_at_the_bottom():
    marked = opened(render_enhance(_enhanced(), badge="챌린저스"))
    assert marked.height / 2 == 236 + BADGE_ROW
