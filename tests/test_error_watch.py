"""봇의 감시와 알림 (#155) — 고장과 복구를 한 번씩만 올리고, 로그의 내용은 올리지 않는다."""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from maple_mate.error_log import watch
from maple_mate.error_log.watch import ErrorCounter, readings, step

OK = {
    "status": "ok",
    "db": "ok",
    "discord": "ok",
    "nexon": {"state": "ok", "checked_at": None},
    "jobs": {"news": {"state": "ok", "last_run": None}},
    "errors": "ok",
    "ops_channel": "ok",
}
DOWN = OK | {"db": "error", "jobs": {"news": {"state": "unknown", "last_run": None}}}


def _texts(*bodies: dict) -> list[str]:
    """본문을 1분 간격으로 본 것처럼 넣고, 매번 올린 글(없으면 빈 글)을 모은다."""
    state, texts = {}, []
    for body in bodies:
        state, text = step(state, readings(body))
        texts.append(text)
    return texts


# ── 알리는 때 ───────────────────────────────────────────────────────


def test_one_bad_check_is_silent_and_two_alert_once():
    assert _texts(DOWN, OK, DOWN, OK) == [""] * 4
    texts = _texts(DOWN, DOWN, DOWN, DOWN, DOWN)
    assert texts == ["", "**문제 발생**\n- DB: 조회 실패", "", "", ""]


def test_recovery_is_told_once_after_two_good_checks():
    texts = _texts(DOWN, DOWN, OK, DOWN, OK, OK, OK)
    assert texts[2:] == ["", "", "", "**복구됨**\n- DB", ""]


def test_only_what_changed_is_told():
    nexon = {"nexon": {"state": "rejected", "checked_at": None}}
    both = DOWN | nexon
    texts = _texts(DOWN, DOWN, both, both, both, OK | nexon, OK | nexon)
    assert texts[2:] == [
        "",
        "**문제 발생**\n- 넥슨: 앱 키 거절",
        "",
        "",
        "**복구됨**\n- DB",
    ]


def test_same_item_with_another_value_is_the_same_trouble():
    slow = DOWN | {"db": "timeout"}
    assert sum(map(bool, _texts(DOWN, slow, DOWN, slow, DOWN))) == 1


def test_nexon_maintenance_is_silent_and_is_not_a_recovery():
    resting = OK | {"nexon": {"state": "maintenance", "checked_at": None}}
    assert _texts(resting, resting, resting) == [""] * 3
    broken = OK | {"nexon": {"state": "unavailable", "checked_at": None}}
    texts = _texts(broken, broken, resting, resting, resting, OK, OK)
    assert texts[1:] == ["**문제 발생**\n- 넥슨: 답 없음"] + [""] * 4 + [
        "**복구됨**\n- 넥슨"
    ]


def test_late_job_stays_told_while_the_db_cannot_be_read():
    late = OK | {"jobs": {"news": {"state": "late", "last_run": None}}}
    texts = _texts(late, late, DOWN, DOWN, DOWN)
    assert texts[1] == "**문제 발생**\n- 잡 `news`: 예정보다 1시간 넘게 늦음"
    assert texts[2:] == ["", "**문제 발생**\n- DB: 조회 실패", ""]


# ── 오류 급증 ───────────────────────────────────────────────────────


@pytest.fixture
def counter(monkeypatch):
    clock = SimpleNamespace(now=1000.0)
    monkeypatch.setattr(watch, "time", SimpleNamespace(monotonic=lambda: clock.now))
    handler = ErrorCounter()
    handler.clock = clock
    log = logging.getLogger("maple_mate.fake")
    log.addHandler(handler)
    yield handler
    log.removeHandler(handler)


def test_five_errors_in_ten_minutes_are_a_spike(counter):
    log = logging.getLogger("maple_mate.fake")
    log.warning("경고는 세지 않는다")
    for _ in range(4):
        log.error("실패")
    assert counter.state() == "ok"
    log.error("실패")
    assert counter.state() == "spike"
    counter.clock.now += 599
    assert counter.state() == "spike"
    counter.clock.now += 1
    assert counter.state() == "ok"


# ── 채널에 올리기 ───────────────────────────────────────────────────


class _Channel:
    def __init__(self):
        self.sent, self.fail = [], None

    async def send(self, text):
        if self.fail:
            raise self.fail
        self.sent.append(text)


class _Health:
    ops_channel_id = 1

    def __init__(self, body: dict, errors=None):
        self.body, self.errors = body, errors or ErrorCounter()

    async def check(self, bot):
        return 200, self.body | {"errors": self.errors.state()}


async def test_spike_text_has_logger_names_and_counts_only(counter):
    log = logging.getLogger("maple_mate.fake")
    for _ in range(6):
        try:
            raise ValueError("닉네임=손가락 token=MTIz.abc.def")
        except ValueError:
            log.exception("소식 조회 실패 (user=%s)", 123456789012345678)
    channel = _Channel()
    bot = SimpleNamespace(get_channel=lambda channel_id: channel)
    health, state = _Health(OK, counter), {}
    for _ in range(3):
        state = await watch.look(bot, health, state)
    assert channel.sent == ["**문제 발생**\n- 오류: 10분에 6건 (`maple_mate.fake` 6건)"]


async def test_failed_post_is_retried_and_adds_no_error(monkeypatch, caplog):
    monkeypatch.setattr(watch, "EVERY", 0)
    channel = _Channel()
    channel.fail = RuntimeError("https://discord.com/api/channels/1/messages 403")
    bot = SimpleNamespace(get_channel=lambda channel_id: channel)
    task = asyncio.create_task(watch.run(bot, _Health(DOWN)))
    try:
        while len(caplog.records) < 3:
            await asyncio.sleep(0)
        channel.fail = None
        for _ in range(50):
            await asyncio.sleep(0)
    finally:
        task.cancel()
    assert channel.sent == ["**문제 발생**\n- DB: 조회 실패"]
    assert {r.levelno for r in caplog.records} == {logging.WARNING}
    assert "https://" not in caplog.text


async def test_post_that_never_ends_does_not_stop_the_watch(monkeypatch):
    monkeypatch.setattr(watch, "EVERY", 0)
    monkeypatch.setattr(watch, "SEND_TIMEOUT", 0.01)
    channel, tries = _Channel(), []

    async def send(text):
        tries.append(text)
        if len(tries) < 3:
            await asyncio.Event().wait()
        channel.sent.append(text)

    channel.send = send
    bot = SimpleNamespace(get_channel=lambda channel_id: channel)
    task = asyncio.create_task(watch.run(bot, _Health(DOWN)))
    try:
        async with asyncio.timeout(5):
            while not channel.sent:
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
    assert tries == ["**문제 발생**\n- DB: 조회 실패"] * 3


async def test_trouble_waits_until_the_channel_is_there():
    channel, places = _Channel(), {}
    bot, health = SimpleNamespace(get_channel=places.get), _Health(DOWN)
    state = {}
    for _ in range(4):
        state = await watch.look(bot, health, state)
    places[1] = channel
    for _ in range(3):
        state = await watch.look(bot, health, state)
    assert channel.sent == ["**문제 발생**\n- DB: 조회 실패"]
