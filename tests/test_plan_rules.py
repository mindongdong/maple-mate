"""일정의 규칙 — 보스 목록, 제목, 날짜와 시각 (#413)."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from maple_mate.news.game_achievements import ACHIEVEMENTS
from maple_mate.nexon.client import KST
from maple_mate.plan import builder, rules
from maple_mate.plan.rules import BOSSES, Draft, What

NOON = datetime(2027, 1, 2, 12, 0, tzinfo=KST)  # 토요일


# ── 보스 목록 ───────────────────────────────────────────────────────────────


def test_every_boss_in_the_achievements_can_be_planned():
    """`같이 노릴 업적` 에서 넘겨받을 때 이름이 맞아야 한다(#312)."""
    names = {
        What(boss, level).name for boss in BOSSES.values() for level in boss.levels
    }
    first_kills = {item.what for item in ACHIEVEMENTS if item.how == "첫 격파"}
    assert first_kills and first_kills <= names


def test_the_list_fits_in_a_menu_with_something_else():
    assert len(BOSSES) == 21
    assert all(1 <= len(boss.levels) <= 4 for boss in BOSSES.values())


def test_the_party_sizes_and_the_monthly_boss():
    small = {boss.name for boss in BOSSES.values() if boss.party == 3}
    assert small == {"림보", "발드릭스"}
    assert {boss.party for boss in BOSSES.values()} == {3, 6}
    assert [b.name for b in BOSSES.values() if b.monthly] == ["검은 마법사"]


@pytest.mark.parametrize(
    "toml",
    [
        '[[boss]]\nkey = "a:b"\nname = "가"\nlevels = ["hard"]',
        '[[boss]]\nkey = "a"\nname = "가"\nlevels = ["god"]',
        '[[boss]]\nkey = "a"\nname = "가"\nlevels = []',
        '[[boss]]\nkey = "a"\nname = "가"\nlevels = ["hard"]\n' * 2,
    ],
)
def test_a_broken_list_stops_the_bot(tmp_path, toml):
    path = tmp_path / "bosses.toml"
    path.write_text(toml, encoding="utf-8")
    with pytest.raises((ValueError, KeyError)):
        rules.load(path)


# ── 제목 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("typed", "title"),
    [
        ("길드 플래그 레이스", "길드 플래그 레이스"),
        ("  길드   플래그\t레이스 ", "길드 플래그 레이스"),
        ("첫 줄\n둘째 줄\r\n셋째", "첫 줄 둘째 줄 셋째"),
        ("첫 줄\u2028둘째\u2029셋째\x85넷째", "첫 줄 둘째 셋째 넷째"),
        ("**굵게** _기울임_ ~~줄~~ `코드`", "굵게 기울임 줄 코드"),
        ("# 제목 > 인용 ||가림||", "제목 인용 가림"),
        ("@everyone 모여요", "everyone 모여요"),
        ("<@123> <#4> <@&5>", "123 4 &5"),
        ("[여기](https://a.b/c)", "여기(httpsa.bc)"),
        ("discord.gg/abcd", "discord.ggabcd"),
        ("보스 🎉 가요 👨‍👩‍👧", "보스 가요"),
        ("보스\u200b파\u200d티\ufeff\u2060", "보스파티"),  # 폭 없는 글자
        ("\u202e거꾸로\u202c \u2066a\u2069", "거꾸로 a"),  # 방향 바꾸기
        ("보스\u3164\u115f\u1160\uffa0파티", "보스파티"),  # 보이지 않는 한글
        ("ㅋㅋㅋ 가즈아", "ㅋㅋㅋ 가즈아"),
        ("\u1112\u1161\u11ab\u1100\u1173\u11af", "한글"),  # 나뉘어 온 자모
        ("\u1112\u1112\u1161", "하"),  # 짝이 없는 자모
        ("파" + "\u0301" * 500 + "티", "파티"),
        ("Ａ＠ａ", ""),  # 전각
        ("٣ ３ 3", "3"),  # 다른 나라의 숫자
        ("漢字 かな é", ""),
        ("가" * 40, "가" * 20),
        ("가" * 19 + " 나", "가" * 19),
        ("끝! 어때, 1+1&50%-(끝)·.", "끝! 어때, 1+1&50%-(끝)·."),
        ("", ""),
        (" \u200b ", ""),
        ("...", ""),
        ("- ( )", ""),
    ],
)
def test_only_the_allowed_letters_stay(typed, title):
    assert rules.clean_title(typed) == title
    assert rules.clean_title(title) == title
    assert len(title) <= rules.TITLE_MAX


