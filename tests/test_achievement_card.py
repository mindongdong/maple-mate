"""메이플 업적 소식 카드 (#310) — 적는 글, 순서 칸, 나란히 선 친구들, 한 번 움직이고 멈추기, 긴 이름과 그림 없음."""

from __future__ import annotations

import time

import pytest

from maple_mate.bot.achievement_card import (
    Ahead,
    Goal,
    Winner,
    render_achievement,
    render_achievement_day,
    render_achievement_together,
    render_aims,
)
from maple_mate.bot.canvas import ACCENT, GOLD, NAME, PAD, SIZE_BODY, WIDTH, Canvas
from maple_mate.news.game_achievements import ACHIEVEMENTS

from .card_helpers import (
    PICTURE,
    bodies,
    colors,
    frames,
    opened,
    text_boxes,
    texts,
    tinted,
)

_PLACE = "이 서버에서 첫 번째"
SEREN = ("하드 세렌", "1인 격파", "대적자! 대적자! 대적자!")
_LONG = "W" * 32


def _winner(**kwargs) -> Winner:
    given = {"name": "서준", "character": "핑크빈", "image": PICTURE, "jump": PICTURE}
    return Winner(**given | kwargs)


def _all(winner: Winner | None = None, **kwargs) -> dict[str, bytes]:
    winner, kwargs = winner or _winner(), {"motion": True} | kwargs
    feats = [("하드 스우 1인 격파", "어케했스우?")]
    return {
        "혼자": render_achievement(winner, *SEREN, place=_PLACE, **kwargs),
        "칸 없음": render_achievement(winner, *SEREN, **kwargs),
        "두 명": render_achievement_together([winner] * 2, *SEREN, **kwargs),
        "세 명": render_achievement_together([winner] * 3, *SEREN, **kwargs),
        "일일": render_achievement_day(winner, feats, **kwargs),
    }


def test_what_is_written(monkeypatch):
    """캐릭터 이름은 없다. 그 캐릭터가 이뤘다고 읽힌다."""
    drawn = texts(monkeypatch)
    render_achievement(_winner(), *SEREN, place=_PLACE, motion=False)
    assert [text for text, *_ in drawn] == [
        "서준",
        "하드 세렌",
        "1인 격파",
        "업적 ‘대적자! 대적자! 대적자!’",
        _PLACE,
    ]
    fill = {text: fill for text, *_, fill in drawn}
    assert fill["하드 세렌"] == NAME and tinted(fill["1인 격파"], GOLD)
    assert not any(colors(one) & set(ACCENT) for one in fill.values())


def test_without_a_place_the_words_come_down(monkeypatch):
    drawn = texts(monkeypatch)
    _all(motion=False)
    first, second = [y for text, _, y, *_ in drawn if text == "하드 세렌"][:2]
    assert first < second


def test_friends_stand_side_by_side(monkeypatch):
    drawn = texts(monkeypatch)
    friends = [_winner(name=name) for name in ("서준", "지우", "하늘")]
    data = render_achievement_together(friends, *SEREN, motion=False)
    assert opened(data).width == 1560
    said = [text for text, *_ in drawn]
    assert said[:2] == ["하드 세렌", "1인 격파"]
    assert said[-3:] == ["서준", "지우", "하늘"]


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
    assert written.count(item.what) == written.count(item.how) == 2
    assert item.feat in written and written.count(f"업적 ‘{item.name}’") == 3
    assert all(box[2] <= width - PAD * 2 for _, box, (width, _) in boxes)


@pytest.mark.parametrize("kind", _all(motion=False))
def test_moves_once_and_stops(kind):
    data = _all()[kind]
    shown = frames(data)
    assert 500 <= sum(ms for _, ms in shown[:-1]) <= 1300 and 1 < len(shown) <= 13
    assert len(data) <= 1_000_000
    assert shown[0][0].size == opened(_all(motion=False)[kind]).size


def test_friends_jump_one_after_another(monkeypatch):
    """왼쪽부터 한 명씩 뛴다."""
    drawn = bodies(monkeypatch)
    render_achievement_together([_winner()] * 3, *SEREN, motion=True)
    turns = []
    for i in range(0, len(drawn), 3):
        up = [up > 0 for *_, up in drawn[i : i + 3]]
        assert sum(up) <= 1
        turns += [up.index(True)] if any(up) else []
    assert turns == [0, 0, 0, 1, 1, 1, 2, 2, 2]


def test_one_missing_picture_only_stops_that_friend(monkeypatch):
    drawn = bodies(monkeypatch)
    winners = [_winner(image=None, jump=None), _winner()]
    data = render_achievement_together(winners, *SEREN, motion=True)
    assert len(frames(data)) > 1
    assert {up for image, _, up in drawn if image is None} == {0}
    assert max(up for image, _, up in drawn if image is not None) > 0


def test_no_picture_is_a_still_silhouette():
    for missing in ({"image": None, "jump": None}, {"image": b"x", "jump": b"x"}):
        for data in _all(_winner(**missing)).values():
            assert len(frames(data)) == 1 and len(data) <= 300_000


