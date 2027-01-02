"""정시 스케줄러 알림 (#183) — 누구에게 무엇을 몇 번 보내는지. 넥슨·디스코드·DB 는 가짜다.

실제 Postgres 에서 겹치거나 다시 돈 잡은 `tests/db/test_scheduler_alert.py` 가 본다.
"""

# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

import logging
from datetime import datetime
from types import SimpleNamespace

import pytest

from maple_mate.bot import texts
from maple_mate.nexon.client import KST
from maple_mate.notification import service as notification
from maple_mate.scheduler import broadcast, fetch, home
from maple_mate.scheduler.category_filter import BUCKET_BOSS, BUCKET_GUILD
from maple_mate.scheduler.service import Subscription

from .test_key_notice import Bot
from .test_scheduler_fetch import error
from .test_scheduler_home import (  # noqa: F401
    ME,
    PLAN,
    RACE,
    REFRESH,
    RETRY,
    SETTINGS,
    TONIGHT,
    WEDNESDAY,
    _changed,
    _items,
    _picture,
    _state,
    _states,
    _words,
    bot,
    mine,
    press,
)

FRIEND = ME + 1
AS_OF = "-# 2026-12-28 21:00 기준 · NEXON Open API"
MIDNIGHT = int(datetime(2026, 12, 29, tzinfo=KST).timestamp())


def _left(count: int) -> list[str]:
    """오늘 것이 남은 날의 글. 다음 0시까지 남은 시간은 디스코드가 바꿔 보여 준다."""
    said = f"오늘 스케줄러가 {count}개 남았어요"
    return [said, f"-# 일일 초기화 <t:{MIDNIGHT}:R>"]


def _said(sent: dict, sent_on: int = 28) -> list[str]:
    """기준 시각을 뺀 글."""
    lines = sent["content"].split("\n")
    if "embed" not in sent:
        assert lines.pop() == AS_OF.replace("28", str(sent_on))
    return lines


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 28, 21, tzinfo=KST)


@pytest.fixture
def job(mine, monkeypatch):
    """job() 이 21시의 잡을 한 번 돌리고, 그때까지 나간 DM 을 돌려준다. job.due 가 그 시각의 구독자다."""

    async def has_personal_key(session_factory, user_id):
        return not mine.invalid

    async def forget_alerted(session_factory, now):
        run.alerted.clear()

    async def subscriptions_at_hour(session_factory, hour):
        assert hour == 21
        return [Subscription(user, hour) for user in run.due]

    async def mark_alerted(session_factory, user_id, now):
        new = user_id not in run.alerted
        run.alerted.append(user_id)
        return new and user_id not in run.turned_off

    async def run() -> list[tuple[int, dict]]:
        await broadcast.run_scheduler_reminder_job(run.bot, run.deps)
        return run.bot.dms

    async def was_apart(session_factory, user_id):
        raise AssertionError("도착할 알림에 못 보냈다고 적지 않는다")

    async def written(session_factory, user_id):
        pass  # 무엇을 적는지는 test_dm_block 이 본다

    for name in ("mark_apart", "clear_apart", "block_dm"):
        monkeypatch.setattr(notification, name, written)
    monkeypatch.setattr(notification, "was_apart", was_apart)
    run.bot, run.due, run.alerted, run.turned_off = Bot(), [ME], [], ()
    run.deps = SimpleNamespace(
        session_factory=None,
        nexon=mine.nexon,
        cipher=SimpleNamespace(decrypt=lambda encrypted: "개인 키"),
        config=SimpleNamespace(card_motion=True),
    )
    monkeypatch.setattr(broadcast, "datetime", Clock)
    monkeypatch.setattr(home, "has_personal_key", has_personal_key)
    for fake in (forget_alerted, subscriptions_at_hour, mark_alerted):
        monkeypatch.setattr(broadcast.service, fake.__name__, fake)
    return run


# ── 보내는 것 ───────────────────────────────────────────────────────────────


