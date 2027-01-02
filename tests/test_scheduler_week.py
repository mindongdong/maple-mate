"""스케줄러의 지난 기록 (#191) — 지난주와 이번 주에 적는 것, 버튼을 눌러 나온 메시지."""

# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

import io
import json
from datetime import date, datetime

import pytest
from PIL import Image

from maple_mate.bot.cooldowns import ComponentCooldown
from maple_mate.nexon.client import KST
from maple_mate.scheduler import fetch, week
from maple_mate.scheduler.category_filter import (
    ALL_BUCKETS,
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
)
from maple_mate.scheduler.service import Subscription, parse_homework

from .test_scheduler_detail import _boss, _content
from .test_scheduler_fetch import error
from .test_scheduler_home import (  # noqa: F401
    ME,
    PLAN,
    _changed,
    _items,
    _states,
    _words,
    bot,
    mine,
    press,
)

SATURDAY = datetime(2027, 1, 2, 15, 40, tzinfo=KST)
LAST = [date(2026, 12, day) for day in range(24, 31)]
NONE = frozenset()
_QUEST = {"type": "quest", "quest_state": "1"}
_UNREGISTERED = {"registration_flag": "false"}
# 그 캐릭터로 접속하지 않아도 오는 것. 계정이 함께 쓴다
_SHARED_DAILY = [_content("몬스터파크", 3, 14)]
_SHARED_WEEKLY = [_content("에픽 던전"), _content("무릉도장")]

LAST_WEEK, THIS_WEEK = ("지난주", "mm:sch:last:bean"), ("이번 주", "mm:sch:this:bean")
BACK, ALL = ("돌아가기", "mm:sch:back:bean"), ("전체 보기", "mm:sch:home")


def _week(missed_daily=(), missed_boss=(), missed_weekly=(), black=None) -> dict:
    """접속한 날의 응답. 등록하지 않은 항목과 일간 보스도 함께 온다."""
    bosses = ("루시드", "윌", "스우")
    done = {"quest_state": "2"}
    return {
        "character_name": "핑크빈",
        "world_name": "스카니아",
        "character_level": 287,
        "daily_contents": [
            _content(
                f"[일일 퀘스트] {name}",
                **_QUEST | ({} if name in missed_daily else done),
            )
            for name in ("유령선 EX", "스타포스 필드", "경험치 획득")
        ]
        + [_content("등록하지 않은 일일", **_UNREGISTERED)],
        "weekly_contents": [
            _content(name, int(name not in missed_weekly))
            for name in ("에픽 던전", "[길드] 지하 수로")
        ],
        "boss_contents": [
            _boss(name, "bossWeekly", done=name not in missed_boss) for name in bosses
        ]
        + [_boss("자쿰", "bossDaily") | _UNREGISTERED]
        + ([] if black is None else [_boss("검은 마법사", "bossMonthly", done=black)]),
        "weekly_boss_clear_count": 3 - len(missed_boss),
        "weekly_boss_clear_limit_count": 12,
    }


def _away_today() -> dict:
    """그 주에는 접속했고 그날은 아니다. 일일과 일간 보스만 빠진다."""
    data = _week(missed_boss=("스우",)) | {"daily_contents": []}
    data["boss_contents"] = [
        b for b in data["boss_contents"] if b["cycle"] != "bossDaily"
    ]
    return data


def _away_all_week(*monthly: dict) -> dict:
    """초기화 뒤 같은 계정의 다른 캐릭터로만 접속했다."""
    return {
        "character_name": "핑크빈",
        "daily_contents": _SHARED_DAILY,
        "weekly_contents": _SHARED_WEEKLY,
        "boss_contents": list(monthly),
        "weekly_boss_clear_count": 0,
        "weekly_boss_clear_limit_count": 0,
    }


def _weekly(data: dict, *hidden: str) -> list[tuple]:
    hw = parse_homework(data)
    return [
        tuple(line) for line in week.weekly_lines(hw, frozenset(hidden), "기록 없음")
    ]


