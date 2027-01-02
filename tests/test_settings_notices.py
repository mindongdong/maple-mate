"""멈춘 이유와 아직 고르지 않은 채널을 관리자나 본인에게만 (#131, #273) — `/비교` 뒤, 내 설정, 서버 설정, 봇 DM."""
# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.dm import Delivery
from maple_mate.bot.embeds import Mate
from maple_mate.compare import commands
from maple_mate.nexon.client import KST
from maple_mate.notification import dm
from maple_mate.scheduler import commands as scheduler
from maple_mate.settings import me, notices

from .compare_helpers import GUILD_ID, Click, custom_ids, forget_limits
from .test_scheduler_home import (  # noqa: F401
    ALERT,
    PLAN,
    REFRESH,
    SETTINGS,
    _changed,
    _items,
    bot,
    mine,
    press,
)
from .test_settings_me import Mine
from .test_settings_me import press as press_me
from .test_settings_server import (  # noqa: F401
    HOME,
    NEWS,
    Channel,
    _pick,
    fresh_cooldown,
    make_guild,
    places,
)

NEWS_STOPPED = "소식 채널에 글을 쓸 수 없어 소식을 멈췄어요"
ALERT_STOPPED = "DM을 보낼 수 없어 알림을 멈췄어요"
PICK = {"소식 채널 고르기": "mm:server:home"}
UNSET = (
    "소식을 올릴 채널을 아직 고르지 않았어요. 채널을 고르면 친구들의 소식이 올라와요"
)
PRIVATE = "참여자만 보던 방식이 없어져 소식이 멈췄어요. 소식을 올릴 채널을 골라 주세요"
MENU = {"메뉴": "mm:server:news", "소식 없이 쓰기": "mm:server:quiet"}
RESUME = {"알림 다시 켜기": "mm:me:alert:resume"}


# ── `/비교` 뒤 ──────────────────────────────────────────────────────────────


@pytest.fixture
def clock(monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, clock.day, 9, tzinfo=KST)

    clock = SimpleNamespace(day=28)
    monkeypatch.setattr(notices, "datetime", Clock)
    return clock


async def _compare(server, user_id=1, *, manager=False) -> list[tuple[str, dict]]:
    """`/비교` 를 한 번 쓰고, 카드 뒤에 온 (글, 버튼) 들."""
    forget_limits()
    click = Click(server, user_id, manager=manager)
    await commands.handle_compare(server.deps, click)
    assert click.steps[:3] == ["send", "followup", "delete"]
    after = [kwargs for _, kwargs in click.log[3:]]
    assert all(kwargs["ephemeral"] is True for kwargs in after)
    for embed in (k["embed"] for k in after):
        stopped = embed.description != UNSET  # 고르지 않은 것은 오류가 아니다
        assert (embed.color == discord.Color.red()) == stopped
        assert embed.thumbnail.url == (Mate.STUCK if stopped else Mate.HELLO).value
    return [(k["embed"].description, custom_ids(k)) for k in after]


async def test_nothing_is_said_when_nothing_stopped(server, clock):
    server.fill(2)
    assert await _compare(server, manager=True) == []


async def test_a_manager_is_told_once_a_day(server, clock):
    server.fill(3)
    server.closed = True
    assert await _compare(server, 1) == []  # 권한이 없는 사람에게는 말하지 않는다
    told = [(NEWS_STOPPED, PICK)]
    assert await _compare(server, 1, manager=True) == told
    assert await _compare(server, 1, manager=True) == []
    assert await _compare(server, 2, manager=True) == told  # 다른 관리자
    clock.day = 29
    assert await _compare(server, 1, manager=True) == told
    assert len(notices._told) == 1  # 지난 날의 것은 남기지 않는다
    server.closed, clock.day = False, 30
    assert await _compare(server, 1, manager=True) == []