async def test_one_dm_that_looks_like_the_home(mine, job, press):
    [(user_id, sent)] = await job()
    assert user_id == ME
    assert sent["content"].split("\n") == [*_left(5), AS_OF]
    assert _picture(sent) == ("scheduler.webp", 1)
    words = _words(mine)
    assert {"5개 남음", "주간·월간 9개"} <= set(words)
    menu, buttons = _items(sent)
    assert buttons == [REFRESH, SETTINGS, PLAN]  # 켠 사람이라 `알림 켜기` 는 없다

    opened = _changed(await press())
    assert _items(opened) == (menu, buttons) and _words(mine) == words
    assert (opened["content"], opened["embed"]) == (AS_OF, None)


@pytest.mark.parametrize("count", [1, 25, 30])
async def test_any_number_of_characters_is_one_dm(mine, job, count):
    mine.characters = [(f"o{i}", f"이름{i}") for i in range(count)]
    for ocid, name in mine.characters:
        mine.nexon.answers[ocid] = _state(name, daily=1)
    [(_, sent)] = await job()
    assert _said(sent) == _left(min(count, 25))


async def test_all_done_is_one_dm(mine, job):
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), _state("끝", done=3))
    [(_, sent)] = await job()
    assert _said(sent) == ["오늘 스케줄러를 다 끝냈어요"]
    assert "다 끝냈어요" in _words(mine)
    assert _picture(sent) == ("scheduler.webp", 13)
    assert _items(sent) == (None, [REFRESH, SETTINGS, PLAN])


async def test_only_the_week_left_is_one_dm_too(mine, job):
    """오늘 것을 끝낸 날에도 보낸다. 오지 않는 날이 생기면 고장과 구별되지 않는다."""
    left = _state("부캐", weekly=1, boss=2, done=1)
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), left)
    [(_, sent)] = await job()
    said = "오늘 스케줄러는 끝냈어요. 주간·월간은 9개 남았어요"
    assert _said(sent) == [said]
    assert "오늘은 끝" in _words(mine)


async def test_a_wednesday_counts_the_weekly_bosses(mine, job):
    mine.at = WEDNESDAY
    [(_, sent)] = await job()
    left, reset = _left(11)
    due = "주간 보스 6개는 오늘 자정에 초기화돼요"
    assert _said(sent, 30) == [left, due, reset]


@pytest.mark.parametrize(
    ("day", "due"),
    [
        ("2026-12-29", None),
        ("2026-12-30", "주간 보스 3개는 오늘 자정에 초기화돼요"),
        ("2026-12-31", "월간 보스 1개는 오늘 자정에 초기화돼요"),
        ("2027-03-31", "주간 보스 3개와 월간 보스 1개는 오늘 자정에 초기화돼요"),
    ],
    ids=["다른 요일", "수요일", "말일", "말일인 수요일"],
)
async def test_bosses_that_reset_tonight_are_one_more_line(mine, job, day, due):
    """모든 캐릭터의 합이다. 카드는 홈과 같고 글만 한 줄 는다 (#189)."""
    mine.at = datetime.fromisoformat(f"{day}T21:00+09:00").astimezone(KST)
    mine.nexon.answers = {
        "bean": _state("핑크빈", daily=1, boss=2),
        "star": _state("별사탕", boss=1),
        "snail": _state("초록달팽이", boss=1, cycle="bossMonthly"),
    }
    [(_, sent)] = await job()
    *said, as_of = sent["content"].split("\n")
    assert as_of == f"-# {day} 21:00 기준 · NEXON Open API"
    assert said[1:-1] == ([due] if due else [])
    assert len(said) <= 3 and _items(sent)[1] == [REFRESH, SETTINGS, PLAN]


@pytest.mark.parametrize("count", [1, 25])
async def test_the_boss_line_is_one_for_any_number_of_characters(mine, job, count):
    mine.at = WEDNESDAY
    mine.characters = [(f"o{i}", f"이름{i}") for i in range(count)]
    for ocid, name in mine.characters:
        mine.nexon.answers[ocid] = _state(name, boss=1)
    [(_, sent)] = await job()
    left, reset = _left(count)
    due = f"주간 보스 {count}개는 오늘 자정에 초기화돼요"
    assert _said(sent, 30) == [left, due, reset]