def _daily(answers: dict[int, dict], *hidden: str) -> list[tuple]:
    """answers = 12월의 날 → 그날의 응답. 없는 날은 못 받았다."""
    values = {date(2026, 12, day): parse_homework(d) for day, d in answers.items()}
    lines = week.daily_lines(values, LAST, frozenset(hidden))
    return [tuple(line) for line in lines]


# ── 한 주의 값 ──────────────────────────────────────────────────────────────


def test_what_was_missed():
    data = _week(missed_boss=("스우", "윌"), missed_weekly=("[길드] 지하 수로",))
    assert _weekly(data) == [
        ("주간 보스", 1, 3, ("하드 윌", "하드 스우"), ""),
        ("주간", 1, 2, ("지하 수로",), ""),
    ]


def test_a_week_away_is_not_a_miss():
    """보스가 0개이고 한도가 0이면 안 잡은 것이 아니라 접속하지 않은 주다. 주간도 같다."""
    nothing = [("주간 보스", 0, 0, (), "기록 없음"), ("주간", 0, 0, (), "기록 없음")]
    assert _weekly(_away_all_week()) == nothing
    assert _weekly(_away_all_week(_boss("검은 마법사", "bossMonthly"))) == nothing
    assert _weekly({}) == nothing


def test_a_week_without_a_kill_is_a_miss():
    [bosses, _] = _weekly(_week(missed_boss=("루시드", "윌", "스우")))
    assert bosses[1:3] == (0, 3) and len(bosses[3]) == 3


def test_nothing_is_missed_after_the_twelfth_kill():
    """한 주에 열둘까지만 잡는다. 열넷을 등록했으면 둘은 잡을 수 없었다."""
    data = _week()
    data["boss_contents"] = [
        _boss(f"보스{i}", "bossWeekly", done=i < 12) for i in range(14)
    ]
    data["weekly_boss_clear_count"] = 12
    assert _weekly(data)[0] == ("주간 보스", 12, 12, (), "")
    data["weekly_boss_clear_count"] = 11
    assert _weekly(data)[0][1:3] == (12, 14)


def test_what_is_not_registered_has_no_line():
    data = _week()
    for item in (*data["weekly_contents"], *data["boss_contents"]):
        item |= _UNREGISTERED
    assert _weekly(data) == []


@pytest.mark.parametrize(
    ("hidden", "labels"),
    [
        ((BUCKET_BOSS,), ["주간"]),
        ((BUCKET_WEEKLY,), ["주간 보스", "주간"]),  # 길드가 남는다
        ((BUCKET_WEEKLY, BUCKET_GUILD), ["주간 보스"]),
        ((BUCKET_DAILY,), ["주간 보스", "주간"]),
    ],
)
@pytest.mark.parametrize("data", [_week(), _away_all_week()])
def test_hidden_buckets_stay_hidden(hidden, labels, data):
    assert [line[0] for line in _weekly(data, *hidden)] == labels


def _ended(*counts: int | str) -> tuple[str | None, str, list[int]]:
    """목요일부터 그날까지 잡은 수 → (끝 값의 처치 수, 카드 밑의 글, 믿는 날들).

    `-` 는 그 주에 접속한 기록이 없는 값이고 `x` 는 못 받은 날이다.
    """
    values = {}
    for day, count in zip(LAST, counts, strict=True):
        if count != "x":
            data = _away_all_week() if count == "-" else _week()
            hw = parse_homework(data | {"weekly_boss_clear_count": count})
            values[day] = hw
    values = week.trusted(values, LAST[-1])
    end, note = week._end_of_week(values, LAST[-1])
    said = end and (end.weekly_boss_clear_count if end.weekly_seen else "-")
    return said, note, [day.day for day in values]


