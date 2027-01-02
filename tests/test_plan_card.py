"""일정 카드와 만들기 화면의 글, 메뉴, 버튼 (#413). 디스코드에 보이는 대로 확인한다."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest

from maple_mate.nexon.client import KST
from maple_mate.plan import builder, card, rules, service
from maple_mate.plan.models import Plan
from maple_mate.plan.rules import BOSSES, Draft, What
from maple_mate.plan.service import Saved

from .button_rows import LIMIT, row_width
from .plan_helpers import labels

NOW = datetime(2027, 1, 2, 15, 40, tzinfo=KST)  # 토요일
SEREN = What(BOSSES["seren"], "hard")
BLACK_MAGE = What(BOSSES["black-mage"], "hard")
RACE = What(title="길드 플래그 레이스")
NAMES = {1: "지우", 2: "서준", 3: "하늘"}


def saved(
    *people: int, what=SEREN, day=date(2027, 1, 5), minute=1290, **given
) -> Saved:
    boss = what.boss
    given = {"guild_id": 1, "channel_id": 5, "message_id": 9, "moves": 0} | given
    plan = Plan(
        **{"id": 7, "creator_id": people[0]} | given,
        kind="boss" if boss else "other",
        boss=boss and boss.key,
        difficulty=what.level,
        title=what.title,
        capacity=what.capacity,
        start_at=rules.start_at(day, minute),
    )
    return Saved(plan, people)


# ── 채널의 카드 ─────────────────────────────────────────────────────────────


def test_a_boss_party():
    said = card.message(saved(1, 2, 3), NAMES, NOW)
    assert said["content"] == (
        "**하드 세렌 약속 · 3/6명**\n"
        "<t:1799152200:F> · <t:1799152200:R>\n"
        "지우 · 서준 · 하늘\n"
        "-# 지우 님이 올린 일정 · 시작 30분 전에 이 채널에서 불러요"
    )
    assert labels(said["view"]) == ["같이 가기", "빠지기", "일정 관리", "일정 추가"]
    assert said["attachments"] == []


def test_a_weekly_plan_says_its_day():
    """밤 12시 반은 고른 날의 밤이다. 시작했거나 취소한 카드에는 없다."""
    plan = saved(1, day=date(2027, 1, 6), minute=24 * 60 + 30, weekly=True)
    foot = card.message(plan, NAMES, NOW)["content"].split("\n")[-1]
    assert foot == (
        "-# 지우 님이 올린 일정 · 매주 수요일 · 시작 30분 전에 이 채널에서 불러요"
    )
    started = card.message(plan, NAMES, plan.plan.start_at)["content"]
    cancelled = card.message(plan, NAMES, NOW, cancelled=True)["content"]
    assert "매주" not in started + cancelled


def test_something_else_has_no_seats():
    said = card.message(saved(3, 1, what=RACE), NAMES, NOW)["content"]
    assert said.startswith("**길드 플래그 레이스 · 2명**\n")


def test_after_the_start():
    plan = saved(1, 2)
    said = card.message(plan, NAMES, plan.plan.start_at)
    assert said["content"] == (
        "**하드 세렌 약속이 시작했어요**\n"
        "<t:1799152200:F> · <t:1799152200:R>\n"
        "지우 · 서준\n"
        "-# 지우 님이 올린 일정"
    )
    assert labels(said["view"]) == ["일정 추가"]


def test_cancelled():
    said = card.message(saved(1, 2, what=RACE), NAMES, NOW, cancelled=True)
    assert said["content"] == (
        "**길드 플래그 레이스가 취소됐어요**\n<t:1799152200:F>\n-# 지우 님이 올린 일정"
    )
    assert labels(said["view"]) == ["일정 추가"]


def test_no_promise_when_it_will_not_call():
    said = card.message(saved(1, reminded_at=NOW), NAMES, NOW)["content"]
    assert said.endswith("-# 지우 님이 올린 일정")
    assert "30분" in card.texts.PLAN_CALLS
    assert service.AHEAD == timedelta(minutes=30)


def test_someone_we_cannot_name_is_not_named():
    said = card.message(saved(1, 2, reminded_at=NOW), {2: "서준"}, NOW)["content"]
    assert said.split("\n")[2:] == ["서준"]


def test_names_do_not_become_markup():
    names = {1: "**@everyone** <@&5> [가](https://a.b)"}
    said = card.message(saved(1), names, NOW)["content"]
    who = said.split("\n")[2]
    assert "**" not in who.replace("\\*", "") and "@everyone" not in who
    assert "\\<" in who and "\\[" in who


def test_twenty_five_long_names_fit_in_one_message():
    """디스코드의 한도는 2,000자다. 별명은 32자까지이고 기호마다 역슬래시가 붙는다."""
    people = range(1, rules.MOST + 1)
    for name in ("가" * 32, "*" * 32):
        said = card.message(
            saved(*people, what=What(title="가" * 20)), dict.fromkeys(people, name), NOW
        )
        assert len(said["content"]) <= 2000


def test_a_picture_takes_the_place_of_the_names():
    said = card.message(saved(1, 2), NAMES, NOW, picture=(b"webp", "일정 카드"))
    assert "서준" not in said["content"]
    assert [file.description for file in said["attachments"]] == ["일정 카드"]


def test_the_nearest_plan_in_one_line():
    """스케줄러 홈과 정시 알림의 글. 카드에 자리가 없을 때 쓴다."""
    tonight = saved(1, day=NOW.date(), minute=24 * 60 + 30)
    race = saved(1, what=RACE, guild_id=None)
    assert card.coming([], NOW) == card.coming([race], NOW, today=True) == ""
    assert card.coming([race], NOW) == (
        "1/5 화 오후 9:30에 길드 플래그 레이스가 있어요"
    )
    plans = [tonight, race, race]
    assert card.coming(plans, NOW) == "오늘 밤 12:30에 하드 세렌 약속이 있어요 · 외 2개"
    assert card.coming(plans, NOW, today=True) == "밤 12:30에 하드 세렌 약속이 있어요"
    late = NOW + timedelta(hours=8, minutes=30)  # 자정이 지났다
    assert card.coming([tonight], late) == "오늘 밤 12:30에 하드 세렌 약속이 있어요"
    assert card.line(tonight, late).startswith("오늘 밤 12:30")


def test_a_title_cannot_become_markdown_in_that_line():
    odd = saved(1, what=What(title="1. 길드 (주간)"))
    assert "1\\. 길드 (주간)이(가) 있어요" in card.coming([odd], NOW)
    assert "1. 길드 (주간)" in card.line(odd, NOW, plain=True)


def test_a_line_about_my_plan():
    """첫째 화면과 스케줄러 홈(#414)에 적는 한 줄."""
    assert card.line(saved(1, 2, 3), NOW) == "1/5 화 오후 9:30 하드 세렌 · 3/6명"
    today = saved(1, day=NOW.date(), minute=24 * 60 + 30)
    assert card.line(today, NOW) == "오늘 밤 12:30 하드 세렌 · 1/6명"
    alone = saved(1, what=RACE, guild_id=None)
    assert card.line(alone, NOW) == "1/5 화 오후 9:30 길드 플래그 레이스 · 나만"


# ── 만들기 ──────────────────────────────────────────────────────────────────


def _menu(screen: dict, name: str):
    [menu] = [i for i in screen["view"].children if f":{name}" in (i.custom_id or "")]
    return menu


def _options(screen: dict, name: str) -> dict[str, str | None]:
    return {o.label: o.description for o in _menu(screen, name).options}


def _make(screen: dict):
    return _menu(screen, "make")


def test_the_first_screen():
    mine = [saved(1, 2, 3), saved(1, what=RACE, guild_id=None)]
    screen = builder.first(mine, NOW)
    assert screen["content"] == (
        "**일정 추가**\n"
        "1/5 화 오후 9:30 하드 세렌 · 3/6명\n"
        "1/5 화 오후 9:30 길드 플래그 레이스 · 나만"
    )
    options = _options(screen, "what")
    assert len(options) == 22 and list(options)[0] == "그 밖의 일정"
    assert options["검은 마법사"] == "월간"
    assert {"하드 매그너스", "카오스 벨룸", "카오스 파풀라투스"} <= options.keys()
    assert labels(screen["view"]) == ["닫기"]


def test_the_levels_of_the_picked_boss():
    screen = builder.first([], NOW, boss=BOSSES["seren"])
    assert list(_options(screen, "level")) == ["노멀", "하드", "익스트림"]
    picked = [o.label for o in _menu(screen, "what").options if o.default]
    assert picked == ["세렌"]


def test_the_days_say_which_week():
    days = _options(builder.second(Draft(SEREN), NOW), "day:")
    assert len(days) == 14
    assert list(days.items())[:7] == [
        ("오늘 1/2 토", "이번 주"),
        ("1/3 일", "이번 주"),
        ("1/4 월", "이번 주"),
        ("1/5 화", "이번 주"),
        ("1/6 수", "이번 주"),
        ("1/7 목", "다음 주 · 주간 보스가 초기화되는 날"),
        ("1/8 금", "다음 주"),
    ]
    assert days["1/14 목"] == "다다음 주 · 주간 보스가 초기화되는 날"


def test_the_monthly_boss_counts_months():
    at = datetime(2027, 1, 25, 12, tzinfo=KST)
    days = _options(builder.second(Draft(BLACK_MAGE), at), "day:")
    assert days["1/28 목"] == "이번 달"
    assert days["2/1 월"] == "다음 달 · 월간 보스가 초기화되는 날"
    last = Draft(BLACK_MAGE, date(2027, 1, 31))
    times = _options(builder.second(last, at), "time:")
    assert times["밤 12:00"] == "2/1 월요일 0시 · 다음 달 · 초기화 뒤"


def test_the_night_says_which_day_it_is():
    def nights(day: date | None) -> list[str]:
        times = _options(builder.second(Draft(SEREN, day), NOW), "time:")
        assert len(times) == 25 and times["오후 11:30"] is None
        return [times["밤 12:00"], times["밤 12:30"]]

    assert nights(None) == ["다음 날 0시", "다음 날 0시 30분"]
    assert nights(date(2027, 1, 5)) == ["1/6 수요일 0시", "1/6 수요일 0시 30분"]
    assert nights(date(2027, 1, 6)) == [
        "1/7 목요일 0시 · 다음 주 · 초기화 뒤",
        "1/7 목요일 0시 30분 · 다음 주 · 초기화 뒤",
    ]


def test_making_waits_for_a_time_that_has_not_passed():
    today = NOW.date()
    empty = builder.second(Draft(SEREN), NOW)
    past = builder.second(Draft(SEREN, today, 15 * 60), NOW)
    ready = builder.second(Draft(SEREN, today, 16 * 60), NOW)
    assert [_make(s).disabled for s in (empty, past, ready)] == [True, True, False]
    assert empty["content"] == "**하드 세렌 약속**\n날짜와 시각을 골라 주세요"
    assert past["content"].endswith("\n이미 지난 시각이에요")
    assert labels(ready["view"]) == ["매주 같은 때", "만들기", "처음으로"]


def test_every_week_is_a_switch():
    day = date(2027, 1, 5)
    off = builder.second(Draft(SEREN, day, 1290), NOW)
    on = builder.second(Draft(SEREN, day, 1290, weekly=True), NOW)
    assert labels(on["view"]) == ["매주 같은 때 켜짐", "만들기", "처음으로"]
    widths = [row_width(labels(screen["view"])) for screen in (off, on)]
    assert widths == [212, 236] and max(widths) <= LIMIT
    for screen, weekly in ((off, False), (on, True)):
        for name in ("day", "time", "make", "weekly"):
            code = _menu(screen, f"{name}:").custom_id.split(":", 3)[3]
            assert Draft.read(code).weekly is weekly


def test_a_monthly_boss_has_no_such_switch():
    screen = builder.second(Draft(BLACK_MAGE, date(2027, 1, 5), 1290), NOW)
    assert labels(screen["view"]) == ["만들기", "처음으로"]


@pytest.mark.parametrize("what", [SEREN, BLACK_MAGE, RACE])
def test_a_screen_left_open_for_weeks_still_opens(what):
    for ago in range(1, 70):
        draft = Draft(what, NOW.date() - timedelta(days=ago), 1440)
        screen = builder.second(draft, NOW + timedelta(hours=9))
        if ago > 1:
            assert _make(screen).disabled and "골라 주세요" in screen["content"]


def test_every_day_of_a_year_has_words():
    """한 주와 한 달의 말이 모자란 날이 없다."""
    for n in range(366):
        now = datetime(2027, 1, 1, 1, 30, tzinfo=KST) + timedelta(days=n)
        for what in (SEREN, BLACK_MAGE):
            for day in rules.days(now):
                builder.second(Draft(what, day, 1440), now)


def test_the_bot_dm_adds_a_place():
    """`올릴 곳` 은 #414 가 만든다. 고르기 전에는 만들 수 없다."""
    ready = Draft(SEREN, date(2027, 1, 5), 1290)
    place = builder.discord.ui.Select(
        custom_id="mm:plan:place", options=[builder.discord.SelectOption(label="가")]
    )
    assert _make(builder.second(ready, NOW, places=place)).disabled
    chosen = Draft(ready.what, ready.day, ready.minute, 5)
    assert not _make(builder.second(chosen, NOW, places=place)).disabled


# ── 일정 관리 ───────────────────────────────────────────────────────────────


def test_the_panel_starts_at_the_time_it_has():
    screen = builder.panel(saved(1, 2), NOW)
    assert screen["content"] == (
        "**하드 세렌 약속**\n"
        "<t:1799152200:F> · <t:1799152200:R>\n"
        "-# 시각은 3번 더 바꿀 수 있어요"
    )
    assert labels(screen["view"]) == ["시각 바꾸기", "일정 취소", "닫기"]
    assert _menu(screen, "move").disabled
    picked = builder.panel(saved(1, 2), NOW, (date(2027, 1, 6), 1290))
    assert not _menu(picked, "move").disabled


def test_changing_a_weekly_plan_says_what_follows():
    plan = saved(1, 2, weekly=True)
    assert (
        "-# 매주 화요일 · 바꾸면 다음 주에도 그때 잡아요"
        in (builder.panel(plan, NOW)["content"])
    )
    stuck = builder.panel(saved(1, weekly=True, moves=3), NOW)["content"]
    assert "-# 매주 화요일\n" in stuck
    asked = builder.ask_cancel(plan)["embed"].description
    assert "다음 주부터도 만들지 않아요" in asked
    assert "다음 주" not in builder.ask_cancel(saved(1))["embed"].description


def test_the_panel_without_moves_left_only_cancels():
    screen = builder.panel(saved(1, 2, moves=3), NOW)
    assert "더 바꿀 수 없어요" in screen["content"]
    assert labels(screen["view"]) == ["일정 취소", "닫기"]


def test_every_id_fits():
    long = Draft(What(title="가" * 20), date(2027, 1, 5), 1290, 2**63 - 1, True)
    screens = [builder.second(long, NOW), builder.first([], NOW)]
    screens += [builder.panel(saved(1, id=2**63 - 1), NOW)]
    screens += [card.message(saved(1, id=2**63 - 1), NAMES, NOW)]
    ids = [i.custom_id for s in screens for i in s["view"].children]
    assert max(map(len, ids)) <= 100


def test_where_the_link_goes():
    assert card.link(saved(1)).url == "https://discord.com/channels/1/5/9"
    assert (
        card.when(datetime(2027, 1, 5, 12, 30, tzinfo=UTC), "R") == "<t:1799152200:R>"
    )
