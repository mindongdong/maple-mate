"""manual_broadcast_sunday 오케스트레이션 단위테스트 — DM 함께 보내기·마킹 게이트·모두 실패.

핸드오프 #2(override·dedup 체크 안 함), 채널과 DM 중 한 곳이라도 갔을 때만 마킹(#380). 모든 I/O
(DB·디스코드)를 페이크로 막고 제어흐름만 검증(test_sunday_job 과 동일 방침).
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maple_mate.notification import scheduler
from maple_mate.notification.service import SundayEvent

_EVENT = SundayEvent(
    title="썬데이 메이플", url="", thumbnail_url=None, period_text="기간 미정"
)


def _deps():
    # session_factory 는 페이크 서비스가 가로채므로 더미면 충분.
    return SimpleNamespace(session_factory=object(), unmarked_sundays=set())


@pytest.fixture
def patched(monkeypatch):
    """채널·구독자·발송·마킹을 페이크로 교체하고 호출 기록."""
    calls: list[str] = []
    state = {"channels": [(1, 100)], "sent": 1, "people": [], "dm_fails": ()}

    async def enabled_sunday_channels(sf):
        return state["channels"]

    async def dm_subscriber_users(sf, kind):
        assert kind == "sunday"
        return state["people"]

    async def broadcast_sunday(bot, channels, events):
        return min(state["sent"], len(channels))

    async def send_alert(bot, sf, user_id, *, embeds, **kwargs):
        calls.append(f"dm:{user_id}:{embeds[0].title}")
        return user_id not in state["dm_fails"]

    async def mark_week_sent(sf, week_id):
        calls.append("mark")

    monkeypatch.setattr(
        scheduler.service, "enabled_sunday_channels", enabled_sunday_channels
    )
    monkeypatch.setattr(scheduler.service, "dm_subscriber_users", dm_subscriber_users)
    monkeypatch.setattr(scheduler, "broadcast_sunday", broadcast_sunday)
    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    monkeypatch.setattr(scheduler.service, "mark_week_sent", mark_week_sent)
    return calls, state


async def _send():
    return await scheduler.manual_broadcast_sunday(object(), _deps(), _EVENT)


async def test_channels_and_people_get_it_and_the_week_is_marked(patched):
    calls, state = patched
    state["channels"] = [(1, 100), (1, 200)]
    state["sent"] = 2
    state["people"], state["dm_fails"] = [10, 20, 30], (20,)
    assert await _send() == (2, 2, 2)
    title = "🎉 썬데이 메이플"
    # 처음 한 곳이 받은 바로 뒤에 한 번만 적는다
    assert calls == ["mark", f"dm:10:{title}", f"dm:20:{title}", f"dm:30:{title}"]


@pytest.mark.parametrize("channels", [[], [(1, 100)]], ids=["채널 없음", "채널 실패"])
async def test_people_alone_are_enough_to_mark(patched, channels):
    calls, state = patched
    state["channels"], state["sent"], state["people"] = channels, 0, [10]
    assert await _send() == (0, len(channels), 1)
    assert calls[-1] == "mark"


async def test_channels_alone_are_enough_to_mark(patched):
    calls, state = patched
    state["people"], state["dm_fails"] = [10], (10,)
    assert await _send() == (1, 1, 0)
    assert calls.count("mark") == 1


@pytest.mark.parametrize("channels", [[], [(1, 100)]], ids=["채널 없음", "채널 실패"])
@pytest.mark.parametrize("people", [[], [10]], ids=["사람 없음", "DM 실패"])
async def test_nothing_delivered_does_not_mark(patched, channels, people):
    calls, state = patched
    state["channels"], state["sent"] = channels, 0
    state["people"], state["dm_fails"] = people, (10,)
    assert await _send() == (0, len(channels), 0)
    assert "mark" not in calls