@pytest.mark.parametrize(
    ("counts", "said", "until"),
    [
        ((0, 3, 3, 5, 5, 9, 12), 12, ""),
        ((0, 3, 3, 5, 5, 9, 9), 9, ""),
        ((0, 3, 3, 5, 5, 2, 9), 9, ""),
        ((1, "-", "-", "-", "-", "-", "-"), 1, "12/24 목"),  # 목요일 새벽에만 접속했다
        ((0, "-", "-", "-", "-", "-", "-"), 0, "12/24 목"),
        ((0, 3, 3, 5, 5, 9, 0), 9, "12/29 화"),  # 초기화된 뒤의 값이 왔다
        ((0, 3, 3, 5, 5, 9, "-"), 9, "12/29 화"),
        ((0, 3, 3, 5, 5, 9, "x"), 9, "12/29 화"),
        ((0, 3, 3, 5, "-", "x", "x"), 5, "12/27 일"),
        (("-",) * 7, "-", ""),
        ((*("-",) * 6, "x"), None, ""),  # 그 뒤에 접속했는지 모른다
    ],
)
def test_the_last_day_with_a_record_speaks_for_the_week(counts, said, until):
    note = f"보스와 주간은 {until}까지의 기록이에요" if until else ""
    assert _ended(*counts)[:2] == (said, note)


def test_a_wednesday_after_the_reset_is_not_believed():
    """처치 수는 한 주 안에서 줄지 않는다. 일일도 다음 날의 것일 수 있어 그날은 못 받은 것으로 둔다."""
    assert _ended(0, 3, 3, 5, 5, 9, 0)[2] == [24, 25, 26, 27, 28, 29]
    assert len(_ended(0, 3, 3, 5, 5, 9, 9)[2]) == 7


def test_days_from_yesterday_back():
    """접속하지 않은 날은 놓친 것이 아니고, 못 받은 날은 그 날만 그렇게 적는다."""
    answers = {day: _week() for day in range(24, 31)}
    answers[30] = _week(missed_daily=("유령선 EX", "경험치 획득"))
    answers[29] = _away_today()
    answers[28] = _away_all_week()
    del answers[27]
    assert _daily(answers) == [
        ("12/30 수", 1, 3, ("유령선 EX", "경험치 획득"), ""),
        ("12/29 화", 0, 0, (), "기록 없음"),
        ("12/28 월", 0, 0, (), "기록 없음"),
        ("12/27 일", 0, 0, (), "받지 못함"),
        ("12/26 토", 3, 3, (), ""),
        ("12/25 금", 3, 3, (), ""),
        ("12/24 목", 3, 3, (), ""),
    ]


def test_a_daily_boss_is_daily():
    data = _week()
    data["boss_contents"].append(_boss("자쿰", "bossDaily", "normal"))
    assert _daily({30: data})[0] == ("12/30 수", 3, 4, ("노멀 자쿰",), "")
    assert _daily({30: data}, BUCKET_BOSS)[0][1:3] == (3, 3)


def test_daily_lines_without_anything_registered():
    none = _week()
    for item in none["daily_contents"]:
        item |= _UNREGISTERED
    assert _daily({30: none}) == []
    assert _daily({30: _week()}, BUCKET_DAILY) == []
    assert _daily({30: _away_all_week()}, BUCKET_DAILY) == []
    assert len(_daily({30: _away_all_week()})) == 7  # 한 주 내내 접속하지 않았다


@pytest.mark.parametrize(
    ("black", "line"),
    [
        (True, ("12월 월간", 1, 1, (), "")),
        (False, ("12월 월간", 0, 1, ("하드 검은 마법사",), "")),
        (None, None),  # 등록하지 않았다
    ],
)
def test_the_month_ends_on_its_last_day(black, line):
    values = {date(2026, 12, 31): parse_homework(_week(black=black))}
    found = week.monthly_line(values, [date(2026, 12, 31), date(2027, 1, 1)], NONE)
    assert found == line
    hidden = frozenset({BUCKET_BOSS})
    assert week.monthly_line(values, [date(2026, 12, 31)], hidden) is None


