"""레전드리가 유니크에서 몇 번 만인지 세기 (#306) — 틀리게 세느니 세지 않는다.

기록은 지어낸 것이다. 실제 기록에서도 옵션이 글자까지 이어지는지는 `scripts/spike_potential.py` 로 본다.
"""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta

import pytest

from maple_mate.history.potential_service import parse_cube_records, parse_reset_records
from maple_mate.news.enhance import FeatKind, Rolls, dates, earlier, pick
from maple_mate.news.rolls import count
from maple_mate.nexon.client import KST
from scripts.spike_potential import link_counts

NOON = datetime(2027, 1, 8, 12, 0, tzinfo=KST)
RING = "리스트레인트 링"
UP = {"에픽": "유니크", "유니크": "레전드리"}


class _Log:
    """한 계정의 기록. 넥슨처럼 큐브와 재설정을 따로 준다."""

    def __init__(self, seed: int = 0) -> None:
        self.random = random.Random(seed)
        self.now = NOON
        self.rows: list[dict] = []

    def lines(self, grade: str) -> list[dict]:
        names = ("STR", "DEX", "INT", "LUK", "올스탯", "공격력", "최대 HP", "방어력")
        return [
            {
                "value": f"{self.random.choice(names)} : +{self.random.randint(1, 13)}%",
                "grade": grade,
            }
            for _ in range(3)
        ]

    def item(self, name=RING, grade="에픽", **extra) -> _Item:
        return _Item(self, name, grade, extra)

    def parsed(self, rows=None) -> list:
        """받은 순서는 시각의 순서와 다르다. 넥슨은 최신부터, 우리는 큐브 뒤에 재설정을 붙인다."""
        rows = self.rows if rows is None else rows
        cubes = [r for r in rows if "cube_type" in r][::-1]
        resets = [r for r in rows if "potential_type" in r][::-1]
        return [*parse_cube_records(cubes), *parse_reset_records(resets)]

    def count(self, rows=None) -> Rolls | None:
        """소식이 고른 바로 그 레전드리에서 센다."""
        parsed = self.parsed(rows)
        cubes = [r for r in parsed if hasattr(r, "cube_type")]
        resets = [r for r in parsed if not hasattr(r, "cube_type")]
        start = NOON - timedelta(days=30)
        found, _ = pick(
            {"cube": cubes, "potential_reset": resets},
            {"cube": start, "potential_reset": start},
            self.now,
        )
        [feat] = [f for f in found if f.kind is FeatKind.LEGEND]
        return count(feat.record, parsed)


class _Item:
    """아이템 하나. 윗잠과 아랫잠의 지금 옵션을 들고 있는다."""

    def __init__(self, log: _Log, name: str, grade: str, extra: dict) -> None:
        self.log, self.name, self.extra = log, name, extra
        self.has = {"": log.lines(grade), "additional_": log.lines(grade)}

    def roll(
        self, *, up=False, keep=False, additional=False, reset=False, gap=3
    ) -> _Item:
        """한 번 돌린다. up = 등급이 오른다, keep = 옛 옵션을 고른다."""
        log = self.log
        log.now += timedelta(seconds=gap)
        side = "additional_" if additional else ""
        old = self.has[side]
        grade = old[0]["grade"]
        new = log.lines(UP[grade] if up else grade)
        other = "" if additional else "additional_"
        kind = (
            {"potential_type": "에디셔널 잠재능력" if additional else "잠재능력"}
            if reset
            else {"cube_type": "에디셔널 큐브" if additional else "블랙 큐브"}
        )
        row = {
            "target_item": self.name,
            "item_equipment_part": "반지",
            "item_level": 160,
            "character_name": "단풍이",
            "date_create": log.now.isoformat(),
            f"before_{side}potential_option": old,
            f"after_{side}potential_option": new,
            f"before_{other}potential_option": self.has[other],
            f"after_{other}potential_option": self.has[other],
        }
        log.rows.append(row | kind | self.extra)
        if not keep:
            self.has[side] = new
        return self

    def rolls(self, times: int, **how) -> _Item:
        for _ in range(times):
            self.roll(**how)
        return self


