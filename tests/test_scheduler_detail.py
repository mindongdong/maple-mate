"""스케줄러 캐릭터 상세 (#182) — 남은 것을 묶음으로 나누고, 버튼을 눌러 나온 메시지를 본다."""

# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from maple_mate.scheduler import detail
from maple_mate.scheduler.category_filter import (
    ALL_BUCKETS,
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
)
from maple_mate.scheduler.service import Subscription, home_rows, parse_homework

from .test_scheduler_fetch import error
from .test_scheduler_home import (  # noqa: F401
    ME,
    PLAN,
    RETRY,
    SETTINGS,
    _changed,
    _items,
    _state,
    _states,
    _words,
    bot,
    mine,
    press,
)

MONDAY, WEDNESDAY = date(2026, 12, 28), date(2026, 12, 30)
MONTH_END, BOTH = date(2026, 12, 31), date(2027, 3, 31)  # BOTH = 말일인 수요일
_PACKAGE = Path(__file__).resolve().parents[1] / "maple_mate"
_FLAG = {"registration_flag": "true"}


def _content(name, now=0, most=1, **more) -> dict:
    kept = {"content_name": name, "now_count": now, "max_count": most}
    return {**kept, "type": "contents", **_FLAG, **more}


def _boss(name, cycle, difficulty="hard", done=False, order=0) -> dict:
    return {
        "content_name": name,
        "cycle": cycle,
        "difficulty": difficulty,
        "complete_flag": "true" if done else "false",
        "list_order_no": order,
        **_FLAG,
    }


def _full() -> dict:
    """묶음마다 남은 것과 끝낸 것이 있다. 남은 것 9개(월요일에는 오늘까지 3개), 끝낸 것 7개."""
    quest = {"type": "quest"}
    return {
        "character_name": "핑크빈",
        "world_name": "스카니아",
        "character_level": 287,
        "daily_contents": [
            _content("[일일 퀘스트] 유령선 EX", quest_state="1", **quest),
            _content("[일일 퀘스트] 끝낸 퀘스트", quest_state="2", **quest),
            _content("[일일 퀘스트] 못 하는 퀘스트", quest_state="0", **quest),
            _content("몬스터파크", 7, 14),
            _content("끝낸 횟수", 2, 2),
        ],
        "weekly_contents": [
            _content("에픽 던전"),
            _content("끝낸 주간", 1),
            _content("[길드] 지하 수로", 0, 0),
            _content("[길드] 끝낸 길드", 120, 0),
        ],
        "boss_contents": [
            _boss("윌", "bossWeekly", order=2),
            _boss("루시드", "bossWeekly", order=1),
            _boss("끝낸 주간 보스", "bossWeekly", done=True),
            _boss("자쿰", "bossDaily", "normal"),
            _boss("끝낸 일간 보스", "bossDaily", done=True),
            _boss("검은 마법사", "bossMonthly", "extreme"),
            _boss("새 보스", "bossSeason", "chaos"),
            _boss("끝낸 월간 보스", "bossMonthly", done=True),
        ],
    }


def _sections(data: dict, *hidden: str, day=MONDAY) -> tuple[list, list]:
    today, later = detail.sections(parse_homework(data), frozenset(hidden), day)
    return [tuple(item) for item in today], [tuple(item) for item in later]


GHOST, PARK = ("유령선 EX", "", ""), ("몬스터파크", "7/14", "")
ZAKUM = ("자쿰", "노멀", "")
LATER = [
    ("루시드", "하드", "수요일까지"),
    ("윌", "하드", "수요일까지"),
    ("에픽 던전", "", "주간"),
    ("지하 수로", "", "길드"),
    ("검은 마법사", "익스트림", "이달 말까지"),
    ("새 보스", "카오스", "보스"),
]
FULL = ([GHOST, PARK, ZAKUM], LATER)


# ── 두 덩어리 ───────────────────────────────────────────────────────────────