@pytest.mark.parametrize("name", ["🔥🔥", ""])
def test_a_name_that_cannot_be_drawn_is_the_character(monkeypatch, name):
    drawn = texts(monkeypatch)
    _all(_winner(name=name), motion=False)
    assert [text for text, *_ in drawn].count("핑크빈") == 8


@pytest.mark.parametrize("badge", [None, "챌린저스"])
def test_long_names_stay_in_their_place(monkeypatch, badge):
    boxes, drawn = text_boxes(monkeypatch), texts(monkeypatch)
    _all(_winner(name=_LONG, character=_LONG), badge=badge, motion=False)
    names = [box for text, box, _ in boxes if text.startswith("WWW")]
    assert len(names) == 8
    assert all(text.endswith("…") for text, *_ in drawn if text.startswith("WWW"))
    assert all(box[2] <= (WIDTH - PAD) * 2 for box in names)
    for one, other in zip(names[2:4], names[3:5], strict=True):
        assert one[2] < other[0] or one[0] > other[0]


def test_a_day_of_many(monkeypatch):
    """두 건까지 게임 안의 이름을 적고, 세 건이면 뺀다."""
    drawn = texts(monkeypatch)
    feats = [("Lv.288", ""), ("하드 스우 1인 격파", "어케했스우?")]
    render_achievement_day(_winner(), feats, motion=False)
    said = [text for text, *_ in drawn]
    assert said == [
        "서준",
        "Lv.288",
        "하드 스우 1인 격파",
        "업적 ‘어케했스우?’",
        "",
    ]
    fill = {text: fill for text, *_, fill in drawn}
    assert tinted(fill["Lv.288"], ACCENT) and fill["하드 스우 1인 격파"] == NAME
    drawn.clear()
    render_achievement_day(_winner(), [*feats, feats[1]], rest="외 2건", motion=False)
    assert [text for text, *_ in drawn][-1] == "외 2건"
    assert not any("어케" in text for text, *_ in drawn)


def test_drawing_is_fast():
    began = time.perf_counter()
    _all()
    assert time.perf_counter() - began < 5  # 다섯 장. 예산은 한 장에 1초다


# ── 같이 노릴 업적 (#312) ───────────────────────────────────────────────────

_NOBODY = ["아직 아무도 안 가 봤어요", "같이 가 볼까요?"]


def _goal(*names: str, count: int | None = None, image=PICTURE) -> Goal:
    people = [Ahead(name, "핑크빈", image) for name in names]
    return Goal("노멀 세렌", "첫 격파", people, len(people) if count is None else count)


@pytest.mark.parametrize(
    ("goal", "said"),
    [
        (_goal("서준"), ["먼저 가 본 친구", "서준"]),
        (_goal("서준", "지우"), ["먼저 가 본 친구", "서준 · 지우"]),
        (_goal("서준", "지우", count=9), ["먼저 가 본 친구", "서준 · 지우 외 7명"]),
        (_goal(), _NOBODY),
    ],
    ids=["2명", "3명", "10명", "아무도"],
)
def test_who_went_first(monkeypatch, goal, said):
    drawn = texts(monkeypatch)
    data = render_aims([goal], alone=False)
    assert len(frames(data)) == 1 and opened(data).width == 1560
    found = [text for text, *_ in drawn if text]
    assert found == ["같이 노릴 업적", "노멀 세렌", "첫 격파", *said]


def test_alone_there_is_no_word_about_friends(monkeypatch):
    drawn = texts(monkeypatch)
    render_aims([_goal()] * 3, alone=True)
    found = [text for text, *_ in drawn if text]
    assert found == ["같이 노릴 업적", *["노멀 세렌", "첫 격파"] * 3]


def test_the_card_grows_with_the_goals():
    tall = [opened(render_aims([_goal()] * n, alone=False)).height for n in (1, 2, 3)]
    assert tall[2] - tall[1] == tall[1] - tall[0] > 0


@pytest.mark.parametrize("image", [PICTURE, None, b"x"])
def test_long_names_of_friends_keep_the_count(monkeypatch, image):
    """별명이 길어도 `외 N명` 과 둘째 친구가 남고 보스 이름과 겹치지 않는다."""
    drawn, boxes = texts(monkeypatch), text_boxes(monkeypatch)
    goal = _goal(_LONG, _LONG, count=19, image=image)
    goals = [Goal("카오스 가디언 엔젤 슬라임", "첫 격파", goal.ahead, 19), goal]
    render_aims(goals, alone=False)
    [line, _] = [text for text, *_ in drawn if "외" in text]
    one, other = line.removesuffix(" 외 17명").split(" · ")
    assert one.endswith("…") and other.endswith("…") and len(one) > 2
    boss = next(box for text, box, _ in boxes if text.startswith("카오스"))
    for text, box, _ in boxes:
        if text == line or text == "먼저 가 본 친구":
            assert boss[2] < box[0] and box[2] <= (WIDTH - PAD) * 2


def test_a_friend_whose_nickname_cannot_be_drawn_is_the_character(monkeypatch):
    drawn = texts(monkeypatch)
    render_aims([_goal("🔥🔥", "지우")], alone=False)
    assert "핑크빈 · 지우" in [text for text, *_ in drawn]