def test_most_weeks_have_no_month_end():
    values = {day: parse_homework(_week(black=True)) for day in LAST}
    assert week.monthly_line(values, LAST, NONE) is None


@pytest.mark.parametrize(
    ("shown", "this", "text"),
    [
        (LAST, False, "12월 24일 목 ~ 12월 30일 수"),
        ([date(2026, 12, 31), date(2027, 1, 1)], True, "12월 31일 목 ~ 어제"),
        ([date(2026, 12, 31)], True, "12월 31일 목"),
    ],
)
def test_the_span(shown, this, text):
    assert week.span(shown, this=this) == text


# ── 화면 ────────────────────────────────────────────────────────────────────


@pytest.fixture
def past(mine):
    """토요일. 핑크빈은 수요일에 윌을 잡아 스우만 놓쳤고, 말일에 검은 마법사를 잡았다."""
    mine.at = SATURDAY
    mine.nexon.answers["bean"] = _week(("유령선 EX",), ("윌",), ("에픽 던전",))
    before = _week(missed_boss=("윌", "스우"))
    mine.nexon.past = {day.isoformat(): before for day in LAST}
    mine.nexon.past |= {
        "2026-12-30": _week(missed_boss=("스우",)),
        "2026-12-31": _week(("경험치 획득",), black=True),
        "2027-01-01": _week(),
    }
    return mine


def _asked(mine) -> int:
    return mine.nexon.count("past")


def _loaded(clicked) -> dict:
    """먼저 `불러오는 중` 으로 바꾼 뒤에 채웠다."""
    assert clicked.steps == ["loading", "edit"]
    waiting = clicked.last("loading")
    assert waiting["attachments"] == [] and waiting["view"] is None
    assert "기록을 불러오고 있어요" in waiting["embed"].description
    return clicked.last("edit")


async def test_the_detail_has_the_button(past, press):
    screen = _changed(await press("mm:sch:char", value="bean"))
    _, buttons = _items(screen)
    assert buttons == [ALL, ("새로고침", "mm:sch:char:bean"), LAST_WEEK, PLAN]
    rows = [child.row for child in screen["view"].children if hasattr(child, "label")]
    assert rows[2:] == [2, 2]


async def test_last_week_then_this_week_and_back(past, press):
    await press("mm:sch:char", value="bean")
    screen = _loaded(await press("mm:sch:last:bean", at=1))
    assert _asked(past) == 7 and _states(past) == 3  # 오늘의 값은 상세가 받은 것을 쓴다
    words = _words(past)
    assert {"핑크빈", "Lv.287 · 스카니아", "지난주"} <= set(words)
    assert {"12월 24일 목 ~ 12월 30일 수", "2/3", "하드 스우"} <= set(words)
    assert words.count("놓친 것") == 1 and "수요일까지 남은 것" not in words
    assert _items(screen) == (None, [THIS_WEEK, BACK, ALL])
    assert screen["content"] == "-# 2027-01-02 15:40 기준 · NEXON Open API"
    assert screen["embed"] is None and len(screen["attachments"]) == 1

    screen = _loaded(await press("mm:sch:this:bean", at=2))
    assert _asked(past) == 9 and _states(past) == 3
    words = _words(past)
    assert {"이번 주", "12월 31일 목 ~ 어제", "수요일까지 남은 것"} <= set(words)
    assert {"하드 윌", "에픽 던전", "12월 월간", "1/1", "경험치 획득"} <= set(words)
    assert "유령선 EX" not in words  # 오늘의 일일은 상세에 있다
    assert _items(screen) == (None, [LAST_WEEK, BACK, ALL])

    _changed(await press("mm:sch:last:bean", at=3))  # 받아 둔 값은 바로 그린다
    _changed(await press("mm:sch:this:bean", at=4))
    assert _asked(past) == 9
    screen = _changed(await press("mm:sch:back:bean", at=5))
    assert "오늘까지" in _words(past) and _states(past) == 3
    assert LAST_WEEK in _items(screen)[1]