def test_any_letter_at_all_leaves_only_what_we_allow():
    """유니코드의 모든 글자를 하나씩 넣어 본다."""
    allowed = set(" .,!?+&%-·()") | {chr(c) for c in range(0xAC00, 0xD7A4)}
    allowed |= {chr(c) for c in range(0x3131, 0x3164)} | set("0123456789")
    allowed |= {chr(c) for c in (*range(65, 91), *range(97, 123))}
    left = set()
    for code in range(0x110000):
        left |= set(rules.clean_title(f"a{chr(code)}a"))
    assert left == allowed


# ── 무엇 ────────────────────────────────────────────────────────────────────


def test_what_reads_back_what_it_wrote():
    whats = [What(b, level) for b in BOSSES.values() for level in b.levels]
    whats += [What(title="가" * 20), What(title="1.5배 b.seren.hard")]
    for what in whats:
        assert What.read(what.code) == what
        assert ":" not in what.code


@pytest.mark.parametrize(
    "code",
    [
        *("", "b", "b.seren", "b.seren.easy", "b.nobody.hard", "b.seren.hard.x"),
        *("o", "o.", "o. ", "o.@everyone", "o." + "가" * 21, "x.seren.hard"),
        *("o.가  나", "o.가\n나", "o.가\u200b"),
    ],
)
def test_a_forged_what_is_nothing(code):
    assert What.read(code) is None


def test_the_words():
    seren = What(BOSSES["seren"], "hard")
    assert (seren.name, seren.label) == ("하드 세렌", "하드 세렌 약속")
    guild = What(title="길드 플래그 레이스")
    assert guild.name == guild.label == "길드 플래그 레이스"
    assert (seren.capacity, guild.capacity) == (6, None)
    assert What(BOSSES["limbo"], "hard").capacity == 3


# ── 날짜와 시각 ─────────────────────────────────────────────────────────────


def test_fourteen_days_from_today():
    days = rules.days(NOON)
    assert days[0] == date(2027, 1, 2) and days[-1] == date(2027, 1, 15)
    assert len(days) == 14


def test_until_two_the_night_before_can_be_picked():
    """밤 12시 반은 앞날의 밤이다. 밤 12시 10분에 `밤 1:00` 을 잡을 수 있어야 한다."""
    days = rules.days(datetime(2027, 1, 3, 0, 10, tzinfo=KST))
    assert days[0] == date(2027, 1, 2) and len(days) == 15
    assert rules.days(datetime(2027, 1, 3, 2, 0, tzinfo=KST))[0] == date(2027, 1, 3)


def test_twenty_five_times():
    assert len(rules.TIMES) == 25
    said = [rules.time_text(minute) for minute in rules.TIMES]
    assert said[:3] == ["오전 10:00", "오전 11:00", "오후 12:00"]
    assert said[7:10] == ["오후 5:00", "오후 6:00", "오후 6:30"]
    assert said[-6:] == [
        *("오후 11:30", "밤 12:00", "밤 12:30", "밤 1:00", "밤 1:30", "밤 2:00"),
    ]


def test_after_midnight_is_the_night_of_the_day():
    at = rules.start_at(date(2027, 1, 6), 24 * 60 + 30)
    assert at == datetime(2027, 1, 7, 0, 30, tzinfo=KST)


def test_every_day_and_time_splits_back():
    for day in rules.days(NOON):
        for minute in rules.TIMES:
            assert rules.split(rules.start_at(day, minute)) == (day, minute)