@pytest.mark.parametrize("hide", [True, False], ids=["보스를 숨김", "보스가 없음"])
async def test_without_bosses_to_show_there_is_no_boss_line(mine, job, hide):
    mine.at = WEDNESDAY
    left = _state("핑크빈", daily=2, boss=3 if hide else 0)
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), left)
    if hide:
        mine.subscription = Subscription(ME, 21, frozenset({BUCKET_BOSS}))
    [(_, sent)] = await job()
    assert "자정" not in sent["content"] and sent["content"].startswith(_left(6)[0])


async def test_the_boss_line_goes_away_when_the_message_changes(mine, job, press):
    """홈에는 적지 않는다. 카드의 `오늘까지` 에 이미 들어 있다."""
    mine.at = WEDNESDAY
    await job()
    changed = _changed(await press("mm:sch:refresh"))
    assert changed["content"] == AS_OF.replace("28", "30")


async def test_the_line_above_goes_away_when_the_message_changes(mine, job, press):
    """`5개 남았어요` 가 새로 받은 수 위에 남지 않게 한다."""
    [(_, sent)] = await job()
    assert _said(sent) == _left(5)
    assert _changed(await press("mm:sch:refresh"))["content"] == AS_OF


async def test_hidden_buckets_are_out_of_the_alert_too(mine, job):
    mine.nexon.answers["bean"] = _state("핑크빈", daily=2, guild=(0,))
    mine.nexon.answers["star"] = _state("별사탕", guild=(0, 0))
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}))
    [(_, sent)] = await job()
    assert _said(sent) == _left(2)
    assert sent["embed"].description == "길드 숨김"


async def test_only_hidden_ones_left_is_done(mine, job):
    mine.characters = [("bean", "핑크빈")]
    mine.nexon.answers["bean"] = _state("핑크빈", boss=2, done=1)
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_BOSS}))
    [(_, sent)] = await job()
    assert _said(sent) == ["오늘 스케줄러를 다 끝냈어요"]


async def test_some_failures_leave_the_rest(mine, job):
    mine.nexon.answers["star"] = error("OPENAPI00011")
    [(_, sent)] = await job()
    assert _said(sent) == _left(3)


# ── 보내지 않는 것 ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    [
        _state("빈"),
        _state("길드만", guild=(0,)),
        error("OPENAPI00003"),
        error("OPENAPI00004"),
    ],
    ids=["등록 없음", "끈 묶음뿐", "00003", "00004"],
)
async def test_nothing_to_show_sends_nothing(mine, job, answer):
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), answer)
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}))
    assert await job() == []
    assert job.alerted == []  # 보내지 않았으니 오늘 다른 시각에 받을 수 있다


@pytest.mark.parametrize("known", [True, False])
async def test_an_outage_is_told_once_instead(mine, job, known):
    """오늘 받은 값이 있으면 그 카드, 없으면 오류 (#186). 글은 붙이지 않는다. 보스 마감인 날도 같다."""
    mine.at = WEDNESDAY
    if known:
        await fetch.load(job.deps, ME)
    mine.nexon.answers = dict.fromkeys(("bean", "star", "snail"), error("OPENAPI00011"))
    [(_, sent)] = await job()
    assert "content" not in sent and ("file" in sent) is known
    assert sent["embed"].description == (
        texts.SCHEDULER_MAINTENANCE if known else texts.SCHEDULER_UNAVAILABLE
    )
    assert _items(sent) == (None, [RETRY, SETTINGS, PLAN])
    assert job.alerted == [ME]


async def test_without_characters_sends_nothing(mine, job):
    mine.characters = []
    assert await job() == [] and mine.nexon.calls == []


async def test_a_key_that_dies_on_the_way_sends_nothing(mine, job):
    mine.nexon.answers["star"] = error("OPENAPI00005")
    assert await job() == []


async def test_nobody_at_this_hour_asks_nexon_nothing(mine, job):
    job.due = []
    assert await job() == [] and mine.nexon.calls == []