async def test_a_manager_can_pick_a_channel_right_there(server, clock):
    server.fill(2)
    server.unset = True
    assert await _compare(server, 1) == []
    assert await _compare(server, 1, manager=True) == [(UNSET, MENU)]
    assert await _compare(server, 1, manager=True) == []
    assert await _compare(server, 2, manager=True) == [(UNSET, MENU)]
    clock.day = 29
    assert await _compare(server, 1, manager=True) == [(UNSET, MENU)]
    server.unset, clock.day = False, 30  # 누가 채널을 고르거나 소식 없이 쓰기로 했다
    assert await _compare(server, 1, manager=True) == []


async def test_a_manager_without_a_key_can_pick_too(server, clock):
    server.fill(2)
    server.unset = True
    forget_limits()
    click = Click(server, 99, manager=True)
    await commands.handle_compare(server.deps, click)
    [guide, told] = [k for name, k in click.log if name in ("edit", "followup")]
    assert custom_ids(guide) == {"시작하기": "mm:start:open"}
    assert told["ephemeral"] is True and custom_ids(told) == MENU


async def test_private_news_that_stopped_is_told_with_the_same_menu(
    server, clock, monkeypatch
):
    running: list[tuple[int, int]] = []

    async def enabled_channels(sf, guild_id):
        return running

    monkeypatch.setattr(notices.news, "enabled_channels", enabled_channels)
    server.fill(2)
    server.private = True
    assert await _compare(server, 1) == []
    assert await _compare(server, 1, manager=True) == [(PRIVATE, MENU)]
    assert await _compare(server, 1, manager=True) == []
    # 옛 설정으로 다른 채널에는 올라가고 있다. `소식 없이 쓰기` 가 그것까지 끄게 두지 않는다
    running.append((GUILD_ID, 5))
    assert await _compare(server, 2, manager=True) == []


async def test_a_channel_that_breaks_the_same_day_is_still_told(server, clock):
    """아침에 고르라는 안내를 보고 골랐는데 저녁에 그 채널이 막혔다."""
    server.fill(2)
    server.unset = True
    assert await _compare(server, manager=True) == [(UNSET, MENU)]
    server.unset, server.closed = False, True
    assert await _compare(server, manager=True) == [(NEWS_STOPPED, PICK)]
    assert await _compare(server, manager=True) == []


async def test_pressing_twice_at_once_is_one_notice(server, clock):
    server.unset = True
    clicks = [Click(server, 1, manager=True) for _ in range(5)]
    sent = await asyncio.gather(*(notices.show_stops(server.deps, c) for c in clicks))
    assert sorted(sent) == [False] * 4 + [True]
    assert sum(len(click.log) for click in clicks) == 1


async def test_a_notice_that_did_not_arrive_is_told_next_time(server, clock):
    async def refused(**kwargs):
        raise RuntimeError

    server.unset = True
    click = Click(server, 1, manager=True)
    click.followup.send = refused
    assert await notices.show_stops(server.deps, click) is False
    click = Click(server, 1, manager=True)
    assert await notices.show_stops(server.deps, click) is True


async def test_what_to_do_next_is_once_a_day_in_each_server(server, clock):
    async def told(guild_id=GUILD_ID) -> int:
        click = Click(server, 1)
        click.guild_id = guild_id
        await notices.show_next(server.deps, click)
        return len(click.log)

    assert [await told(), await told(), await told(2)] == [1, 0, 1]
    clock.day = 29
    assert [await told(), await told()] == [1, 0]


async def test_trouble_with_the_next_steps_is_only_logged(
    server, clock, monkeypatch, caplog
):
    async def broken(*args):
        raise RuntimeError("비밀")

    monkeypatch.setattr(notices.scheduler, "get_subscription", broken)
    await notices.show_next(server.deps, Click(server, 1))
    assert "RuntimeError" in caplog.text and "비밀" not in caplog.text


