"""넥슨 스케줄러에 남은 보스를 `무엇을 하나요` 메뉴의 위로 (#415)."""

from __future__ import annotations

from datetime import datetime

import pytest

from maple_mate.nexon.client import KST
from maple_mate.plan import builder
from maple_mate.plan.left import Left, bosses_left
from maple_mate.plan.rules import BOSSES
from maple_mate.scheduler.category_filter import BUCKET_BOSS
from maple_mate.scheduler.service import (
    CYCLE_DAILY,
    CYCLE_MONTHLY,
    CYCLE_WEEKLY,
    BossItem,
    Homework,
)

NOW = datetime(2027, 1, 2, 15, 40, tzinfo=KST)


def boss(name, level="hard", cycle=CYCLE_WEEKLY, *, done=False) -> BossItem:
    return BossItem(name, level, done, cycle)


def homework(name: str, *bosses: BossItem) -> Homework:
    return Homework(name, "스카니아", 285, [], [], list(bosses), 0, 12)


def _left(*homeworks) -> list[tuple]:
    found = bosses_left(homeworks, frozenset())
    return [(item.boss.key, item.level, item.names) for item in found]


def _options(left, **how) -> list[tuple[str, str, str | None]]:
    screen = builder.first([], NOW, left=left, **how)
    [menu] = [i for i in screen["view"].children if i.custom_id == builder.WHAT_ID]
    return [(o.label, o.value, o.description) for o in menu.options]


# ── 남은 보스 ───────────────────────────────────────────────────────────────


def test_only_weekly_and_monthly_bosses_that_are_left():
    mine = homework(
        "별사탕",
        boss("루시드"),
        boss("검은 마법사", "extreme", CYCLE_MONTHLY),
        boss("스우", done=True),
        boss("매그너스", "hard", CYCLE_DAILY),
        boss("시즌 보스 메이린"),  # 약속을 잡는 보스가 아니다
        boss("세렌", "story"),  # 모르는 난이도
    )
    who = ("별사탕",)
    assert _left(mine) == [  # 메뉴의 순서다
        ("black-mage", "extreme", who),
        ("lucid", "hard", who),
    ]


@pytest.mark.parametrize(
    ("name", "key"),
    [
        *(
            ("선택받은 세렌", "seren"),
            ("감시자 칼로스", "kalos"),
            ("진힐라", "verus-hilla"),
        ),
        *(("힐라", None), ("", None), ("세렌의 그림자", None)),
    ],
)
def test_the_scheduler_may_say_the_full_name(name, key):
    assert [found for found, *_ in _left(homework("별사탕", boss(name, "normal")))] == (
        [key] if key else []
    )


def test_different_levels_are_not_filled_in():
    one, two = homework("별사탕", boss("세렌")), homework("단풍잎", boss("세렌"))
    other = homework("돌의정령", boss("세렌", "normal"))
    assert _left(one, two) == [("seren", "hard", ("별사탕", "단풍잎"))]
    assert _left(one, other) == [("seren", None, ("별사탕", "돌의정령"))]


def test_bosses_i_hid_from_the_scheduler_stay_hidden():
    mine = homework("별사탕", boss("세렌"))
    assert bosses_left([mine], frozenset({BUCKET_BOSS})) == []


# ── 메뉴 ────────────────────────────────────────────────────────────────────


def _item(key: str, level: str | None, *names: str) -> Left:
    return Left(BOSSES[key], level, names or ("별사탕",))


def test_what_is_left_comes_first():
    left = [
        _item("seren", "hard"),
        _item("black-mage", "hard", "돌의정령"),
        _item("lucid", None, "별사탕", "단풍잎", "돌의정령"),
        _item("vellum", "chaos"),
    ]
    options = _options(left)
    assert options[:5] == [
        ("그 밖의 일정", "other", "제목을 적어요"),
        ("하드 세렌", "seren.hard", "별사탕이 이번 주에 남겼어요"),
        ("하드 검은 마법사", "black-mage.hard", "월간 · 돌의정령이 이번 달에 남겼어요"),
        ("루시드", "lucid", "별사탕 외 2개가 이번 주에 남겼어요"),
        ("카오스 벨룸", "vellum.chaos", "별사탕이 이번 주에 남겼어요"),
    ]
    values = [value for _, value, _ in options]
    assert len(values) == len(set(values)) == 24
    assert {"seren", "black-mage"} <= set(values)  # 다른 난이도도 고를 수 있다


@pytest.mark.parametrize("filled", [True, False])
def test_everything_left_still_fits_in_the_menu(filled):
    """메뉴는 25개다. 난이도를 채우는 것은 셋까지이고 나머지는 위로만 올린다."""
    left = [_item(b.key, b.levels[-1] if filled else None) for b in BOSSES.values()]
    values = [value for _, value, _ in _options(left)]
    assert len(values) == len(set(values)) == (25 if filled else 22)
    assert {key.split(".")[0] for key in values} == {"other", *BOSSES}
    assert [v for v in values[:5] if "." in v] == (
        ["jupiter.hard", "bellona.hard", "radiant-malefic-star.hard"] if filled else []
    )


def test_the_picked_boss_stays_picked():
    left = [_item("seren", "hard"), _item("lucid", None)]
    for key in ("seren", "lucid", "will"):
        screen = builder.first([], NOW, left=left, boss=BOSSES[key])
        menu = screen["view"].children[0]
        assert [o.value for o in menu.options if o.default] == [key]


def test_nothing_left_is_the_plain_menu():
    assert _options([]) == _options(())
    assert len(_options([])) == 22


def test_long_names_fit():
    left = [_item("black-mage", "hard", *["WWMMWWMMWWMM"] * 25)]
    assert max(len(text or "") for option in _options(left) for text in option) <= 100
