"""카드에 설 사람과 순위 (#112, `PRODUCT.md` 의 '`/비교`의 버튼'과 표시 규칙)."""

from __future__ import annotations

import pytest

from maple_mate.compare import cast
from maple_mate.compare.context import Player


def _player(uid: int, name: str | None = None) -> Player:
    return Player(1, uid, name or f"캐릭{uid}", f"o{uid}")


def _places(*values: float, names: dict[int, str] | None = None) -> list[cast.Place]:
    """1번부터 차례로 values 를 가진 사람들의 순위."""
    names = names or {}
    return cast.rank({_player(i, names.get(i)): v for i, v in enumerate(values, 1)})


def _ids(places) -> list[int]:
    return [p.player.discord_user_id for p in places]


def _ranks(places) -> list[tuple[int, bool]]:
    return [(p.rank, p.tied) for p in places]


@pytest.mark.parametrize("count", range(3, 10))
def test_podium_is_second_first_third_for_anyone(count):
    places = _places(*range(count, 0, -1))
    assert _ids(cast.podium(places)) == [2, 1, 3]


def test_podium_of_two_puts_the_leader_on_the_right():
    assert _ids(cast.podium(_places(1, 2))) == [1, 2]
    assert _ids(cast.podium(_places(5))) == [1]


@pytest.mark.parametrize(
    ("me", "below"),
    [
        (1, []),
        (3, []),
        (4, [4, 5]),  # 바로 위 친구(3위)는 이미 시상대에 있다
        (5, [4, 5, 6]),
        (6, [5, 6, 7]),
        (7, [6, 7]),  # 꼴찌
        (99, []),  # 내 캐릭터가 없는 쪽
    ],
)
def test_row_below_the_podium_with_a_ranking_button(me, below):
    assert _ids(cast.below(_places(*range(7, 0, -1)), me, 10)) == below


@pytest.mark.parametrize("me", [1, 4, 9, 99])
@pytest.mark.parametrize("count", range(1, 10))
def test_everyone_is_below_without_the_button(count, me):
    """9명까지는 누가 불러도 4위부터 모두가 같은 순서로 나온다(#277)."""
    places = _places(*range(count, 0, -1))
    assert _ids(cast.below(places, me, count)) == [*range(4, count + 1)]


def test_people_without_a_value_still_count():
    """참여자는 열 명인데 값이 있는 사람이 다섯이다. `전체 순위` 버튼이 있어 한 줄만 나온다."""
    places = _places(*range(5, 0, -1))
    assert _ids(cast.below(places, 1, 10)) == []
    assert _ids(cast.below(places, 1, 9)) == [4, 5]


def test_ties_share_a_rank_and_skip_the_next():
    assert _ranks(_places(9, 8, 8, 7)) == [
        (1, False),
        (2, True),
        (2, True),
        (4, False),
    ]


def test_shared_third_stands_the_same_person_whoever_asks():
    places = _places(9, 8, 5, 5, 5, names={3: "하늘", 4: "가람", 5: "나무"})
    assert _ids(cast.podium(places)) == [2, 1, 4]  # 캐릭터 이름 가나다순
    assert _ids(cast.below(places, 4, 10)) == []
    assert _ids(cast.below(places, 5, 10)) == [5, 3]
    assert _ids(cast.below(places, 3, 10)) == [5, 3]
    for me in (1, 3, 4):  # 못 선 사람은 `공동 3위` 칸으로 맨 앞에 나온다
        assert _ranks(cast.below(places, me, 5)) == [(3, True), (3, True)]
        assert _ids(cast.below(places, me, 5)) == [5, 3]


def test_shared_first_beyond_three_still_shows_me():
    places = _places(5, 5, 5, 5)
    assert _ranks(places) == [(1, True)] * 4
    assert _ids(cast.below(places, 4, 10)) == [4]


def test_same_name_and_value_falls_back_to_the_character():
    places = _places(5, 5, names={1: "같은이름", 2: "같은이름"})
    assert _ids(places) == [1, 2]


@pytest.mark.parametrize(
    ("me", "line"),
    [
        (4, [5, 4, 3]),  # 뒤 → 앞, 오른쪽이 앞선 사람
        (1, [3, 2, 1]),  # 1위면 나와 아래 둘
        (2, [3, 2, 1]),
        (6, [7, 6, 5]),
        (7, [7, 6, 5]),  # 꼴찌면 나와 위 둘
        (99, [3, 2, 1]),  # 내 캐릭터가 없으면 상위 세 명, 1위가 오른쪽 끝
    ],
)
def test_level_line(me, line):
    assert _ids(cast.neighbors(_places(*range(7, 0, -1)), me)) == line


def test_level_line_of_two():
    places = _places(1, 2)
    assert _ids(cast.neighbors(places, 1)) == [1, 2]
    assert _ids(cast.neighbors(places, 2)) == [1, 2]
    assert _ids(cast.neighbors(places, 99)) == [1, 2]


@pytest.mark.parametrize("me", [1, 2, 3, 99])
def test_level_line_of_three_is_everyone(me):
    assert _ids(cast.neighbors(_places(3, 2, 1), me)) == [3, 2, 1]


@pytest.mark.parametrize("values", [(5, 5, 5, 5), (9, 9, 5, 5), (9, 5, 5, 1)])
def test_level_line_has_three_when_ranks_are_shared(values):
    for me in (1, 2, 3, 4):
        line = _ids(cast.neighbors(_places(*values), me))
        assert len(line) == 3 and me in line
