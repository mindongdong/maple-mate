"""강화 소식 판정 (#125) — 무엇이 소식이고, 어디까지 봤는지."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from maple_mate.history.potential_service import parse_cube_records, parse_reset_records
from maple_mate.history.service import parse_attempts
from maple_mate.news.enhance import Feat, FeatKind, Records, dates, order, pick
from maple_mate.nexon.client import KST

NOW = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
CAPE, WAND = "앱솔랩스 케이프", "아케인셰이드 완드"
STAR, LEGEND, DESTROY = FeatKind.STAR, FeatKind.LEGEND, FeatKind.DESTROY


def _at(minute: int) -> str:
    """20시 minute 분."""
    return NOW.replace(hour=20, minute=minute).isoformat()


def _star(before, after, result="성공", *, minute=50, item=CAPE, who="단풍이", **extra):
    return {
        "before_starforce_count": before,
        "after_starforce_count": after,
        "item_upgrade_result": result,
        "target_item": item,
        "character_name": who,
        "date_create": _at(minute),
    } | extra


def _potential(before, after, *, additional=False, minute=50, item=WAND, **extra):
    """굴린 쪽의 등급이 before → after. 다른 쪽은 그대로 레전드리다."""
    rolled, other = "potential_option", "additional_potential_option"
    if additional:
        rolled, other = other, rolled
    return {
        "cube_type": "에디셔널 큐브" if additional else "블랙 큐브",
        "potential_type": "에디셔널 잠재능력" if additional else "잠재능력",
        "item_upgrade_result": "성공",
        "target_item": item,
        "character_name": "단풍이",
        f"before_{rolled}": [{"grade": before}, {"grade": "에픽"}],
        f"after_{rolled}": [{"grade": after}, {"grade": "에픽"}],
        f"before_{other}": [{"grade": "레전드리"}],
        f"after_{other}": [{"grade": "레전드리"}],
        "date_create": _at(minute),
    } | extra


def _records(stars=(), cubes=(), resets=()) -> Records:
    return {
        "starforce": parse_attempts(stars),
        "cube": parse_cube_records(cubes),
        "potential_reset": parse_reset_records(resets),
    }


SEEN = dict.fromkeys(_records(), NOW - timedelta(hours=1))  # 20:00 까지 봤다


def _found(stars=(), cubes=(), resets=(), *, seen=SEEN) -> list[Feat]:
    return pick(_records(stars, cubes, resets), seen, NOW)[0]


def _short(feats) -> list[tuple]:
    return [(feat.kind, feat.star or feat.additional) for feat in feats]


# ── 기준 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("record", "expected"),
    [
        (_star(19, 20), [(STAR, 20)]),
        (_star(21, 22), [(STAR, 22)]),
        (_star(18, 19), []),
        (_star(20, 12, "파괴"), [(DESTROY, 20)]),
        (_star(19, 12, "파괴"), []),
        (_star(22, 22, "실패(유지)"), []),
        (_star(22, 21, "실패(하락)"), []),
        (_star(0, 22, upgrade_item="스타포스 22성 강화권"), []),
        (_star(21, 22, item=""), []),
    ],
)
def test_stars_from_twenty(record, expected):
    assert _short(_found([record])) == expected


@pytest.mark.parametrize("source", ["cubes", "resets"])
@pytest.mark.parametrize("additional", [False, True])
@pytest.mark.parametrize(
    ("before", "after", "news"),
    [
        ("유니크", "레전드리", True),
        ("에픽", "유니크", False),
        ("레전드리", "레전드리", False),
        ("유니크", "유니크", False),  # 다른 쪽 잠재가 레전드리인 아이템
        ("", "레전드리", False),
    ],
)
def test_legendary_only_from_unique(source, additional, before, after, news):
    record = _potential(before, after, additional=additional)
    expected = [Feat(LEGEND, "단풍이", WAND, NOW, additional=additional)]
    found = _found(**{source: [record]})
    assert [f.additional for f in found] == [f.additional for f in expected] * news
    assert all((f.kind, f.item, f.character) == (LEGEND, WAND, "단풍이") for f in found)


# ── 같은 아이템 ─────────────────────────────────────────────────────────────


def test_only_the_last_thing_that_happened_to_an_item():
    """지금 없는 성공을 축하하지 않는다. 받은 순서가 아니라 시각으로 본다."""
    records = [
        _star(22, 12, "파괴", minute=52),
        _star(21, 22, minute=51),
        _star(20, 21, minute=50),
        _star(21, 22, minute=50, item=WAND),
        _star(21, 22, minute=50, who="핑크빈"),
    ]
    found = {(f.character, f.item): (f.kind, f.star) for f in _found(records)}
    assert found == {
        ("단풍이", CAPE): (DESTROY, 22),
        ("단풍이", WAND): (STAR, 22),
        ("핑크빈", CAPE): (STAR, 22),
    }


def test_the_same_minute_goes_by_the_stars():
    records = [_star(22, 12, "파괴"), _star(21, 22)]
    assert _short(_found(records)) == _short(_found(records[::-1])) == [(DESTROY, 22)]


def test_both_potentials_of_an_item_are_news():
    up = [_potential("유니크", "레전드리", additional=a) for a in (False, True)]
    assert {f.additional for f in _found(cubes=up)} == {False, True}
    assert len(_found([_star(21, 22, item=WAND)], up)) == 3


# ── 어디까지 봤는지 ─────────────────────────────────────────────────────────


def test_the_first_look_is_silent_and_starts_now():
    records = _records([_star(21, 22)], [_potential("유니크", "레전드리")])
    assert pick(records, {}, NOW) == ([], dict.fromkeys(records, NOW))


def test_each_kind_has_its_own_mark():
    """큐브는 스타포스보다 늦게 들어온다. 하나로 세면 늦게 온 것을 놓친다."""
    late = _potential("유니크", "레전드리", minute=40)
    found, seen = pick(_records([_star(21, 22, minute=50)]), SEEN, NOW)
    assert _short(found) == [(STAR, 22)]
    assert seen == SEEN | {"starforce": datetime.fromisoformat(_at(50))}
    both = _records([_star(21, 22, minute=50)], [late])
    found, seen = pick(both, seen, NOW)
    assert _short(found) == [(LEGEND, False)]
    assert pick(both, seen, NOW) == ([], seen)  # 같은 강화를 두 번 올리지 않는다


def test_a_plain_attempt_moves_the_mark_too():
    _, seen = pick(_records([_star(5, 6, minute=58)]), SEEN, NOW)
    assert seen["starforce"] == datetime.fromisoformat(_at(58))


def test_a_kind_that_was_not_fetched_is_left_alone():
    assert pick({"starforce": []}, SEEN, NOW) == ([], {"starforce": SEEN["starforce"]})


@pytest.mark.parametrize("when", ["", None, "어제", 5])
def test_unreadable_times_are_skipped(when):
    record = _star(21, 22, date_create=when)
    assert pick(_records([record]), SEEN, NOW) == ([], SEEN)


def test_a_time_without_a_zone_is_korean():
    naive = NOW.replace(hour=20, minute=30, tzinfo=None).isoformat()
    assert _short(_found([_star(21, 22, date_create=naive)])) == [(STAR, 22)]


def test_only_yesterday_and_today():
    assert dates(NOW) == [date(2027, 1, 7), date(2027, 1, 8)]


# ── 순서 ────────────────────────────────────────────────────────────────────


def test_higher_stars_first_and_destroy_last():
    def feat(kind, star=0, minute=0):
        return Feat(kind, "단풍이", CAPE, NOW + timedelta(minutes=minute), star)

    feats = [
        feat(DESTROY, 22),
        feat(LEGEND, minute=2),
        feat(STAR, 20),
        feat(LEGEND, minute=1),
        feat(STAR, 22),
        feat(DESTROY, 25),
    ]
    assert [feats.index(f) for f in sorted(feats, key=order)] == [4, 2, 3, 1, 5, 0]