@pytest.fixture
def log() -> _Log:
    return _Log()


# ── 시작과 횟수 ─────────────────────────────────────────────────────────────


def test_only_the_rolls_after_unique(log):
    log.item().rolls(5).roll(up=True).rolls(42).roll(up=True)
    assert log.count() == Rolls(43, started=True)


def test_right_after_unique_is_one(log):
    log.item().roll(up=True).roll(up=True)
    assert log.count() == Rolls(1, started=True)


@pytest.mark.parametrize("times", [0, 1, 42])
def test_without_the_start_it_is_only_what_we_saw(log, times):
    """유니크를 사서 돌렸거나 이레보다 전에 유니크가 됐다."""
    log.item(grade="유니크").rolls(times).roll(up=True)
    assert log.count() == Rolls(times + 1, started=False)


def test_what_happened_after_the_legendary_is_left_out(log):
    item = log.item().roll(up=True).rolls(4).roll(up=True)
    item.roll(gap=0).rolls(3)
    assert log.count() == Rolls(5, started=True)


# ── 옛 옵션, 큐브와 재설정, 윗잠과 아랫잠 ───────────────────────────────────


def test_keeping_the_old_options_is_a_roll_too(log):
    item = log.item().roll(up=True).rolls(3, keep=True).roll().rolls(2, keep=True)
    item.roll(up=True)
    assert log.count() == Rolls(7, started=True)


def test_cubes_and_resets_are_counted_together(log):
    item = log.item().roll(up=True, reset=True)
    for reset in (False, True, True, False, True):
        item.roll(reset=reset, keep=reset)
    item.roll(up=True)
    assert log.count() == Rolls(6, started=True)


@pytest.mark.parametrize("additional", [False, True])
def test_the_two_potentials_of_an_item_are_apart(log, additional):
    """윗잠과 아랫잠을 번갈아 돌렸다. 다른 쪽의 횟수도 등급도 섞이지 않는다."""
    item = log.item()
    item.roll(up=True, additional=additional).rolls(4, additional=not additional)
    for reset in (False, True, False):
        item.roll(additional=additional, reset=reset)
        item.roll(additional=not additional, reset=reset, keep=reset)
    item.roll(up=True, additional=not additional)  # 다른 쪽은 유니크까지만 올랐다
    item.roll(up=True, additional=additional)
    assert log.count() == Rolls(4, started=True)


def test_both_potentials_reach_legendary(log):
    """한 확인에 윗잠과 아랫잠이 모두 올랐으면 저마다 센다."""
    item = log.item().roll(up=True).roll(up=True, additional=True)
    item.rolls(2).roll(up=True).rolls(6, additional=True).roll(up=True, additional=True)
    rows = log.parsed()
    seen = {"cube": NOON - timedelta(hours=1)}
    found, _ = pick({"cube": rows}, seen, log.now)
    counted = {feat.additional: count(feat.record, rows) for feat in found}
    assert counted == {False: Rolls(3, True), True: Rolls(7, True)}


def test_another_character_and_other_items_do_not_matter(log):
    """창고로 옮겨 돌린 것도 같은 아이템이다. 이름이 다른 아이템은 끼어도 된다."""
    item, other = log.item().roll(up=True), log.item("몽환의 벨트", "유니크")
    item.extra = {"character_name": "핑크빈"}
    item.roll()
    other.rolls(3)
    item.extra = {}
    item.roll().roll(up=True)
    assert log.count() == Rolls(3, started=True)


# ── 확실하지 않으면 세지 않는다 ─────────────────────────────────────────────


def test_two_items_of_the_same_name(log):
    """같은 반지 두 개를 번갈아 돌렸다. 어느 것의 횟수인지 알 수 없다."""
    one, two = log.item().roll(up=True), log.item(grade="유니크")
    for _ in range(3):
        one.roll()
        two.roll()
    one.roll(up=True)
    assert log.count() is None