async def test_only_the_person_is_told_about_their_dm(server, clock):
    server.fill(2)
    server.dm_stopped = {2}
    assert await _compare(server, 1, manager=True) == []
    assert await _compare(server, 2) == [(ALERT_STOPPED, RESUME)]
    assert await _compare(server, 2) == []


async def test_both_are_two_messages(server, clock):
    server.fill(2)
    server.closed, server.dm_stopped = True, {1}
    said = await _compare(server, 1, manager=True)
    assert said == [(NEWS_STOPPED, PICK), (ALERT_STOPPED, RESUME)]


async def test_trouble_with_the_notice_leaves_the_card(
    server, clock, monkeypatch, caplog
):
    async def broken(*args):
        raise RuntimeError("비밀")

    server.fill(2)
    monkeypatch.setattr(notices.notification, "dm_stopped", broken)
    assert await _compare(server) == []
    assert "RuntimeError" in caplog.text and "비밀" not in caplog.text


# ── 내 설정 ─────────────────────────────────────────────────────────────────


@pytest.fixture
def account(monkeypatch) -> Mine:
    dm.RESUME_COOLDOWN._buckets.clear()
    account = Mine(monkeypatch)
    account.dm_stopped = True
    account.delivery = Delivery.SENT

    async def resume(bot, sf, user_id):
        assert account.click.log, "디스코드를 기다리기 전에 먼저 답한다"
        account.calls.append(("resume", user_id))
        account.dm_stopped = account.delivery is not Delivery.SENT
        return account.delivery

    monkeypatch.setattr(me, "resume", resume)
    return account


@pytest.mark.parametrize("custom_id", [me.HOME_ID, me.ALERT_ID])
async def test_my_settings_tell_while_it_is_stopped(account, custom_id):
    clicked = await press_me(account, custom_id)
    assert ALERT_STOPPED in clicked.text
    button = clicked.button("알림 다시 켜기")
    assert button.custom_id == "mm:me:alert:resume"
    assert button.style is discord.ButtonStyle.primary
    account.dm_stopped = False
    clicked = await press_me(account, custom_id)
    assert ALERT_STOPPED not in clicked.text
    assert "알림 다시 켜기" not in clicked.buttons


async def test_my_settings_tell_managers_about_the_channel(account):
    account.closed, account.dm_stopped = True, False
    assert NEWS_STOPPED not in (await press_me(account, me.HOME_ID)).text
    clicked = await press_me(account, me.HOME_ID, manager=True)
    assert NEWS_STOPPED in clicked.text
    assert clicked.buttons["서버 설정"] == "mm:server:home"


async def test_turning_the_alerts_back_on(account):
    clicked = await press_me(account, dm.RESUME_ID)
    assert account.calls == [("resume", 9)]
    assert clicked.text == "알림을 다시 켰어요"
    assert clicked.buttons == {"알림 설정": "mm:me:alert"}
    assert ALERT_STOPPED not in (await press_me(account, me.ALERT_ID)).text

    again = await press_me(account, dm.RESUME_ID, at=3)
    assert "잠시 뒤에 다시 눌러 주세요" in again.text
    assert len(account.calls) == 1  # 누를 때마다 DM 이 하나 온다


@pytest.mark.parametrize(
    ("delivery", "text"),
    [
        (
            Delivery.BLOCKED,
            f"{texts.SCHEDULER_DM_FAILED_TITLE}\n{texts.SCHEDULER_DM_FAILED}",
        ),
        (Delivery.FAILED, texts.BROKEN),
    ],
)
async def test_still_not_arriving_can_be_tried_again(account, delivery, text):
    account.delivery = delivery
    clicked = await press_me(account, dm.RESUME_ID)
    assert clicked.text == text
    assert clicked.buttons == {
        "다시 시도": "mm:me:alert:resume",
        "알림 설정": "mm:me:alert",
    }
    assert ALERT_STOPPED in (await press_me(account, me.ALERT_ID)).text


# ── 서버 설정 ───────────────────────────────────────────────────────────────