async def test_turned_off_while_waiting_sends_nothing(mine, job):
    job.due, job.turned_off = [ME, FRIEND], (ME,)
    assert [user for user, _ in await job()] == [FRIEND]


# ── 한 번만, 한 사람씩 ──────────────────────────────────────────────────────


async def test_everyone_gets_one(mine, job):
    job.due = [ME, FRIEND]
    assert [user for user, _ in await job()] == [ME, FRIEND]


async def test_a_blocked_dm_is_tried_once_and_the_next_goes_on(mine, job):
    job.due, job.bot = [ME, FRIEND], Bot(ME)
    assert [user for user, _ in await job()] == [FRIEND]
    assert job.alerted == [ME, FRIEND]  # 막힌 사람도 오늘은 다시 두드리지 않는다


async def test_the_alert_never_says_it_could_not_come(mine, job):
    """앞의 알림은 못 갔고 이번 것은 간다. 표시는 보낸 뒤에 지운다 (#283)."""
    mine.apart, mine.guilds = True, []
    job.bot.guilds = []
    [(_, sent)] = await job()
    assert "embed" not in sent and _items(sent)[1] == [REFRESH, SETTINGS, PLAN]


async def test_trouble_with_one_does_not_stop_the_next(mine, job, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    job.due, drawn = [ME, FRIEND], home.home

    async def broken(deps, user_id, **kwargs):
        if user_id == ME:
            raise RuntimeError("개인 키")
        return await drawn(deps, user_id, **kwargs)

    monkeypatch.setattr(broadcast.home, "home", broken)
    assert [user for user, _ in await job()] == [FRIEND]
    assert "RuntimeError" in caplog.text and "개인 키" not in caplog.text


async def test_the_values_are_fresh_and_then_reused(mine, job, press):
    await press()
    assert _states(mine) == 3
    await job()
    assert _states(mine) == 6  # 방금 받은 값이 있어도 정각에 다시 받는다
    _changed(await press("mm:sch:char", value="bean"))
    assert _states(mine) == 6


async def test_homework_is_not_said(mine, job):
    [(_, sent)] = await job()
    said = [sent["content"], *_words(mine)]
    said += [str(item.to_component_dict()) for item in sent["view"].children]
    assert not any("숙제" in text for text in said)


# ── 오늘 일정 (#414) ────────────────────────────────────────────────────────

_TODAY = "오후 10:30에 하드 세렌 약속이 있어요"


@pytest.mark.parametrize(
    ("plans", "line"),
    [
        ([TONIGHT], _TODAY),
        ([TONIGHT, TONIGHT, RACE], f"{_TODAY} · 외 1개"),  # 오늘 것만 센다
        ([RACE], None),
    ],
)
async def test_todays_plan_is_one_more_line(mine, job, plans, line):
    mine.plans = plans
    [(_, sent)] = await job()
    left, reset = _left(5)
    assert _said(sent) == [left, *([line] if line else []), reset]
    assert "일정" in _words(mine)


async def test_the_line_is_not_said_twice(mine, job):
    """카드에 일정 자리가 없는 날은 홈에 같은 줄이 있다. 오늘 것이 없으면 홈의 줄이 남는다."""
    mine.characters = [("snail", "초록달팽이")]
    mine.plans, done = [TONIGHT, RACE], "오늘 스케줄러를 다 끝냈어요"
    [(_, sent)] = await job()
    assert sent["content"].split("\n") == [done, _TODAY, AS_OF]
    mine.plans = [RACE]
    _, (_, sent) = await job()
    line = "1/2 토 오후 9:30에 길드 플래그 레이스가 있어요"
    assert sent["content"].split("\n") == [done, AS_OF, line]


async def test_a_plan_alone_does_not_send_an_empty_scheduler(mine, job):
    """인게임 스케줄러에 등록한 것이 없으면 전처럼 보내지 않는다."""
    mine.characters, mine.plans = [("empty", "빈 것")], [TONIGHT]
    mine.nexon.answers["empty"] = _state("빈 것")
    assert await job() == []