def test_two_items_of_the_same_name_one_after_another(log):
    """먼저 돌린 것이 레전드리가 된 뒤 다른 것을 처음부터 돌렸으면 뒤의 것을 셀 수 있다."""
    log.item().roll(up=True).rolls(9).roll(up=True)
    log.item().rolls(2).roll(up=True).rolls(4).roll(up=True)
    assert log.count() == Rolls(5, started=True)


@pytest.mark.parametrize("up", [False, True])
def test_the_other_item_right_before_the_start_we_did_not_see(log, up):
    """유니크로 산 반지의 앞에 같은 이름의 반지가 있다. 앞의 것까지 세지 않는다."""
    log.item(grade="유니크").rolls(5).roll(up=up)
    log.item(grade="유니크").rolls(3).roll(up=True)
    assert log.count() is None


@pytest.mark.parametrize("lost", [1, 5, 9])
def test_a_roll_missing_in_the_middle(log, lost):
    log.item().roll(up=True).rolls(9).roll(up=True)
    del log.rows[lost]
    assert log.count() is None


def test_a_missing_day_in_the_middle(log):
    item = log.item().roll(up=True).rolls(4)
    first = len(log.rows)
    log.now += timedelta(days=1)
    item.rolls(6)
    second = len(log.rows)
    log.now += timedelta(days=1)
    item.rolls(3).roll(up=True)
    assert log.count() == Rolls(14, started=True)
    assert log.count(log.rows[:first] + log.rows[second:]) is None
    assert log.count(log.rows[second:]) == Rolls(4, started=False)


def test_a_scroll_that_made_it_unique_leaves_no_start(log):
    """주문서로 유니크가 된 기록은 큐브에도 재설정에도 없다. 에픽 때의 기록에 이어지지 않는다."""
    item = log.item().rolls(3)
    item.has[""] = log.lines("유니크")
    item.rolls(2).roll(up=True)
    assert log.count() is None


def test_a_rejected_legendary_is_not_counted_over(log):
    item = log.item().roll(up=True).rolls(2).roll(up=True, keep=True)
    item.roll().roll(up=True)
    assert log.count() is None


@pytest.mark.parametrize("where", [0, 2, -1])
@pytest.mark.parametrize("blank", [[], None, [{"grade": "유니크"}]])
def test_without_the_options_we_cannot_tell(log, where, blank):
    log.item().roll(up=True).rolls(3).roll(up=True)
    rows = [dict(row) for row in log.rows]
    if where == 0:
        rows[0]["after_potential_option"] = blank
    else:
        rows[where]["before_potential_option"] = blank or [{"grade": "유니크"}]
    assert log.count(rows) is None


def test_grades_alone_do_not_link(log):
    """옵션의 글이 하나도 오지 않으면 등급은 모두 같아 보인다. 한 건뿐이어도 더 찾아볼 까닭이 없다."""
    log.item().roll(up=True).rolls(3).roll(up=True)
    for row in log.rows:
        for side in ("before", "after"):
            options = row[f"{side}_potential_option"]
            row[f"{side}_potential_option"] = [{"grade": o["grade"]} for o in options]
    assert log.count() is None
    assert log.count(log.rows[-1:]) is None


def test_two_rolls_without_words_do_not_link_by_grade(log):
    """레전드리의 앞 기록까지는 이어지지만, 그 앞은 등급만 같고 옵션의 글이 없다."""
    log.item().roll(up=True).rolls(3).roll(up=True)
    for row, side in ((log.rows[2], "after"), (log.rows[3], "before")):
        options = row[f"{side}_potential_option"]
        row[f"{side}_potential_option"] = [{"grade": o["grade"]} for o in options]
    assert log.count() is None


@pytest.mark.parametrize(
    "changed", [{"item_equipment_part": "무기"}, {"item_level": 200}]
)
def test_the_same_name_but_another_kind_of_gear(log, changed):
    log.item().roll(up=True).rolls(3).roll(up=True)
    rows = [dict(row) for row in log.rows]
    rows[2] |= changed
    assert log.count(rows) is None