def test_only_what_is_left_in_two_blocks():
    assert _sections(_full()) == FULL


@pytest.mark.parametrize(
    ("hidden", "gone"),
    [
        (BUCKET_DAILY, {"유령선 EX", "몬스터파크"}),
        (BUCKET_WEEKLY, {"에픽 던전"}),
        (BUCKET_BOSS, {"자쿰", "루시드", "윌", "검은 마법사", "새 보스"}),
        (BUCKET_GUILD, {"지하 수로"}),
    ],
)
def test_a_hidden_bucket_takes_its_items_away(hidden, gone):
    kept = tuple([item for item in part if item[0] not in gone] for part in FULL)
    assert _sections(_full(), hidden) == kept


@pytest.mark.parametrize("cycle", ["bossSeason", "", None])
def test_a_boss_of_an_unknown_cycle_has_no_deadline(cycle):
    data = {"boss_contents": [_boss("새 보스", cycle)]}
    assert _sections(data) == ([], [("새 보스", "하드", "보스")])


def test_a_count_is_shown_even_before_it_starts():
    data = {"weekly_contents": [_content("몬스터파크", 0, 14)]}
    assert _sections(data) == ([], [("몬스터파크", "0/14", "주간")])


def test_names_do_not_decide_the_block():
    """이름을 모두 바꿔도 필드가 같으면 같은 자리에 든다. `[길드]` 는 넥슨이 붙이는 분류다."""
    data = _full()
    for kind in ("daily_contents", "weekly_contents", "boss_contents"):
        for item in data[kind]:
            guild = item["content_name"].startswith("[길드]")
            item["content_name"] = "[길드] 수요일" if guild else "오늘 주간 보스"
    renamed = [[item[1:] for item in part] for part in _sections(data)]
    assert renamed == [[item[1:] for item in part] for part in FULL]


def test_deadlines_are_written_in_one_place():
    for path in _PACKAGE.rglob("*.py"):
        if path.name != "texts.py":
            source = path.read_text(encoding="utf-8")
            for due in ("오늘까지", "수요일까지", "이달 말까지"):
                assert due not in source, path


@pytest.mark.parametrize(
    ("day", "bosses"),
    [
        (MONDAY, set()),
        (WEDNESDAY, {"루시드", "윌"}),
        (MONTH_END, {"검은 마법사"}),
        (BOTH, {"루시드", "윌", "검은 마법사"}),
    ],
)
@pytest.mark.parametrize("hidden", [(), *((bucket,) for bucket in ALL_BUCKETS)])
def test_the_counts_are_the_ones_on_the_home(hidden, day, bosses):
    hw, off = parse_homework(_full()), frozenset(hidden)
    [row] = home_rows([("bean", hw)], off, day)
    today, later = _sections(_full(), *hidden, day=day)
    due = {"유령선 EX", "몬스터파크", "자쿰"} | bosses
    assert all(name in due and not when for name, _, when in today)
    assert all(name not in due and when for name, _, when in later)
    assert (row.today, row.later) == (len(today), len(later))


# ── 고른 캐릭터 ─────────────────────────────────────────────────────────────


@pytest.fixture
def full(mine):
    mine.nexon.answers["bean"] = _full()
    return mine


def _picked(screen) -> list[str]:
    """메뉴에서 골라져 있는 캐릭터."""
    return [o.label for o in screen["view"].children[0].options if o.default]


