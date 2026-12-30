"""메이플 업적 소식 카드 (#310) — 적는 글, 순서 칸, 나란히 선 친구들, 한 번 움직이고 멈추기, 긴 이름과 그림 없음."""

from __future__ import annotations

import io
import time

import pytest
from PIL import Image, ImageSequence

from maple_mate.bot.achievement_card import (
    Winner,
    render_achievement,
    render_achievement_day,
    render_achievement_together,
)
from maple_mate.bot.canvas import (
    ACCENT,
    MUTED,
    NAME,
    PANEL,
    SIZE_BODY,
    SIZE_MOMENT,
    SIZE_NAME,
    SIZE_SMALL,
    SIZE_TITLE,
    SIZE_VALUE,
    TEXT,
    TILE,
    WIDTH,
    Canvas,
)
from maple_mate.bot.tokens import COLOR
from maple_mate.news.game_achievements import ACHIEVEMENTS

from .card_helpers import PICTURE, opened, painted, text_boxes, texts

SEREN = ("하드 세렌", "1인 격파", "대적자! 대적자! 대적자!")
_LONG = "W" * 32


def _winner(**kwargs) -> Winner:
    given = {"name": "서준", "character": "핑크빈", "image": PICTURE, "jump": PICTURE}
    return Winner(**given | kwargs)


def _all(winner: Winner | None = None, **kwargs) -> dict[str, bytes]:
    winner, kwargs = winner or _winner(), {"motion": True} | kwargs
    feats = [("하드 스우 1인 격파", "어케했스우?")]
    return {
        "혼자": render_achievement(winner, *SEREN, place="가장 먼저", **kwargs),
        "칸 없음": render_achievement(winner, *SEREN, **kwargs),
        "두 명": render_achievement_together([winner] * 2, *SEREN, **kwargs),
        "세 명": render_achievement_together([winner] * 3, *SEREN, **kwargs),
        "일일": render_achievement_day(winner, feats, **kwargs),
    }


def test_what_is_written(monkeypatch):
    """캐릭터 이름은 없다. 그 캐릭터가 이뤘다고 읽힌다."""
    drawn = texts(monkeypatch)
    render_achievement(_winner(), *SEREN, place="가장 먼저", motion=False)
    assert [(text, size, color) for text, _, _, size, color in drawn] == [
        ("서준", SIZE_NAME, NAME),
        ("하드 세렌", SIZE_MOMENT, NAME),
        ("1인 격파!", SIZE_VALUE, ACCENT),
        ("업적 ", SIZE_BODY, MUTED),
        ("‘대적자! 대적자! 대적자!’", SIZE_BODY, TEXT),
        ("업적 소식을 켠 친구 중", SIZE_SMALL, MUTED),
        ("가장 먼저", SIZE_TITLE, NAME),
    ]


def test_without_a_place_the_words_come_down(monkeypatch):
    drawn = texts(monkeypatch)
    box = (300, 222, 506, 292)
    with_place, without = list(_all(motion=False).values())[:2]
    assert painted(opened(with_place), TILE, box, near=2) is not None
    assert painted(opened(without), TILE, box, near=2) is None
    names = [y for text, _, y, *_ in drawn if text == "하드 세렌"]
    assert names[1] - names[0] == 36


def test_friends_stand_side_by_side(monkeypatch):
    drawn = texts(monkeypatch)
    friends = [_winner(name=name) for name in ("서준", "지우", "하늘")]
    data = render_achievement_together(friends, *SEREN, motion=False)
    assert opened(data).size == (1560, 772)
    said = [text for text, *_ in drawn]
    assert said[:2] == ["하드 세렌", "1인 격파!"] and said[-3:] == [
        "서준",
        "지우",
        "하늘",
    ]


def _widest(field: str):
    """이 칸의 글이 목록에서 가장 넓은 업적."""
    c = Canvas(1, 1)
    return max(ACHIEVEMENTS, key=lambda i: c.width(getattr(i, field), SIZE_BODY, True))


@pytest.mark.parametrize("field", ["what", "how", "name", "feat"])
def test_every_listed_achievement_fits_uncut(monkeypatch, field):
    """목록의 말은 혼자든 함께든, 챌린저스 표시가 있어도 잘리지 않고 카드 안에 든다. 가장 넓은 것으로 본다."""
    item = _widest(field)
    boxes = text_boxes(monkeypatch)
    badge = {"badge": "챌린저스", "motion": False}
    said, blank = (item.what, item.how, item.name), _winner(image=None, jump=None)
    render_achievement(blank, *said, **badge)
    render_achievement_together([blank] * 2, *said, **badge)
    render_achievement_day(blank, [(item.feat, item.name)], **badge)
    written = [text for text, *_ in boxes]
    assert written.count(item.what) == written.count(f"{item.how}!") == 2
    assert item.feat in written and written.count(f"‘{item.name}’") == 3
    assert all(box[2] <= width - 48 for _, box, (width, _) in boxes)


