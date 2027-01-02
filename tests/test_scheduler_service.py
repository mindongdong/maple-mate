"""스케줄러 service 순수 로직 단위테스트 (DB·넥슨 불요 — 작업지시서 #3·#5, ADR-0013).

DB 함수(구독 토글·조회)·resolve_self 는 pg_insert/delete 통합 영역이라 제외(기존 방침).
여기서는 응답 파싱·카테고리 파생·필드 렌더·집계·클램프만 검증한다.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from maple_mate.scheduler.category_filter import (
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
)
from maple_mate.scheduler.service import (
    CAT_BINARY,
    CAT_COUNT,
    CAT_GUILD,
    CAT_QUEST,
    CYCLE_DAILY,
    CYCLE_MONTHLY,
    CYCLE_WEEKLY,
    BossItem,
    ContentItem,
    HomeRow,
    Homework,
    bosses_due,
    difficulty_ko,
    due_today,
    home_rows,
    parse_homework,
    strip_prefix,
    visible_remaining,
)

_NONE: frozenset[str] = frozenset()


def _sample() -> dict:
    """라이브 실측 필드 형태(type/quest_state/cycle·영문 난이도·[길드]프리픽스·max=0)를 모사."""
    return {
        "character_name": "내캐릭터",
        "world_name": "스카니아",
        "character_level": 285,
        "daily_contents": [
            {  # 회수형: contents max>1, 진행 중
                "content_name": "몬스터파크",
                "type": "contents",
                "registration_flag": "true",
                "now_count": 2,
                "max_count": 14,
            },
            {  # 퀘스트 미완료(0/100 은 무의미)
                "content_name": "[일일 퀘스트] 소멸의 여로 조사",
                "type": "quest",
                "registration_flag": "true",
                "now_count": 0,
                "max_count": 100,
                "quest_state": "1",
            },
            {  # 퀘스트 완료
                "content_name": "[일일 퀘스트] 리멘 조사",
                "type": "quest",
                "registration_flag": "true",
                "now_count": 0,
                "max_count": 100,
                "quest_state": "2",
            },
            {  # 퀘스트 기타(미해금) → 제외
                "content_name": "[일일 퀘스트] 탈라하트",
                "type": "quest",
                "registration_flag": "true",
                "now_count": 0,
                "max_count": 0,
                "quest_state": "0",
            },
            {  # 미등록 → 제외
                "content_name": "안 한 콘텐츠",
                "registration_flag": "false",
                "now_count": 0,
                "max_count": 3,
            },
        ],
        "weekly_contents": [
            {  # 길드 콘텐츠(점수제): [길드] 프리픽스 + max==0
                "content_name": "[길드] 지하 수로",
                "type": "contents",
                "registration_flag": "true",
                "now_count": 0,
                "max_count": 0,
            },
            {  # 완료미완료(보스성): contents max==1, 미완료
                "content_name": "에르다 스펙트럼",
                "type": "contents",
                "registration_flag": "true",
                "now_count": 0,
                "max_count": 1,
            },
            {  # 완료미완료(에픽던전): max==0 비길드 → now>0=완료
                "content_name": "에픽 던전 : 하이마운틴",
                "type": "contents",
                "registration_flag": "true",
                "now_count": 5,
                "max_count": 0,
            },
        ],
        "boss_contents": [
            {
                "content_name": "스우",
                "difficulty": "hard",
                "cycle": "bossWeekly",
                "list_order_no": 2,
                "registration_flag": "true",
                "complete_flag": "false",
            },
            {
                "content_name": "검은 마법사",
                "difficulty": "hard",
                "cycle": "bossMonthly",
                "list_order_no": 1,
                "registration_flag": "true",
                "complete_flag": "true",
            },
            {
                "content_name": "핑크빈",
                "difficulty": "chaos",
                "cycle": "bossDaily",
                "list_order_no": 3,
                "registration_flag": "true",
                "complete_flag": "false",
            },
            {  # 미등록 → 제외
                "content_name": "안 잡는 보스",
                "difficulty": "chaos",
                "cycle": "bossWeekly",
                "list_order_no": 4,
                "registration_flag": "false",
                "complete_flag": "false",
            },
        ],
        "weekly_boss_clear_count": 8,
        "weekly_boss_clear_limit_count": 12,
    }


# ── parse_homework: 필터 + 신규 필드 캡처 ────────────────────────────────────


def test_parse_filters_unregistered():
    hw = parse_homework(_sample())
    assert "안 한 콘텐츠" not in [c.name for c in hw.daily]
    assert "안 잡는 보스" not in [b.name for b in hw.boss]


def test_parse_captures_type_quest_state_cycle():
    hw = parse_homework(_sample())
    assert hw.daily[0].name == "몬스터파크" and hw.daily[0].category == CAT_COUNT
    quest = next(c for c in hw.daily if c.name.endswith("소멸의 여로 조사"))
    assert quest.type == "quest" and quest.quest_state == "1"
    pinkbean = next(b for b in hw.boss if b.name == "핑크빈")
    assert pinkbean.cycle == CYCLE_DAILY


def test_parse_boss_sorted_by_list_order_no():
    hw = parse_homework(_sample())
    assert [b.name for b in hw.boss] == ["검은 마법사", "스우", "핑크빈"]  # 1,2,3


def test_parse_weekly_boss_limit_captured():
    hw = parse_homework(_sample())
    assert hw.weekly_boss_clear_count == 8
    assert hw.weekly_boss_clear_limit == 12


def test_parse_empty_when_nothing_registered():
    data = {
        "character_name": "신규",
        "daily_contents": [{"content_name": "x", "registration_flag": "false"}],
        "weekly_contents": [],
        "boss_contents": None,  # 누락 방어
    }
    hw = parse_homework(data)
    assert hw.daily == [] and hw.weekly == [] and hw.boss == []
    assert hw.is_empty is True


def test_parse_tolerates_missing_fields():
    data = {"daily_contents": [{"content_name": "x", "registration_flag": "true"}]}
    c = parse_homework(data).daily[0]
    assert c.now_count == 0 and c.max_count == 0
    assert c.category == CAT_BINARY  # 비길드 max=0 → 완료/미완료
    assert c.done is False  # now=0


# ── 카테고리·완료 파생 ────────────────────────────────────────────────────────


def test_category_derivation():
    assert ContentItem("a", 2, 14).category == CAT_COUNT  # max>1
    assert ContentItem("a", 0, 1).category == CAT_BINARY  # max==1
    assert ContentItem("에픽 던전 : x", 5, 0).category == CAT_BINARY  # 비길드 max==0
    assert (
        ContentItem("[길드] 지하 수로", 0, 0).category == CAT_GUILD
    )  # [길드] 프리픽스
    quest = ContentItem("a", 0, 100, type="quest", quest_state="1")
    assert quest.category == CAT_QUEST


def test_done_by_category():
    assert ContentItem("a", 14, 14).done is True  # 회수 완료
    assert ContentItem("a", 2, 14).done is False
    assert ContentItem("a", 1, 1).done is True  # binary max1
    assert ContentItem("에픽 : x", 5, 0).done is True  # binary max0, now>0 → 완료
    assert ContentItem("에픽 : x", 0, 0).done is False  # now=0 → 미완료
    assert (
        ContentItem("[길드] 수로", 0, 0).done is False
    )  # 이번 주 점수가 없으면 남은 것
    assert ContentItem("[길드] 수로", 1, 0).done is True
    assert ContentItem("a", 0, 1, type="quest", quest_state="2").done is True
    assert ContentItem("a", 0, 1, type="quest", quest_state="1").done is False


def test_excluded_qs0_only():
    assert ContentItem("a", 0, 0, type="quest", quest_state="0").excluded is True
    assert ContentItem("a", 0, 1, type="quest", quest_state="1").excluded is False
    assert ContentItem("[길드] 수로", 0, 0).excluded is False  # 길드는 제외 아님


def test_remaining_total_counts_guild_but_not_qs0():
    done, total = parse_homework(_sample()).remaining_total
    # 집계: daily 몬파(F)·소멸(F)·리멘(T) + weekly 에르다(F)·에픽(T) = 5(완2) ; 보스 3(완1)
    # + 길드 지하수로(F). qs0 탈라하트 제외 → (3, 9)
    assert (done, total) == (3, 9)


# ── 작은 순수 헬퍼 ────────────────────────────────────────────────────────────


def test_difficulty_ko():
    assert difficulty_ko("hard") == "하드"
    assert difficulty_ko("chaos") == "카오스"
    assert difficulty_ko("normal") == "노멀"
    assert difficulty_ko("미상") == "미상"  # 미지정은 원문 유지


def test_strip_prefix_removes_leading_bracket():
    assert strip_prefix("[일일 퀘스트] 소멸의 여로") == "소멸의 여로"
    assert strip_prefix("[길드] 지하 수로") == "지하 수로"
    assert strip_prefix("무릉도장") == "무릉도장"  # 프리픽스 없으면 그대로


# ── 카테고리 필터 재집계(ADR-0014) ───────────────────────────────────────────


def test_visible_remaining_no_exclusion_matches_total():
    hw = parse_homework(_sample())
    assert visible_remaining(hw, frozenset()) == hw.remaining_total == (3, 9)


def test_visible_remaining_excludes_boss():
    # 보스 3(완1) 빠짐 → 콘텐츠 daily3(완1)+weekly2(완1)+길드1 = 6(완2).
    assert visible_remaining(parse_homework(_sample()), frozenset({BUCKET_BOSS})) == (
        2,
        6,
    )


def test_visible_remaining_excludes_daily():
    # 일일 3(완1 리멘) 빠짐 → weekly2(완1)+보스3(완1)+길드1 = 6(완2).
    assert visible_remaining(parse_homework(_sample()), frozenset({BUCKET_DAILY})) == (
        2,
        6,
    )


def test_visible_remaining_excludes_weekly():
    # 주간 2(완1 에픽) 빠짐 → daily3(완1)+보스3(완1)+길드1 = 7(완2).
    assert visible_remaining(parse_homework(_sample()), frozenset({BUCKET_WEEKLY})) == (
        2,
        7,
    )


def test_visible_remaining_excludes_guild():
    # 주간 목록에 있어도 길드 묶음이다. 주간을 꺼도 남고 길드를 끄면 빠진다.
    hw = parse_homework(_sample())
    assert visible_remaining(hw, frozenset({BUCKET_GUILD})) == (3, 8)


# ── 홈의 줄 (#181) ───────────────────────────────────────────────────────────


def _character(name: str, *, left=(0, 0, 0, 0), done=0) -> Homework:
    """left = 일일, 주간, 보스, 길드의 남은 수. done = 끝낸 일일의 수."""
    daily, weekly, boss, guild = left
    return Homework(
        name,
        "스카니아",
        285,
        [ContentItem("일일", 0, 1)] * daily + [ContentItem("끝냄", 1, 1)] * done,
        [ContentItem("주간", 0, 1)] * weekly
        + [ContentItem("[길드] 수로", 0, 0)] * guild,
        [BossItem("스우", "hard", False)] * boss,
        0,
        12,
    )


MONDAY = date(2026, 12, 28)


def _day(text: str) -> date:
    return date.fromisoformat(text)


@pytest.mark.parametrize(
    ("day", "weekly", "monthly"),
    [
        ("2026-12-28", False, False),  # 월
        ("2026-12-29", False, False),
        ("2026-12-30", True, False),  # 수요일. 31일인 달의 30일은 마지막 날이 아니다
        ("2026-12-31", False, True),  # 목요일 0시에 초기화된 뒤. 해가 바뀌는 말일
        ("2027-01-01", False, False),
        ("2027-01-06", True, False),
        ("2027-01-07", False, False),
        ("2027-01-30", False, False),
        ("2027-01-31", False, True),
        ("2027-02-28", False, True),  # 평년
        ("2028-02-28", False, False),  # 윤년
        ("2028-02-29", False, True),
        ("2027-03-31", True, True),  # 말일인 수요일
        ("2027-04-30", False, True),  # 30일인 달
    ],
)
def test_what_is_due_today(day, weekly, monthly):
    """내일 0시에 초기화되면 오늘까지다. 초기화 요일을 모르는 것은 어느 날도 아니다."""
    content = ContentItem("이름", 0, 1)
    due = {
        "일일": due_today(BUCKET_DAILY, content, _day(day)),
        "주간": due_today(BUCKET_WEEKLY, content, _day(day)),
        "길드": due_today(BUCKET_GUILD, content, _day(day)),
    }
    for cycle in (CYCLE_DAILY, CYCLE_WEEKLY, CYCLE_MONTHLY, "bossSeason", ""):
        boss = BossItem("이름", "hard", False, cycle)
        due[cycle] = due_today(BUCKET_BOSS, boss, _day(day))
    assert due == {
        "일일": True,
        "주간": False,
        "길드": False,
        CYCLE_DAILY: True,
        CYCLE_WEEKLY: weekly,
        CYCLE_MONTHLY: monthly,
        "bossSeason": False,
        "": False,
    }


def _bosses_only(world: str) -> Homework:
    """일일 하나를 끝냈고 주간 보스와 월간 보스가 하나씩 남았다."""
    flag = {"registration_flag": "true"}
    boss = {"content_name": "보스", "complete_flag": "false", **flag}
    return parse_homework(
        {
            "character_name": "서준",
            "world_name": world,
            "daily_contents": [
                {"content_name": "몬스터파크", "now_count": 1, "max_count": 1, **flag}
            ],
            "boss_contents": [
                {**boss, "cycle": "bossWeekly"},
                {**boss, "cycle": "bossMonthly"},
            ],
        }
    )


@pytest.mark.parametrize("world", ["스카니아", "챌린저스4"])
@pytest.mark.parametrize(
    ("day", "today", "later"),
    [
        ("2026-12-28", 0, 2),
        ("2026-12-30", 1, 1),  # 수요일
        ("2026-12-31", 1, 1),  # 목요일이고 말일
        ("2027-01-01", 0, 2),
        ("2027-03-31", 2, 0),  # 수요일이고 말일
    ],
)
def test_bosses_are_counted_today_only_on_their_last_day(world, day, today, later):
    """챌린저스 월드도 초기화가 같다."""
    [row] = home_rows([("o1", _bosses_only(world))], _NONE, _day(day))
    assert (row.today, row.later, row.left, row.done) == (today, later, 2, 1)


def _bosses(*cycles: str, done: bool = False) -> Homework:
    bosses = [BossItem("스우", "hard", done, cycle) for cycle in cycles]
    return replace(_character("핑크빈", left=(2, 1, 0, 1)), boss=bosses)


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        ("2026-12-29", (0, 0)),  # 화요일
        ("2026-12-30", (3, 0)),  # 수요일
        ("2026-12-31", (0, 1)),  # 목요일이고 말일
        ("2027-01-01", (0, 0)),
        ("2027-03-31", (3, 1)),  # 수요일이고 말일
    ],
)
def test_bosses_due_counts_every_character_on_the_last_day(day, expected):
    """매일 초기화되는 일간 보스와 주기를 모르는 보스는 세지 않는다."""
    given = [
        _bosses(CYCLE_WEEKLY, CYCLE_WEEKLY, CYCLE_DAILY, "bossSeason"),
        _bosses(CYCLE_WEEKLY, CYCLE_MONTHLY),
        _character("보스 없음", left=(1, 1, 0, 1)),
    ]
    assert bosses_due(given, _NONE, _day(day)) == expected


def test_bosses_due_leaves_out_what_is_done_or_hidden():
    both, day = (CYCLE_WEEKLY, CYCLE_MONTHLY), _day("2027-03-31")
    assert bosses_due([_bosses(*both, done=True)], _NONE, day) == (0, 0)
    assert bosses_due([_bosses(*both)], frozenset({BUCKET_BOSS}), day) == (0, 0)
    assert bosses_due([_bosses(*both)], frozenset({BUCKET_DAILY}), day) == (1, 1)


def test_home_row_counts_today_and_the_rest_apart():
    given = [("o1", _character("핑크빈", left=(3, 2, 3, 0), done=9))]
    [row] = home_rows(given, _NONE, MONDAY)
    assert row == HomeRow("o1", "핑크빈", today=3, later=5, done=9)


def test_home_row_counts_guild_until_it_has_a_score():
    given = [("o1", _character("핑크빈", left=(0, 0, 0, 1)))]
    [row] = home_rows(given, _NONE, MONDAY)
    assert (row.today, row.later, row.done) == (0, 1, 0)
    scored = replace(_character("핑크빈"), weekly=[ContentItem("[길드] 수로", 1, 0)])
    [row] = home_rows([("o1", scored)], _NONE, MONDAY)
    assert (row.left, row.done) == (0, 1)


def test_home_rows_put_the_most_due_today_first():
    """오늘 것, 그 밖의 것이 많은 순서. 다 같으면 받은 순서(레벨이 높은 순)다."""
    given = [
        ("끝냄", _character("끝냄", done=5)),
        ("주간만", _character("주간만", left=(0, 9, 0, 0))),
        ("둘", _character("둘", left=(2, 1, 0, 0))),
        ("셋", _character("셋", left=(3, 0, 0, 0))),
        ("둘과 셋", _character("둘과 셋", left=(2, 0, 3, 0))),
        ("또 둘", _character("또 둘", left=(2, 0, 0, 1))),
    ]
    names = [row.name for row in home_rows(given, _NONE, MONDAY)]
    assert names == ["셋", "둘과 셋", "둘", "또 둘", "주간만", "끝냄"]


def test_home_rows_drop_characters_without_anything():
    unavailable_quest = ContentItem("탈라하트", 0, 0, type="quest", quest_state="0")
    given = [
        ("빈", _character("빈")),
        ("못 하는 퀘스트만", replace(_character("x"), daily=[unavailable_quest])),
        ("길드만", _character("길드만", left=(0, 0, 0, 1))),
        ("보임", _character("보임", left=(1, 0, 0, 2), done=1)),
    ]
    [row] = home_rows(given, frozenset({BUCKET_GUILD}), MONDAY)
    assert (row.name, row.left, row.done) == ("보임", 1, 1)