async def test_picking_changes_the_message_and_back(full, press):
    await press()
    screen = _changed(await press("mm:sch:char", value="bean", at=1))
    assert len(screen["attachments"]) == 1
    words = _words(full)
    assert {"핑크빈", "3개 남음", "Lv.287 · 스카니아", "완료 7개"} <= set(words)
    assert not any("끝낸" in word or "못 하는" in word for word in words)
    titles = [word for word in words if word in {"오늘까지", "주간·월간 6개"}]
    assert titles == ["오늘까지", "주간·월간 6개"]
    due = words[words.index("오늘까지") : words.index("주간·월간 6개")]
    assert [w for w in due if w in {name for name, *_ in FULL[0]}] == [
        name for name, *_ in FULL[0]
    ]
    menu, buttons = _items(screen)
    assert [value for _, value in menu] == ["bean", "star", "snail"]
    assert _picked(screen) == ["핑크빈 · 3개 남음"]
    again = ("새로고침", "mm:sch:char:bean")
    week = ("지난주", "mm:sch:last:bean")
    assert buttons == [("전체 보기", "mm:sch:home"), again, week, PLAN]
    assert screen["content"] == "-# 2026-12-28 21:00 기준 · NEXON Open API"
    assert screen["embed"] is None

    home = _changed(await press("mm:sch:home", at=2))
    assert "오늘의 스케줄러" in _words(full) and _picked(home) == []
    assert _states(full) == 3  # 받아 둔 값으로 오간다


async def test_a_finished_character(mine, press):
    screen = _changed(await press("mm:sch:char", value="snail"))
    assert _words(mine) == [
        "다 끝냈어요",
        "12월 28일 월요일",
        "초록달팽이",
        "Lv.285 · 스카니아",
        "완료 11개",
    ]
    assert _picked(screen) == ["초록달팽이 · 다 끝냈어요"]
    [face] = [url for kind, url in mine.nexon.calls if kind == "image"]
    assert "snail" in face and "emotion=E09" in face


async def test_only_the_week_is_left(mine, press):
    mine.nexon.answers["bean"] = _state("핑크빈", boss=2, done=1)
    screen = _changed(await press("mm:sch:char", value="bean"))
    assert {"오늘은 끝", "수요일까지", "완료 1개"} <= set(_words(mine))
    assert _picked(screen) == ["핑크빈 · 오늘은 끝"]
    [face] = [url for kind, url in mine.nexon.calls if kind == "image"]
    assert "emotion=E09" in face


async def test_hidden_buckets(full, press):
    hidden = frozenset({BUCKET_BOSS, BUCKET_GUILD})
    full.subscription = Subscription(ME, 21, hidden, enabled=False)
    screen = _changed(await press("mm:sch:char", value="bean"))
    words = _words(full)
    assert {"2개 남음", "완료 3개"} <= set(words)
    assert not any("보스" in word or "길드" in word for word in words)
    assert screen["embed"].description == "보스·길드 숨김"  # 꺼진 알림은 홈에만 적는다


async def test_missing_picture_does_not_stop_it(full, press):
    full.nexon.no_picture = {"bean"}
    screen = _changed(await press("mm:sch:char", value="bean"))
    assert len(screen["attachments"]) == 1


@pytest.mark.parametrize(
    ("level", "world", "info"),
    [(287, None, "Lv.287"), (None, "스카니아", "스카니아")],
)
async def test_unknown_level_or_world_is_left_out(full, press, level, world, info):
    full.nexon.answers["bean"] |= {"character_level": level, "world_name": world}
    _changed(await press("mm:sch:char", value="bean"))
    assert info in _words(full)


async def test_homework_is_not_said_anywhere(full, press):
    screen = _changed(await press("mm:sch:char", value="bean"))
    said = [*_words(full), str(screen["content"])]
    said += [str(item.to_component_dict()) for item in screen["view"].children]
    assert not any("숙제" in text for text in said)


# ── 새로고침 ────────────────────────────────────────────────────────────────


async def test_refresh_stays_on_the_character(full, press):
    await press("mm:sch:char", value="bean")
    full.nexon.answers["bean"] = _state("핑크빈", daily=1, done=15)
    screen = _changed(await press("mm:sch:char:bean", at=1))
    assert _states(full) == 6
    assert {"핑크빈", "1개 남음", "완료 15개"} <= set(_words(full))
    assert _picked(screen) == ["핑크빈 · 1개 남음"]


