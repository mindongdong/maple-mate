"""일일 소식 판정 (#126) — 언제 돌고, 무엇이 새 기록이고, 어떤 순서로 싣는지."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from maple_mate.news import daily
from maple_mate.news.broadcast import LEVEL_FROM
from maple_mate.news.daily import Feat
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

_EOK = 100_000_000
_MAIN = LEVEL_FROM[Realm.MAIN]
_CHALLENGERS = LEVEL_FROM[Realm.CHALLENGERS]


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
    ("best", "now", "level_from", "expected"),
    [
        pytest.param(
            {},
            {"level": 288, "union": 9500, "power": 5 * _EOK},
            _MAIN,
            {},
            id="첫 확인",
        ),
        pytest.param(
            {"level": 286}, {"level": 287}, _MAIN, {"level": 287}, id="레벨업"
        ),
        pytest.param(
            {"level": 259}, {"level": 260}, _MAIN, {"level": 260}, id="레벨 업적"
        ),
        pytest.param({"level": 260}, {"level": 261}, _MAIN, {}, id="사이의 레벨"),
        pytest.param(
            {"level": 279}, {"level": 286}, _MAIN, {"level": 286}, id="한 줄만"
        ),
        pytest.param(
            {"level": 279}, {"level": 280}, _CHALLENGERS, {"level": 280}, id="챌린저스"
        ),
        pytest.param({"level": 287}, {"level": 286}, _MAIN, {}, id="옛 레벨"),
        pytest.param(
            {"union": 7900}, {"union": 10200}, _MAIN, {"union": 10000}, id="유니온"
        ),
        pytest.param(
            {"power": 290_000_000},
            {"power": 520_000_000},
            _MAIN,
            {"power": 5 * _EOK},
            id="전투력",
        ),
        pytest.param(
            {"power": 520_000_000},
            {"power": 510_000_000},
            _MAIN,
            {},
            id="내려갔다 다시 오름",
        ),
        pytest.param(
            {"level": 286, "union": 7900},
            {"level": 287},
            _MAIN,
            {"level": 287},
            id="값이 없는 종류는 건너뜀",
        ),
        pytest.param(
            {"level": 286},
            {"level": 286, "union": 9000},
            _MAIN,
            {},
            id="그 종류만 첫 확인",
        ),
    ],
)
def test_judge(best, now, level_from, expected):
    assert daily.judge(best, now, level_from) == expected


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
