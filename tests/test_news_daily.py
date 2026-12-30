"""일일 소식 판정 (#126) — 언제 돌고, 무엇이 새 기록이고, 어떤 순서로 싣는지."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from maple_mate.news import daily
from maple_mate.news.daily import Feat
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

_EOK = 100_000_000


# ── 언제 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("hour", "minute", "last", "expected"),
    [
        pytest.param(9, 59, date(2027, 1, 7), False, id="10시 전"),
        pytest.param(10, 0, date(2027, 1, 7), True, id="10시"),
        pytest.param(10, 15, date(2027, 1, 8), False, id="오늘 이미 판정"),
        pytest.param(13, 30, date(2027, 1, 7), True, id="10시에 꺼져 있었음"),
        pytest.param(23, 45, None, True, id="처음"),
        pytest.param(0, 15, date(2027, 1, 6), False, id="자정을 넘김"),
    ],
)
def test_due(hour, minute, last, expected):
    now = datetime(2027, 1, 8, hour, minute, tzinfo=KST)
    assert daily.due(now, last) is expected


# ── 무엇이 ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("best", "now", "expected"),
    [
        pytest.param(
            {},
            {"level": 288, "union": 9500, "power": 5 * _EOK},
            {},
            id="첫 확인",
        ),
        pytest.param({"level": 261}, {"level": 262}, {"level": 262}, id="레벨업"),
        pytest.param({"level": 259}, {"level": 260}, {"level": 260}, id="260 부터"),
        pytest.param({"level": 258}, {"level": 259}, {}, id="260 아래"),
        pytest.param({"level": 258}, {"level": 261}, {"level": 261}, id="한 줄만"),
        pytest.param({"level": 262}, {"level": 261}, {}, id="옛 레벨"),
        pytest.param({"level": 262}, {"level": 262}, {}, id="다시 262"),
        pytest.param({"union": 7900}, {"union": 10200}, {"union": 10000}, id="유니온"),
        pytest.param(
            {"power": 290_000_000},
            {"power": 520_000_000},
            {"power": 5 * _EOK},
            id="전투력",
        ),
        pytest.param(
            {"power": 520_000_000},
            {"power": 510_000_000},
            {},
            id="내려갔다 다시 오름",
        ),
        pytest.param(
            {"level": 286, "union": 7900},
            {"level": 287},
            {"level": 287},
            id="값이 없는 종류는 건너뜀",
        ),
        pytest.param(
            {"level": 286},
            {"level": 286, "union": 9000},
            {},
            id="그 종류만 첫 확인",
        ),
    ],
)
def test_judge(best, now, expected):
    assert daily.judge(best, now) == expected


def _overtakes(before, after):
    return daily.power_overtakes(before, before | after)


def test_power_overtake_is_passing_a_friends_best():
    assert _overtakes({"서준": 4, "지우": 5}, {"서준": 6}) == {"서준": ("지우",)}
    # 여럿을 넘으면 강한 상대부터 한 묶음
    three = {"서준": 4, "지우": 5, "하늘": 6, "민지": 9}
    assert _overtakes(three, {"서준": 7}) == {"서준": ("하늘", "지우")}
    # 지우도 올랐지만 서준이 더 올랐다
    assert _overtakes({"서준": 4, "지우": 5}, {"서준": 7, "지우": 6}) == {
        "서준": ("지우",)
    }


@pytest.mark.parametrize(
    ("before", "after"),
    [
        pytest.param({"서준": 4, "지우": 5}, {}, id="그대로"),
        pytest.param({"서준": 4, "지우": 5}, {"서준": 6, "지우": 7}, id="둘 다 오름"),
        pytest.param({"서준": 4, "지우": 5}, {"서준": 5}, id="따라잡기만"),
        pytest.param({"서준": 6, "지우": 5}, {"서준": 8}, id="원래 앞"),
        pytest.param({"서준": 4}, {"서준": 9}, id="혼자"),
        pytest.param({}, {}, id="아무도 없음"),
    ],
)
def test_no_power_overtake(before, after):
    assert _overtakes(before, after) == {}


def test_a_first_check_neither_passes_nor_is_passed():
    assert daily.power_overtakes({"서준": 4}, {"서준": 4, "새친구": 9}) == {}
    assert daily.power_overtakes({"서준": 4}, {"서준": 9, "새친구": 5}) == {}


def test_a_tie_is_broken_once():
    tied = {"서준": 5, "지우": 5}
    assert _overtakes(tied, {"서준": 6}) == {"서준": ("지우",)}
    assert _overtakes({"서준": 6, "지우": 5}, {"지우": 6}) == {}
    assert _overtakes({"서준": 6, "지우": 6}, {"지우": 7}) == {"지우": ("서준",)}


# ── 순서 ────────────────────────────────────────────────────────────────────


def test_one_place_per_person_in_the_order_of_their_first_feat():
    def feat(ocid, kind, value):
        return Feat(Realm.MAIN, ocid, kind, value)

    feats = [
        feat("a", "union", 8000),
        feat("b", "power", 3 * _EOK),
        feat("c", "union", 9000),
        feat("d", "level", 270),
        feat("c", "level", 286),
        feat("e", "power", 5 * _EOK),
        feat("c", "power", _EOK),
    ]
    assert [
        (ocid, [(f.kind, f.value) for f in own]) for ocid, own in daily.arrange(feats)
    ] == [
        ("c", [("level", 286), ("power", _EOK), ("union", 9000)]),
        ("d", [("level", 270)]),
        ("e", [("power", 5 * _EOK)]),
        ("b", [("power", 3 * _EOK)]),
        ("a", [("union", 8000)]),
    ]


def test_a_power_overtake_comes_first_and_joins_an_unsent_one():
    def feat(ocid, kind, value=0, *others):
        return Feat(Realm.MAIN, ocid, kind, value, others)

    feats = [
        feat("a", "level", 288),
        feat("b", "power", 5 * _EOK),
        feat("b", daily.POWER_OVERTAKE, 0, "c"),
        feat("b", "overtake", 0, "a"),
        feat("b", daily.POWER_OVERTAKE, 0, "d", "c"),
    ]
    assert daily.arrange(feats) == [
        ("b", [feat("b", daily.POWER_OVERTAKE, 0, "c", "d"), feats[1], feats[3]]),
        ("a", [feats[0]]),
    ]
    # `news_best` 에 저장하는 종류가 아니고, 저장하는 칸에 들어간다
    assert daily.POWER_OVERTAKE not in daily.KINDS and len(daily.POWER_OVERTAKE) <= 16


def test_place_counts_everyone_who_got_there():
    bests = {
        "a": {"level": 288},
        "b": {"level": 290},
        "c": {"level": 285},
        "d": {"union": 9000},
    }
    assert daily.place(bests, "abcd", Feat(Realm.MAIN, "a", "level", 288)) == 2
    assert daily.place(bests, "acd", Feat(Realm.MAIN, "a", "level", 288)) == 1


# ── 하루 상한을 넘친 소식 (#128) ────────────────────────────────────────────


def test_spilled_news_come_after_records_and_races_are_joined():
    def feat(ocid, kind, value=0, *others):
        return Feat(Realm.MAIN, ocid, kind, value, others)

    feats = [
        feat("a", "destroy", 21),
        feat("a", "overtake", 0, "b"),
        feat("a", "star", 22),
        feat("a", "union", 9000),
        feat("a", "overtake", 0, "c", "b"),
        feat("a", "star", 22),
        feat("b", "level", 270),
        feat("c", "widen", 0, "a"),
        feat("d", "reclaim", 0, "a"),
        feat("e", "legend"),
        feat("f", "approach", 0, "a"),
    ]
    assert daily.arrange(feats) == [
        ("b", [feat("b", "level", 270)]),
        (
            "a",
            [
                feat("a", "union", 9000),
                feat("a", "overtake", 0, "b", "c"),
                feat("a", "star", 22),
                feat("a", "star", 22),
                feat("a", "destroy", 21),
            ],
        ),
        *((o, [f]) for o, f in zip("defc", (feats[i] for i in (8, 9, 10, 7)))),
    ]