async def test_one_character_opens_it_from_the_home_and_comes_back(past, press):
    """캐릭터가 하나면 상세 대신 홈이 나온다."""
    past.characters = [("bean", "핑크빈")]
    assert LAST_WEEK in _items(_changed(await press("mm:sch:home")))[1]
    screen = _loaded(await press("mm:sch:last:bean", at=1))
    assert _items(screen) == (None, [THIS_WEEK, BACK, ALL])
    screen = _changed(await press("mm:sch:back:bean", at=2))
    assert "오늘까지" in _words(past) and LAST_WEEK in _items(screen)[1]


async def test_on_thursday_there_is_no_this_week(past, press):
    past.at = datetime(2026, 12, 31, 20, tzinfo=KST)
    screen = _loaded(await press("mm:sch:last:bean"))
    assert _items(screen) == (None, [BACK, ALL])
    assert "12월 24일 목 ~ 12월 30일 수" in _words(past)
    screen = _changed(await press("mm:sch:this:bean", at=1))  # 어제 열어 둔 메시지
    assert "지난주" in _words(past) and _items(screen) == (None, [BACK, ALL])
    assert _asked(past) == 7


@pytest.mark.parametrize("calls", range(1, 7))  # 금요일부터 수요일까지
async def test_this_week_is_as_many_calls_as_days(past, press, calls):
    past.at = datetime(2026, 12, 31, 20, tzinfo=KST)
    past.at = past.at.replace(year=2027, month=1, day=calls)
    await press("mm:sch:this:bean")
    assert _asked(past) == calls


async def test_last_week_asks_nothing_but_the_week(past, press):
    """봇이 다시 떠 오늘의 값을 잊어도 다른 캐릭터를 묻지 않는다."""
    _loaded(await press("mm:sch:last:bean"))
    assert (_asked(past), _states(past)) == (7, 0)
    assert "Lv.287 · 스카니아" in _words(past)
    [face] = [url for kind, url in past.nexon.calls if kind == "image"]
    assert "bean" in face


async def test_this_week_needs_todays_value(past, press):
    _loaded(await press("mm:sch:this:bean"))
    assert (_asked(past), _states(past)) == (2, 3)
    assert "하드 윌" in _words(past)


async def test_a_character_away_all_week(past, press):
    past.nexon.past |= {day.isoformat(): _away_all_week() for day in LAST}
    past.nexon.answers["bean"] = _week()
    await press("mm:sch:char", value="bean")
    screen = _loaded(await press("mm:sch:last:bean", at=1))
    words = _words(past)
    assert words.count("기록 없음") == 9
    assert not {"몬스터파크", "에픽 던전", "무릉도장"} & set(words)
    alt = screen["attachments"][0].description
    assert "주간 보스 기록 없음" in alt and "놓친 것" not in alt


async def test_only_the_failed_day_is_missing(past, press):
    past.nexon.past["2026-12-28"] = error("OPENAPI00011")
    screen = _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert words.count("받지 못함") == 1 and "하드 스우" in words
    assert screen["embed"] is None


async def test_without_wednesday_the_day_before_speaks_for_the_week(past, press):
    past.nexon.past["2026-12-30"] = error("OPENAPI00011")
    screen = _loaded(await press("mm:sch:last:bean"))
    assert screen["embed"].description == "보스와 주간은 12/29 화까지의 기록이에요"
    assert "1/3" in _words(past)
    past.nexon.past |= {day.isoformat(): _away_all_week() for day in LAST[:-1]}
    fetch.forget(ME)
    _loaded(await press("mm:sch:last:bean", at=1))
    assert _words(past).count("받지 못함") == 3  # 보스, 주간, 수요일