def test_the_week_starts_on_thursday():
    today = date(2027, 1, 2)
    weeks = [rules.weeks_from(today + timedelta(d), today) for d in range(-3, 14)]
    assert weeks == [-1] + [0] * 7 + [1] * 7 + [2] * 2
    assert [rules.months_from(date(2027, m, 1), today) for m in (1, 2)] == [0, 1]
    assert rules.months_from(date(2026, 12, 31), today) == -1


# ── 만드는 중인 일정 ────────────────────────────────────────────────────────


def test_a_draft_reads_back_and_fits_in_an_id():
    longest = What(title="가" * 20)
    for what in (longest, What(BOSSES["guardian-angel-slime"], "normal")):
        for draft in (
            Draft(what),
            Draft(what, date(2027, 1, 9)),
            Draft(what, None, 1290),
            Draft(what, date(2027, 1, 9), 1560, 2**63 - 1),
            Draft(what, date(2027, 1, 9), 1560, 2**63 - 1, True),
            Draft(what, date(2027, 1, 9), 1560, 2**64 - 1, True),
        ):
            assert Draft.read(draft.code) == draft
            assert len(f"mm:plan:weekly:{draft.code}") <= 100


@pytest.mark.parametrize(
    "code",
    [
        *("", "b.seren.hard", "b.seren.hard:-:-", "b.seren.hard:-:-:-:-"),
        *("b.seren.hard:20271301:-:-", "b.seren.hard:2027019:-:-"),
        *("b.seren.hard:-:1291:-", "b.seren.hard:-:9999:-", "b.seren.hard:-:-5:-"),
        *("b.seren.hard:-:-:x", "b.seren.hard:-:٣:-", "b.seren.hard:-:-:" + "9" * 30),
        *("b.nobody.hard:-:-:-", "b.seren.hard:-:-:-:x", "b.seren.hard:-:-:-:w:w"),
    ],
)
def test_a_forged_draft_is_nothing(code):
    assert Draft.read(code) is None


_IDS = [10**17 + 1, 10**18 - 1, 10**18, 1200000000000000500, 2**63 - 1]


@pytest.mark.parametrize("number", [0, *_IDS, 10**19, 2**64 - 1])
def test_a_channel_of_any_length_is_read(number):
    """디스코드의 ID 는 지금 19자리이고 20자리까지 자란다."""
    assert rules.read_place(str(number)) == number
    draft = Draft.read(f"b.seren.hard:20270109:1290:{number}")
    assert draft.place == number and Draft.read(draft.code) == draft


@pytest.mark.parametrize("text", ["", "-", "-1", "x", "1e5", " 1", "٣", "9" * 21])
def test_what_is_not_a_channel(text):
    assert rules.read_place(text) is None


@pytest.mark.parametrize("number", [1, *_IDS])
def test_the_number_of_a_plan_is_read(number):
    assert builder.read_id(str(number)) == number
    assert builder.read_move(f"{number}:-:1290") == (number, None, 1290)


@pytest.mark.parametrize("text", ["", "x", "-1", "٣", str(2**63), str(2**64 - 1)])
def test_a_number_the_db_cannot_hold_is_not_a_plan(text):
    assert builder.read_id(text) is None
    assert builder.read_move(f"{text}:-:1290") is None


def test_a_monthly_boss_is_never_weekly():
    """버튼의 값을 지어내도 매주가 되지 않는다."""
    assert not Draft.read("b.black-mage.hard:20270109:1290:-:w").weekly
    assert Draft.read("b.seren.hard:20270109:1290:-:w").weekly


def test_when_a_draft_can_be_made():
    what = What(BOSSES["seren"], "hard")
    today = date(2027, 1, 2)
    assert not Draft(what).ready(NOON) and not Draft(what, today).ready(NOON)
    assert Draft(what, today, 13 * 60).ready(NOON)
    assert not Draft(what, today, 12 * 60).ready(NOON)  # 지금
    assert not Draft(what, today, 11 * 60).ready(NOON)
    assert Draft(what, date(2027, 1, 15), 26 * 60).ready(NOON)
    assert not Draft(what, date(2027, 1, 16), 13 * 60).ready(NOON)
    assert Draft(what, today, 11 * 60).past(NOON)
    assert not Draft(what, today).past(NOON)