async def test_the_server_settings_tell_until_a_channel_is_picked(places):
    places |= {"news": [], "closed": []}
    guild = make_guild(Channel(100))
    clicked = await _pick(guild, custom_id=HOME, ephemeral=True)
    assert clicked.answer[1].endswith(NEWS_STOPPED)
    clicked = await _pick(guild, "100", custom_id=NEWS, ephemeral=True)
    assert NEWS_STOPPED not in clicked.answer[1]
    assert "**서버 소식**　<#100>" in clicked.answer[1]


async def test_a_channel_without_the_permission_is_refused_again(places):
    places |= {"news": [], "closed": []}
    guild = make_guild(Channel(100, "attach_files"))
    clicked = await _pick(guild, "100", custom_id=NEWS, ephemeral=True)
    assert "파일 첨부" in clicked.answer[1] and "closed" in places


# ── 봇 DM 의 스케줄러 ───────────────────────────────────────────────────────

RESUME_BUTTON = ("알림 다시 켜기", "mm:me:alert:resume")


@pytest.fixture
def stopped(mine, monkeypatch):
    dm.RESUME_COOLDOWN._buckets.clear()
    mine.dm_stopped, mine.delivery, mine.resumed = True, Delivery.SENT, []

    async def resume(bot, sf, user_id):
        mine.resumed.append(user_id)
        mine.dm_stopped = mine.delivery is not Delivery.SENT
        return mine.delivery

    monkeypatch.setattr(scheduler, "resume", resume)
    return mine


async def test_the_scheduler_tells_and_turns_it_back_on(stopped, press):
    screen = _changed(await press())
    assert screen["embed"].description == ALERT_STOPPED
    assert _items(screen)[1] == [RESUME_BUTTON, REFRESH, SETTINGS, PLAN]
    screen = _changed(await press(dm.RESUME_ID))
    assert stopped.resumed == [10]
    assert screen["embed"] is None
    assert _items(screen)[1] == [REFRESH, SETTINGS, PLAN]
    again = await press(dm.RESUME_ID, at=3)
    assert again.steps == ["send"] and stopped.resumed == [10]


async def test_the_reason_comes_before_turning_the_alert_on(stopped, press):
    """스케줄러는 껐고 공지만 켠 사람. 멈춤을 먼저 푼다."""
    stopped.subscription = None
    assert _items(_changed(await press()))[1][0] == RESUME_BUTTON
    screen = _changed(await press(dm.RESUME_ID))
    assert _items(screen)[1] == [ALERT, REFRESH, SETTINGS, PLAN]


async def test_a_dm_that_is_still_closed_can_be_tried_again(stopped, press):
    stopped.delivery = Delivery.BLOCKED
    screen = _changed(await press(dm.RESUME_ID))
    assert screen["embed"].title == texts.SCHEDULER_DM_FAILED_TITLE
    buttons = [("다시 시도", "mm:me:alert:resume"), ("스케줄러로", "mm:sch:home")]
    assert _items(screen)[1] == buttons


async def test_without_a_server_the_way_to_a_server_is_told(stopped, press):
    """멈춘 사람이 서버도 떠났다. 없는 서버의 DM 설정을 고치라고 하지 않는다 (#283)."""
    stopped.delivery, stopped.guilds = Delivery.APART, []
    screen = _changed(await press(dm.RESUME_ID))
    assert screen["embed"].description == texts.ALERT_APART
    assert screen["embed"].thumbnail.url == Mate.STUCK.value
    buttons = [("다시 시도", "mm:me:alert:resume"), ("스케줄러로", "mm:sch:home")]
    assert _items(screen)[1] == buttons
    assert stopped.dm_stopped  # 멈춤은 풀지 않는다


async def test_other_settings_buttons_in_the_dm_do_not_resume(stopped, press):
    await press("mm:me:alert")
    await press("mm:me:alert:resume:1")
    assert stopped.resumed == []