@pytest.mark.parametrize("when", ["", None, "어제"])
def test_a_roll_without_a_time(log, when):
    log.item().roll(up=True).rolls(3).roll(up=True)
    log.rows[2]["date_create"] = when
    assert log.count() is None


def test_the_same_record_twice_is_one(log):
    log.item().roll(up=True).rolls(3, keep=True).rolls(3).roll(up=True)
    assert log.count(log.rows * 2) == Rolls(7, started=True)


# ── 시각이 같은 기록 ────────────────────────────────────────────────────────


@pytest.mark.parametrize("backwards", [False, True])
def test_rolls_of_the_same_second(log, backwards):
    item = log.item().rolls(2).roll(up=True, gap=0).roll(gap=0).roll(gap=0, keep=True)
    item.roll(gap=0, keep=True).roll(gap=0).roll().roll(up=True, gap=0).roll(gap=0)
    rows = log.rows[::-1] if backwards else log.rows
    assert log.count(rows) == Rolls(6, started=True)


def test_a_stranger_in_the_same_second(log):
    item, other = log.item().roll(up=True), log.item(grade="유니크")
    item.roll()
    other.roll(gap=0)
    item.roll().roll(up=True)
    assert log.count() is None


def test_a_stranger_in_the_second_it_became_unique(log):
    item, other = log.item().rolls(2), log.item(grade="유니크")
    item.roll(up=True)
    other.roll(gap=0)
    item.roll().roll(up=True)
    assert log.count() is None


# ── 마구 돌려 보기 ──────────────────────────────────────────────────────────


def _play(log: _Log, item: _Item) -> int:
    """에픽부터 레전드리까지 아무렇게나 돌린다. 유니크에서 돌린 횟수를 돌려준다."""
    tries = 0
    while item.has[""][0]["grade"] != "레전드리":
        unique = item.has[""][0]["grade"] == "유니크"
        up = log.random.random() < 0.1
        keep = not up and log.random.random() < 0.4
        gap = log.random.choice((0, 1, 2))
        item.roll(up=up, keep=keep, reset=log.random.random() < 0.3, gap=gap)
        tries += unique
        if log.random.random() < 0.2:
            item.roll(additional=True, keep=True)
    return tries


@pytest.mark.parametrize("seed", range(150))
def test_one_item_is_always_right(seed):
    log = _Log(seed)
    tries = _play(log, log.item())
    assert log.count() == Rolls(tries, started=True)


def test_two_items_are_never_wrong():
    counted = 0
    for seed in range(300):
        log = _Log(seed)
        one, two = log.item(), log.item(grade="유니크")
        tries = 0
        while one.has[""][0]["grade"] != "레전드리":
            if log.random.random() < 0.15:
                two.roll(keep=log.random.random() < 0.4, gap=log.random.choice((0, 1)))
            unique = one.has[""][0]["grade"] == "유니크"
            up = log.random.random() < 0.2
            one.roll(up=up, keep=not up and log.random.random() < 0.4)
            tries += unique
        found = log.count()
        assert found in (None, Rolls(tries, started=True))
        counted += found is not None
    assert 0 < counted < 300


# ── 볼 날짜, 실제 기록을 보는 도구 ──────────────────────────────────────────


def test_seven_days_with_today():
    days = [*reversed(dates(NOON)), *earlier(NOON)]
    assert days == [date(2027, 1, 8) - timedelta(days=back) for back in range(7)]


def test_the_spike_counts_pairs_without_telling_the_options(log):
    item = log.item().roll(up=True).roll(keep=True).roll(reset=True, gap=0)
    log.item("몽환의 벨트").roll()
    item.has[""] = log.lines("유니크")
    item.roll()
    assert link_counts(log.parsed()) == {
        "새 옵션으로 이어짐": 1,
        "옛 옵션으로 이어짐": 1,
        "이어지지 않음": 1,
        "큐브와 재설정 사이": 2,
        "그 가운데 이어짐": 1,
        "시각이 같음": 1,
    }
