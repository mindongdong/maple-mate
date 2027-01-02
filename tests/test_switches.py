"""기능 스위치 (#156) — 꺼진 기능의 안내, 우회할 수 없는 버튼, 꺼진 잡. 디스코드·넥슨·DB 는 가짜다.

저장과 재시작은 `tests/db/test_switches.py`, HTTP 경로는 `test_switch_api.py` 가 본다.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate import switches
from maple_mate.bot import old_buttons, paused, texts, tokens
from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import commands as compare
from maple_mate.compare import ids, luck_fill
from maple_mate.cs import intake
from maple_mate.error_log.watch import readings
from maple_mate.news import broadcast
from maple_mate.news import commands as news_buttons
from maple_mate.nexon.client import KST
from maple_mate.notification import scheduler as jobs
from maple_mate.notification.dm import RESUME_ID, Delivery
from maple_mate.onboarding import renewal_notice, start
from maple_mate.plan import card as plan_card
from maple_mate.plan import commands as plan
from maple_mate.registration.realm import Realm
from maple_mate.scheduler import commands as scheduler
from maple_mate.scheduler import home
from maple_mate.settings import me
from maple_mate.settings import server as server_settings
from maple_mate.share import commands as share

from .compare_helpers import CHANNEL_ID, Click, custom_ids, files
from .test_news_newcomer import LINE, News
from .test_onboarding_start import ME, Start, _dialog, _in_dm
from .test_onboarding_start import account as account
from .test_scheduler_open import Press
from .test_scheduler_open import mine as mine

ITEM = "mm:item:compare:power:main:2.1.3:main"
GEAR = ids.gear_id(Realm.MAIN, 2, "s22", "o2", "모자")


def _bot(deps=None) -> MapleMateBot:
    bot = MapleMateBot(deps=deps, dev_guild_id=None)
    bot._register_commands()
    return bot


async def _press(click, deps=None):
    await _bot(deps).on_interaction(click)
    return click


def _is_paused(message: dict) -> bool:
    return message["embed"].description == texts.PAUSED


def _assert_paused(click, again: str) -> None:
    """본인만 보는 새 안내 하나뿐이고, 누른 메시지는 그대로다."""
    assert click.steps == ["send"]
    [(_, sent)] = click.log
    assert sent["ephemeral"] is True and _is_paused(sent)
    assert custom_ids(sent) == {texts.RETRY: again}
    assert sent["embed"].color.to_rgb() == tokens.COLOR["neutral"]
    assert "메모" not in str(sent["embed"].to_dict())


# ── 명령 ────────────────────────────────────────────────────────────────────


async def test_compare_command_is_paused_and_comes_back(server, turn_off):
    server.fill(3)
    tree = _bot(server.deps).tree
    turn_off("compare")
    click = Click(server, 1)
    await tree._call(click)
    _assert_paused(click, "mm:retry:compare:power:-")
    assert server.nexon.total == 0

    turn_off()
    click = Click(server, 1)
    click._state, click.command_failed = None, False  # 명령의 본체까지 간다
    await tree._call(click)
    assert click.steps == ["send", "followup", "delete"] and files(click.result)


async def test_versus_menu_retries_the_same_two(server, turn_off):
    turn_off("compare")
    click = Click(server, 1)
    click.data = {"name": "나와 비교", "type": 2, "target_id": "2"}
    await _bot(server.deps).tree._call(click)
    _assert_paused(click, "mm:retry:pair:power:-:1.2")


async def test_scheduler_command_is_paused(mine, turn_off):
    turn_off("scheduler")
    press = Press()
    await _bot().tree._call(press)
    _assert_paused(press, scheduler.OPEN_ID)
    assert mine.built == []


async def test_other_features_keep_working(server, mine, turn_off):
    server.fill(3)
    turn_off(*set(switches.NAMES) - {"compare"})
    click = await _press(Click(server, 1, "mm:compare:power:main", opened_by=1))
    assert files(click.result)
    turn_off(*set(switches.NAMES) - {"scheduler"})
    press = await _press(Press(home.HOME_ID))
    assert press.steps == ["defer", "edit"] and mine.built


# ── 버튼 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:compare:luck:-",
        "mm:rank:power:main:0",
        "mm:pair:power:main:1.2",
        "mm:graph:main:30:0",
        "mm:info:compare:power:main:2.1.3:main",
        "mm:info:compare:power:main:2.1.3:main:1",
        GEAR,
        "mm:brag:main:main",
        "mm:share:c:power:main",
        "mm:share:b:main:main",
        "mm:invite",
        ITEM,
        ITEM.replace(":main:2", ":chal:2"),
        "mm:retry:compare:power:main",
        "mm:retry:rank:power:main:0",
    ],
)
@pytest.mark.parametrize(
    "opened_by", [1, 2, None], ids=["내 카드", "남의 카드", "소식"]
)
async def test_no_compare_button_gets_around(server, turn_off, custom_id, opened_by):
    server.fill(3)
    turn_off("compare")
    click = await _press(Click(server, 1, custom_id, opened_by=opened_by))
    [(_, sent)] = click.log
    [again] = custom_ids(sent).values()
    _assert_paused(click, again)
    assert server.nexon.total == 0

    # `다시 시도` 도 막히고, 켜진 뒤에는 그 화면이 열린다
    _assert_paused(await _press(Click(server, 1, again, ephemeral=True)), again)
    turn_off()
    back = await _press(Click(server, 1, again, ephemeral=True))
    assert back.log and not any(_is_paused(m) for _, m in back.log if "embed" in m)


async def test_a_paused_gear_button_remembers_when_the_news_was_posted(
    server, turn_off
):
    """안내의 `다시 시도` 를 누르면 안내가 올라온 때를 소식의 때로 읽을 수 있다."""
    server.fill(3)
    turn_off("compare")
    news = Click(server, 1, GEAR, posted=3 * 24 * 60)
    await _press(news)
    again = custom_ids(news.log[0][1])[texts.RETRY]
    _, values = ids.split(again)
    *_, at = ids.read_gear(values)
    assert timedelta(0) <= at - news.message.created_at <= timedelta(seconds=1)
    still = await _press(Click(server, 1, again, ephemeral=True))
    _assert_paused(still, again)


async def test_cheering_is_paused_with_the_news(server, turn_off):
    """소식을 고치지 않고, 안내에서는 고칠 소식이 없어 `다시 시도` 도 없다."""
    turn_off("news")
    click = await _press(Click(server, 1, news_buttons.CHEER_ID))
    assert click.steps == ["send"]
    [(_, sent)] = click.log
    assert _is_paused(sent) and sent["ephemeral"] is True and "view" not in sent


async def test_old_button_cannot_open_a_paused_screen(server, turn_off):
    turn_off("compare")
    click = await _press(Click(server, 1, "mm:panel:exp"))
    _assert_paused(click, "mm:retry:compare:level:-")


@pytest.mark.parametrize(
    "custom_id",
    [
        home.HOME_ID,
        home.REFRESH_ID,
        home.CHARACTER_ID,
        f"{home.CHARACTER_ID}:o1",
        home.ALERT_ID,
        scheduler.OPEN_ID,
        f"{scheduler.OPEN_ID}:없는칸",  # 모르는 칸은 홈으로 열린다
    ],
)
async def test_no_scheduler_button_gets_around(mine, turn_off, custom_id):
    turn_off("scheduler")
    press = await _press(Press(custom_id))
    _assert_paused(press, scheduler.OPEN_ID)
    assert mine.built == []


@pytest.mark.parametrize(
    ("custom_id", "again"),
    [
        (start.OPEN_ID, start.OPEN_ID),
        (start.KEY_ID, start.KEY_ID),
        (start.JOIN_ID, start.JOIN_ID),
        (start.LATER_ID, start.LATER_ID),
    ],
)
async def test_start_is_paused(server, account, turn_off, custom_id, again):
    turn_off("start")
    click = await _press(Start(server, custom_id=custom_id))
    _assert_paused(click, again)
    assert click.modals == [] and account.joined == []


async def test_key_typed_after_the_switch_is_not_registered(server, account, turn_off):
    turn_off("start")
    click = _dialog(server, "live_fake0key0for0tests")
    click.type = discord.InteractionType.modal_submit
    await _press(click)
    _assert_paused(click, start.KEY_ID)  # 입력창을 다시 연다
    assert account.verified == 0 and ME not in server.has_key


async def test_closed_message_still_stops(server, turn_off):
    """안내를 보내지 못해도 꺼진 기능으로 넘어가지 않는다."""
    server.fill(3)
    turn_off("compare")
    click = Click(server, 1, "mm:compare:power:main")

    async def gone(**kwargs):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "x")

    click.response.send_message = gone
    await _press(click)
    assert click.log == [] and server.nexon.total == 0


@pytest.mark.parametrize(
    "custom_id", [step for step in plan._STEPS if step != plan_card.LEAVE_ID]
)
async def test_plans_are_paused(server, turn_off, custom_id):
    """고르던 화면과 채널의 카드는 그대로 남으므로 거기에서 다시 누른다."""
    turn_off("plan")
    click = await _press(Click(server, 1, custom_id))
    if custom_id == plan_card.NEW_ID:
        _assert_paused(click, plan_card.NEW_ID)
        return
    assert click.steps == ["send"]
    [(_, sent)] = click.log
    assert _is_paused(sent) and sent["ephemeral"] is True and "view" not in sent


async def test_plan_command_is_paused(server, turn_off):
    turn_off("plan")
    click = Click(server, 1)
    click.data = {"name": "일정", "type": 1}
    await _bot(server.deps).tree._call(click)
    _assert_paused(click, plan_card.NEW_ID)


# ── 다른 화면에서 이어지는 길 ───────────────────────────────────────────────


async def test_joining_does_not_open_a_paused_comparison(server, account, turn_off):
    server.fill(2)
    server.has_key.add(ME)
    turn_off("compare")
    click = await _press(Start(server, custom_id=start.JOIN_ID))
    assert account.joined and _is_paused(click.result)  # 참여는 됐다
    assert not files(click.result) and server.nexon.total == 0


async def test_dm_start_does_not_open_a_paused_scheduler(server, account, turn_off):
    """봇 DM 에서 키를 넣으면 키는 등록되고, 홈 대신 안내가 나온다."""
    turn_off("scheduler")
    click = await _in_dm(server, start.SUBMIT_ID)
    assert ME in server.has_key and account.homes == []
    assert _is_paused(click.result) and click.result["content"]
    assert custom_ids(click.result) == {texts.RETRY: scheduler.OPEN_ID}


async def test_turning_alerts_back_on_does_not_open_a_paused_scheduler(
    mine, turn_off, monkeypatch
):
    """봇 DM 의 `알림 다시 켜기` 는 늘 되지만, 그 뒤에 홈이 열리지는 않는다."""
    resumed = []

    async def resume(bot, session_factory, user_id):
        resumed.append(user_id)
        return Delivery.SENT

    monkeypatch.setattr(scheduler, "resume", resume)
    turn_off("scheduler")
    press = await _press(Press(RESUME_ID))
    assert resumed and mine.built == []
    assert _is_paused(press.last("edit"))
    assert custom_ids(press.last("edit")) == {texts.RETRY: scheduler.OPEN_ID}


async def test_newcomer_is_welcomed_without_a_paused_comparison(
    server, account, turn_off, monkeypatch
):
    server.has_key.add(ME)
    server.fill(1)
    news = News(server, monkeypatch)
    turn_off("compare")
    await news.join()
    assert news.lines == [("민지 님이 참여했어요", LINE, 1)]
    [file] = news.sent[0]["files"]  # 비교 카드가 아니라 새 친구 카드다
    assert file.filename.startswith("newcomer.") and news.first_pairs == set()


async def test_paused_news_does_not_welcome(server, account, turn_off, monkeypatch):
    server.has_key.add(ME)
    news = News(server, monkeypatch)
    turn_off("news")
    await news.join()
    assert news.sent == [] and account.joined


async def test_paused_news_does_not_open_a_channel(server, turn_off, monkeypatch):
    """채널은 골라지고 첫 글만 없다. 그날의 한 번을 쓰지도 않는다."""
    server.fill(3)
    news = News(server, monkeypatch)
    news.channels = []
    turn_off("news")
    await news.press(server_settings.NEWS_ID, CHANNEL_ID)
    assert news.channels and news.sent == []

    turn_off()
    news.channels = []
    await news.press(server_settings.NEWS_ID, CHANNEL_ID, at=10)
    assert len(news.sent) == 1


async def test_luck_is_not_filled_while_compare_is_paused(server, turn_off):
    """참여하거나 키를 바꿔도 지난 1년을 받지 않는다. 켜면 다음 회차가 잇는다."""
    turn_off("compare")
    assert luck_fill.start(server.deps, 1, again=True) is None
    assert luck_fill._tasks == {} and server.nexon.total == 0


# ── 늘 열려 있는 것 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "custom_id",
    [me.HOME_ID, me.LEAVE_ID, me.DELETE_ID, me.DELETE_YES_ID, server_settings.HOME_ID]
    + [server_settings.QUIET_ID, *server_settings._GRAPH]
    + [f"{scheduler.OPEN_ID}:{tab}" for tab in scheduler.TABS]
    + [f"{share.REMOVE_ID}code", f"{plan_card.LEAVE_ID}1"],
)
async def test_settings_never_stop(server, turn_off, custom_id):
    """키 삭제, 참여 취소, 알림 끄기, 내 링크 지우기, 일정에서 빠지기."""
    turn_off(*switches.NAMES)
    click = Click(server, 1, custom_id)
    assert await paused.stop(click) is False and click.log == []


# ── 빠뜨린 것 ───────────────────────────────────────────────────────────────


def test_every_command_has_a_switch_or_is_always_on():
    """새 명령을 더하면 `switches.COMMANDS` 나 `ALWAYS_ON` 에 적는다."""
    names = {command.name for command in _bot().tree.get_commands()}
    assert names == switches.COMMANDS.keys() | (switches.ALWAYS_ON & names)


def test_every_screen_has_a_switch_or_is_always_on():
    known = {
        *(f"mm:{screen}" for screen in compare._ROUTES),
        *start._STEPS,
        *me._STEPS,
        *(server_settings.HOME_ID, *server_settings._COOLDOWNS),
        *(server_settings.QUIET_ID, *server_settings._GRAPH),
        news_buttons.CHEER_ID,
        *(home.HOME_ID, home.REFRESH_ID, home.CHARACTER_ID, home.ALERT_ID),
        scheduler.OPEN_ID,
        *(intake.OPEN_ID, intake.SUBMIT_ID),
        *plan._STEPS,
        share.REMOVE_ID,
        *old_buttons.NEW_IDS.values(),
        *old_buttons.NEW_IDS_IN_DM.values(),
    }
    screens = {custom_id.split(":")[1] for custom_id in known}
    assert screens == switches.SCREENS.keys() | (switches.ALWAYS_ON & screens)


async def test_every_alert_job_is_registered():
    started = jobs.start_scheduler(object(), object())
    try:
        assert switches.JOBS.keys() <= {job.id for job in started.get_jobs()}
    finally:
        jobs.shutdown(started)
    used = {*switches.COMMANDS.values(), *switches.SCREENS.values()}
    assert used | set(switches.JOBS.values()) == set(switches.NAMES)


# ── 잡 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("job_id", switches.JOBS)
async def test_paused_job_does_not_run_or_touch_the_db(turn_off, job_id):
    async def job(bot, deps):
        raise AssertionError("꺼진 잡이 돌았다")

    turn_off(switches.JOBS[job_id])
    await jobs._run_once(job_id, job, object(), SimpleNamespace(session_factory=None))


async def test_news_job_carries_the_achievements_and_the_renewal_notice(
    turn_off, monkeypatch
):
    """둘은 따로 도는 잡이 아니다. 소식을 끄면 넥슨에 업적을 묻지도, 첫날 안내를 올리지도 않는다."""
    ran = []

    def note(name, answer=None):
        async def fake(*args):
            ran.append(name)
            return answer

        return fake

    monkeypatch.setattr(broadcast, "_remove_boards", note("boards"))
    monkeypatch.setattr(renewal_notice, "run", note("renewal"))
    monkeypatch.setattr(broadcast, "collect", note("collect", []))
    monkeypatch.setattr(broadcast.service, "fetch_current", note("current", {}))
    monkeypatch.setattr(broadcast, "find_enhanced", note("enhanced", ({}, {})))
    monkeypatch.setattr(broadcast, "find_achieved", note("achieved", {}))
    monkeypatch.setattr(broadcast.service, "last_daily", note("daily"))
    monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)
    deps = SimpleNamespace(session_factory=None)
    started = jobs.start_scheduler(object(), deps)
    try:
        job = started.get_job("news")
    finally:
        jobs.shutdown(started)

    turn_off("news")
    await job.func(*job.args)
    assert ran == []
    await job.args[1](object(), deps)  # 켜져 있으면 도는 본체
    assert {"renewal", "achieved"} <= set(ran)


@pytest.mark.parametrize("job_id", ["share_links", "plans"])
async def test_jobs_that_delete_never_stop(job_id):
    """`plans` 는 안에서 부르기를 쉬고 지우기만 한다(`tests/db/test_plan_job.py`)."""
    assert job_id not in switches.JOBS


async def test_cs_switch_stops_the_answer_job(turn_off):
    """위 테스트는 표에 있는 잡만 본다. 표에서 빠지면 문의를 꺼도 답 DM 이 나간다."""

    async def job(bot, deps):
        raise AssertionError("꺼진 잡이 돌았다")

    turn_off("cs")
    deps = SimpleNamespace(session_factory=None)
    await jobs._run_once("cs_answers", job, object(), deps)


async def test_paused_job_is_off_not_late(turn_off):
    now = datetime(2026, 12, 28, 12, tzinfo=KST)
    long_ago = now - timedelta(days=9)
    started = jobs.start_scheduler(object(), object())
    try:
        turn_off("news")
        for runs in ({"news": long_ago, "notice": long_ago}, None):
            states = jobs.job_states(started, runs, long_ago, now)
            assert states["news"]["state"] == "off"
            assert states["notice"]["state"] == ("late" if runs else "unknown")
            assert readings({"jobs": {"news": states["news"]}})["job:news"] == ""
    finally:
        jobs.shutdown(started)


# ── 읽기 ────────────────────────────────────────────────────────────────────


def _broken_db():
    raise OSError("connection refused to db.internal")


async def test_features_stay_on_when_the_db_cannot_be_read(server, caplog):
    server.fill(3)
    await switches.refresh(_broken_db)
    assert switches.state() == {}
    click = await _press(Click(server, 1, "mm:compare:power:main", opened_by=1))
    assert files(click.result)
    assert "OSError" in caplog.text and "db.internal" not in caplog.text


async def test_a_switch_already_read_survives_a_db_outage(turn_off):
    turn_off("news")
    await switches.refresh(_broken_db)
    assert switches.is_off("news")


async def test_a_hung_db_does_not_hold_the_next_change(monkeypatch):
    """멈춘 DB 는 취소한 저장의 연결 정리까지 멈춘다. 그래도 답은 나가고 다음 바꾸기가 막히지 않는다."""
    monkeypatch.setattr(switches, "_CHANGE_TIMEOUT", 0.05)
    resumed, opened, committed = asyncio.Event(), [], []

    class Hung:
        async def __aenter__(self):
            opened.append(self)
            return self

        async def __aexit__(self, *exc):
            await resumed.wait()
            raise OSError("connection lost")

        async def execute(self, statement):
            await resumed.wait()

        async def commit(self):
            committed.append(self)

    for _ in range(2):
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(switches.change(Hung, "news", on=False), 5)
    assert len(opened) == 2 and switches.state() == {}

    resumed.set()
    await asyncio.gather(*switches._saving, return_exceptions=True)
    assert committed == [] and switches.state() == {} and not switches._saving