async def test_refresh_shares_the_ten_seconds_with_the_home(full, press):
    await press("mm:sch:refresh")
    again = await press("mm:sch:char:bean", at=5)
    assert again.steps == ["send"]  # 누른 화면은 그대로다
    assert again.last("send")["ephemeral"] is True
    assert "잠시 뒤에 다시 눌러 주세요" in again.last("send")["embed"].description
    assert _items(again.last("send"))[1] == [("다시 시도", "mm:sch:char:bean")]
    assert _states(full) == 3


async def test_a_character_that_failed_goes_home(full, press):
    await press("mm:sch:char", value="bean")
    full.nexon.answers["bean"] = error("OPENAPI00011")
    screen = _changed(await press("mm:sch:char:bean", at=1))
    assert "오늘의 스케줄러" in _words(full) and "핑크빈" not in _words(full)
    assert [value for _, value in _items(screen)[0]] == ["star", "snail"]
    assert _states(full) == 6  # 홈을 그리며 또 부르지 않는다


async def test_when_nexon_is_down(full, press):
    full.nexon.answers = dict.fromkeys(("bean", "star", "snail"), error("OPENAPI00011"))
    screen = _changed(await press("mm:sch:char:bean"))
    assert screen["embed"].description == "지금은 넥슨에서 기록을 불러올 수 없어요"
    assert screen["attachments"] == []
    assert _items(screen) == (None, [RETRY, SETTINGS, PLAN])


# ── 남의 캐릭터 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("value", ["someone-else", "", "<@1>", "bean:star"])
@pytest.mark.parametrize("refresh", [False, True])
async def test_only_my_characters_open(full, press, value, refresh):
    """메뉴의 값과 버튼의 id 는 바꿔 보낼 수 있다. 내 목록에 없으면 홈이고, 그 값으로 넥슨을 부르지 않는다."""
    clicked = (
        press(f"mm:sch:char:{value}") if refresh else press("mm:sch:char", value=value)
    )
    screen = _changed(await clicked)
    assert "오늘의 스케줄러" in _words(full) and _picked(screen) == []
    asked = [ocid for kind, ocid in full.nexon.calls if kind == "state"]
    assert sorted(asked) == ["bean", "snail", "star"]


@pytest.mark.parametrize("values", [None, [], ["bean", "star"]])
async def test_a_menu_without_one_choice_goes_home(full, press, values):
    screen = _changed(await press("mm:sch:char", values=values))
    assert "오늘의 스케줄러" in _words(full) and _picked(screen) == []


@pytest.mark.parametrize("custom_id", ["mm:sch:char", "mm:sch:char:bean"])
async def test_a_removed_character_does_not_open(full, press, custom_id):
    await press("mm:sch:char", value="bean")
    full.characters = [c for c in full.characters if c[0] != "bean"]
    _changed(await press(custom_id, value="bean", at=1))
    assert "오늘의 스케줄러" in _words(full) and "핑크빈" not in _words(full)


async def test_a_character_with_nothing_to_show_goes_home(full, press):
    full.nexon.answers["bean"] = _state("핑크빈", guild=(0,))
    full.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}))
    _changed(await press("mm:sch:char", value="bean"))
    assert "오늘의 스케줄러" in _words(full) and "핑크빈" not in _words(full)


async def test_refresh_works_only_in_the_bot_dm(full, press):
    clicked = await press("mm:sch:char:bean", guild_id=1)
    assert clicked.log == [] and full.nexon.calls == []


async def test_without_a_key_nexon_is_not_asked(full, press):
    full.has_key = False
    for clicked in (press("mm:sch:char", value="bean"), press("mm:sch:char:bean")):
        screen = _changed(await clicked)
        assert screen["embed"].title == "스케줄러를 시작해요"
    assert full.nexon.calls == []