@pytest.mark.parametrize("kind", _all(motion=False))
def test_moves_once_and_stops(kind):
    data = _all()[kind]
    picture = Image.open(io.BytesIO(data))
    frames = [f.convert("RGB") for f in ImageSequence.Iterator(picture)]
    times = [f.info["duration"] for f in ImageSequence.Iterator(picture)]
    assert picture.format == "GIF" and b"NETSCAPE" not in data
    assert 500 <= sum(times[:-1]) <= 1100 and times[-1] > 600_000
    assert len(data) <= 1_000_000 and len(frames) <= 13
    # 멈춘 자리는 움직이지 않는 그림과 같다
    still = opened(_all(motion=False)[kind])
    assert frames[-1].tobytes() == frames[0].tobytes() and still.size == frames[0].size


def test_friends_jump_one_after_another():
    """왼쪽부터 한 명씩 뛴다. 이름은 움직이지 않는다."""
    picture = Image.open(io.BytesIO(_all()["세 명"]))
    frames = [f.convert("RGB") for f in ImageSequence.Iterator(picture)]
    turns = []
    for frame in frames[1:]:
        moved = [
            frame.crop(box).tobytes() != frames[0].crop(box).tobytes()
            for box in (
                (60, 220, 540, 640),
                (540, 220, 1020, 640),
                (1020, 220, 1500, 640),
            )
        ]
        turns.append(moved.index(True) if any(moved) else None)
        names = (0, 660, 1560, 772)
        assert frame.crop(names).tobytes() == frames[0].crop(names).tobytes()
        assert sum(moved) <= 1
    assert [t for t in turns if t is not None] == [0, 0, 0, 1, 1, 1, 2, 2, 2]


def test_one_missing_picture_only_stops_that_friend():
    winners = [_winner(image=None, jump=None), _winner()]
    data = render_achievement_together(winners, *SEREN, motion=True)
    assert data.startswith(b"GIF")
    silhouette = painted(opened(data), COLOR["silhouette"], (120, 100, 340, 320))
    assert silhouette is not None


def test_no_picture_is_a_still_silhouette():
    for missing in ({"image": None, "jump": None}, {"image": b"x", "jump": b"x"}):
        for data in _all(_winner(**missing)).values():
            assert data.startswith(b"\x89PNG") and len(data) <= 300_000
            assert painted(opened(data), COLOR["silhouette"])


@pytest.mark.parametrize("name", ["🔥🔥", ""])
def test_a_name_that_cannot_be_drawn_is_the_character(monkeypatch, name):
    drawn = texts(monkeypatch)
    _all(_winner(name=name), motion=False)
    assert [text for text, *_ in drawn].count("핑크빈") == 8


@pytest.mark.parametrize("badge", [None, "챌린저스"])
def test_long_names_stay_in_their_place(monkeypatch, badge):
    drawn = texts(monkeypatch)
    _all(_winner(name=_LONG, character=_LONG), badge=badge, motion=False)
    c = Canvas(1, 1)
    pill = WIDTH - 24 - c.pill_width("챌린저스", SIZE_BODY)
    names = [row for row in drawn if row[0].startswith("WWW")]
    assert len(names) == 8 and all(text.endswith("…") for text, *_ in names)
    for text, x, _, size, _ in names:
        width = c.width(text, size, True)
        assert x != 300 or x + width <= (pill if badge else WIDTH - 24)
        assert x == 300 or width <= 300


def test_a_day_of_many(monkeypatch):
    """두 건까지 게임 안의 이름을 적고, 세 건이면 뺀다."""
    drawn = texts(monkeypatch)
    feats = [("Lv.288", ""), ("하드 스우 1인 격파", "어케했스우?")]
    render_achievement_day(_winner(), feats, motion=False)
    said = [text for text, *_ in drawn]
    assert said == ["서준", "Lv.288", "하드 스우 1인 격파", "업적 ", "‘어케했스우?’"]
    colors = {text: color for text, *_, color in drawn}
    assert colors["Lv.288"] == ACCENT and colors["하드 스우 1인 격파"] == NAME
    drawn.clear()
    render_achievement_day(_winner(), [*feats, feats[1]], rest="외 2건", motion=False)
    assert [text for text, *_ in drawn][-1] == "외 2건"
    assert not any("어케" in text for text, *_ in drawn)


def test_drawing_is_fast():
    began = time.perf_counter()
    _all()
    assert time.perf_counter() - began < 5  # 다섯 장. 예산은 한 장에 1초다


def test_the_background_is_the_panel():
    for data in _all(motion=False).values():
        assert painted(opened(data), PANEL, (0, 0, 20, 20), near=2) is not None