async def test_a_week_with_only_a_thursday_dawn(past, press):
    """목요일 새벽에 접속하고 만 주. 통째로 `기록 없음` 이 되지 않는다."""
    days = {day.isoformat(): _away_all_week() for day in LAST[1:]}
    past.nexon.past |= days | {"2026-12-24": _week(missed_boss=("스우",))}
    screen = _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert screen["embed"].description == "보스와 주간은 12/24 목까지의 기록이에요"
    assert "하드 스우" in words and words.count("기록 없음") == 6


async def test_a_reset_wednesday_is_written_as_not_fetched(past, press):
    reset = _week(("유령선 EX",), ("루시드", "윌", "스우"), black=False)
    past.nexon.past["2026-12-30"] = reset
    screen = _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert screen["embed"].description == "보스와 주간은 12/29 화까지의 기록이에요"
    assert words.count("받지 못함") == 1 and "1/3" in words
    assert not {"유령선 EX", "12월 월간"} & set(words)


@pytest.mark.parametrize("opened", [False, True])  # 상세를 먼저 열어 오늘의 값이 있는지
async def test_the_level_line_at_thursday_dawn(past, press, opened):
    """초기화 뒤의 값에는 레벨과 월드가 없다. 그것이 있는 마지막 날의 것을 적는다."""
    past.at = datetime(2026, 12, 31, 1, tzinfo=KST)
    past.nexon.past["2026-12-29"] = _week() | {"character_level": 288}
    past.nexon.past["2026-12-30"] = past.nexon.answers["bean"] = _away_all_week()
    if opened:
        await press("mm:sch:char", value="bean")
    _loaded(await press("mm:sch:last:bean", at=1))
    assert "Lv.288 · 스카니아" in _words(past)


async def test_wednesday_midnight_while_loading_this_week(past, press, monkeypatch):
    """수요일 밤에 연 `이번 주` 를 받는 사이에 목요일이 됐다. 지난주의 날과 새 주의 남은 것을 섞지 않는다."""
    past.at = datetime(2027, 1, 6, 23, 59, 59, tzinfo=KST)
    past.nexon.past |= {f"2027-01-0{day}": _week() for day in range(1, 7)}
    answer = past.nexon.scheduler_character_state

    async def midnight(api_key, ocid, date_iso=None):
        got = await answer(api_key, ocid, date_iso)
        past.at = datetime(2027, 1, 7, 0, 0, 1, tzinfo=KST)
        return got

    monkeypatch.setattr(past.nexon, "scheduler_character_state", midnight)
    screen = _loaded(await press("mm:sch:this:bean"))
    words = _words(past)
    assert "지난주" in words and "12월 31일 목 ~ 1월 6일 수" in words
    assert "수요일까지 남은 것" not in words
    assert _items(screen) == (None, [BACK, ALL])  # 목요일에는 이번 주가 없다


async def test_a_missed_month_is_not_something_left(past, press):
    past.nexon.past["2026-12-31"] = _week(black=False)
    screen = _loaded(await press("mm:sch:this:bean"))
    assert "놓친 것 하드 검은 마법사" in _words(past)
    alt = screen["attachments"][0].description
    assert "주간 보스 2/3, 수요일까지 남은 것 하드 윌" in alt
    assert "12월 월간 0/1, 놓친 것 하드 검은 마법사" in alt


async def test_hidden_buckets_are_written_under_the_card(past, press):
    past.subscription = Subscription(ME, 21, frozenset({BUCKET_BOSS, BUCKET_DAILY}))
    screen = _loaded(await press("mm:sch:last:bean"))
    assert screen["embed"].description == "일일·보스 숨김"
    words = _words(past)
    assert "일일" not in words and "주간 보스" not in words and "주간" in words


async def test_nothing_to_show(past, press):
    past.subscription = Subscription(ME, 21, frozenset(ALL_BUCKETS[:-1]))
    past.nexon.past |= {
        day.isoformat(): _week() | {"weekly_contents": []} for day in LAST
    }
    screen = _loaded(await press("mm:sch:last:bean"))
    assert "아직 보여 줄 것이 없어요" in screen["embed"].description
    assert _items(screen) == (None, [THIS_WEEK, BACK, ALL])


async def test_when_nexon_is_down(past, press):
    past.nexon.past = {f"{day}": error("OPENAPI00011") for day in LAST}
    screen = _loaded(await press("mm:sch:last:bean"))
    assert screen["embed"].description == "지금은 넥슨에서 기록을 불러올 수 없어요"
    assert screen["attachments"] == []
    retry = ("다시 시도", "mm:sch:last:bean")
    assert _items(screen) == (None, [retry, BACK, ALL])


async def test_todays_value_speaks_for_this_week_when_the_past_is_down(past, press):
    """지난 날을 하나도 못 받아도 오늘 받아 둔 보스와 주간은 나온다. 지난주에는 오늘의 값을 쓰지 않는다."""
    await press("mm:sch:char", value="bean")
    past.nexon.past = dict.fromkeys(past.nexon.past, error("OPENAPI00011"))
    _loaded(await press("mm:sch:this:bean", at=1))
    words = _words(past)
    assert "하드 윌" in words and words.count("받지 못함") == 2
    screen = _loaded(await press("mm:sch:last:bean", at=2))
    assert screen["embed"].description == "지금은 넥슨에서 기록을 불러올 수 없어요"


async def test_this_week_without_todays_value(past, press):
    """오늘의 값만 못 받았으면 지난 날은 그대로 나오고, 모두 못 받았으면 다시 시도한다."""
    past.nexon.answers["bean"] = error("OPENAPI00011")
    screen = _loaded(await press("mm:sch:this:bean"))
    words = _words(past)
    assert words.count("받지 못함") == 2 and "경험치 획득" in words
    assert "15:40 기준" in screen["content"]
    past.nexon.past = dict.fromkeys(past.nexon.past, error("OPENAPI00011"))
    fetch.forget(ME)
    screen = _loaded(await press("mm:sch:this:bean", at=1))
    assert screen["embed"].description == "지금은 넥슨에서 기록을 불러올 수 없어요"
    assert _items(screen)[1][0] == ("다시 시도", "mm:sch:this:bean")


async def test_the_time_below_the_card(past, press):
    """이번 주는 오늘의 값을 받은 때, 지난주는 지금이다. 오늘의 값을 다시 묻지 않는다."""
    await press("mm:sch:char", value="bean")
    past.at = SATURDAY.replace(hour=17, minute=5)
    shown = [
        _loaded(await press(f"mm:sch:{which}:bean", at=at))["content"]
        for at, which in enumerate(("this", "last"), 1)
    ]
    assert ["15:40 기준" in shown[0], "17:05 기준" in shown[1]] == [True, True]
    assert _states(past) == 3
    past.at = SATURDAY.replace(day=3, hour=9)  # 어제 받아 둔 값은 오늘의 것이 아니다
    await press("mm:sch:this:bean", at=3)
    assert _states(past) == 6


async def test_last_weeks_month_says_missed_once(past, press):
    past.at = datetime(2027, 1, 8, 15, 40, tzinfo=KST)
    past.nexon.past |= {f"2027-01-0{day}": _week() for day in range(1, 7)}
    past.nexon.past["2026-12-31"] = _week(black=False)
    screen = _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert "12월 월간" in words and "하드 검은 마법사" in words
    assert "놓친 것 놓친 것" not in screen["attachments"][0].description


async def test_a_month_end_that_did_not_come_has_no_line(past, press):
    past.nexon.past["2026-12-31"] = error("OPENAPI00011")
    _loaded(await press("mm:sch:this:bean"))
    words = _words(past)
    assert "12월 월간" not in words and words.count("받지 못함") == 1


async def test_only_daily_registered_and_no_settings_saved(past, press):
    past.subscription = None
    past.nexon.past |= {
        day.isoformat(): _week() | {"weekly_contents": [], "boss_contents": []}
        for day in LAST
    }
    _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert "일일" in words and "보스와 주간" not in words


async def test_a_character_nexon_does_not_know_keeps_its_name(past, press):
    """한 주가 모두 조회 대상이 아니면 응답에 이름과 레벨이 없다. 저장된 이름을 쓴다."""
    past.nexon.past = {f"{day}": error("OPENAPI00003") for day in LAST}
    _loaded(await press("mm:sch:last:bean"))
    words = _words(past)
    assert "핑크빈" in words and not any(word.startswith("Lv.") for word in words)
    assert words.count("기록 없음") == 9


async def test_a_dead_key_asks_for_a_new_one(past, press):
    past.nexon.past["2026-12-24"] = error("OPENAPI00005")
    screen = _loaded(await press("mm:sch:last:bean"))
    assert ("키 다시 등록", "mm:start:key") in _items(screen)[1]


async def test_the_daily_share_is_used_up(past, press, monkeypatch):
    monkeypatch.setattr(fetch, "CHARACTERS_A_DAY", 1)
    await press("mm:sch:last:star")
    screen = _loaded(await press("mm:sch:last:bean", at=1))
    assert screen["embed"].description == (
        "지난 기록은 하루에 캐릭터 10개까지 볼 수 있어요\n내일 다시 열어 주세요"
    )
    assert _items(screen) == (None, [BACK, ALL]) and _asked(past) == 7


async def test_the_calls_are_used_up_before_the_characters(past, press, monkeypatch):
    """못 받은 날을 거듭 물어 몫을 다 썼다. 캐릭터 열을 봤다고 하지 않는다."""
    monkeypatch.setattr(fetch, "CALLS_A_DAY", 6)
    screen = _loaded(await press("mm:sch:last:bean"))
    assert screen["embed"].description == (
        "오늘은 지난 기록을 더 불러올 수 없어요\n내일 다시 열어 주세요"
    )
    assert _items(screen) == (None, [BACK, ALL]) and _asked(past) == 0


@pytest.mark.parametrize("kind", ["last", "this", "back"])
@pytest.mark.parametrize("value", ["someone-else", "", "<@1>", "bean:star"])
async def test_only_my_characters_open(past, press, kind, value):
    screen = (await press(f"mm:sch:{kind}:{value}")).last("edit")
    assert "오늘의 스케줄러" in _words(past)
    assert _items(screen)[0] is not None and _asked(past) == 0


@pytest.mark.parametrize("kind", ["last", "this", "back"])
async def test_a_server_press_does_nothing(past, press, kind):
    assert (await press(f"mm:sch:{kind}:bean", guild_id=1)).steps == []
    assert past.nexon.calls == []


async def test_it_is_held_only_when_it_never_stops(past, press, monkeypatch):
    monkeypatch.setattr(ComponentCooldown, "retry_after", lambda *_: 5.0)
    held = await press("mm:sch:last:bean")
    assert held.steps == ["send"] and held.last("send")["ephemeral"] is True
    assert past.nexon.calls == []


async def test_the_words_for_those_who_cannot_see_it(past, press):
    await press("mm:sch:char", value="bean")
    past.nexon.past["2026-12-28"] = _away_today()
    screen = _loaded(await press("mm:sch:last:bean", at=1))
    [card] = screen["attachments"]
    assert Image.open(io.BytesIO(card.fp.read())).n_frames == 1
    assert card.description.startswith(
        "핑크빈 지난주. 12월 24일 목 ~ 12월 30일 수. 주간 보스 2/3, 놓친 것 하드 스우. 주간 2/2."
    )
    assert "12/28 월 기록 없음" in card.description
    said = json.dumps([*_words(past), card.description], ensure_ascii=False)
    assert "숙제" not in said
