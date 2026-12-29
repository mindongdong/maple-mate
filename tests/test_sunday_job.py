"""run_sunday_job 오케스트레이션 단위테스트 — 가지치기 순서 + 마킹→발송 (작업지시서 Q3·Q4·#3).

모든 I/O(DB·넥슨·디스코드)를 페이크로 막고 제어흐름만 검증한다. 실 스케줄러/디스코드
통합은 일회성 스크립트로 확인(작업지시서 Q8)하므로 여기선 다루지 않는다.
"""

from __future__ import annotations

import pytest

from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.notification.service import SundayEvent


class _Nexon:
    pass


def _deps():
    # session_factory/nexon 은 페이크 서비스가 가로채므로 더미면 충분.
    return type("Deps", (), {"session_factory": object(), "nexon": _Nexon()})()


@pytest.fixture
def patched(monkeypatch):
    """service/broadcast/error_log/DM 을 페이크로 교체하고 호출 순서를 기록한다."""
    calls: list[str] = []
    state = {
        "already_sent": False,
        "channels": [(1, 100)],
        "events": [
            "evt"
        ],  # 비어있지 않으면 발송 대상(DM 미사용 테스트는 문자열로 충분)
        "dm_users": [],
        "dmed": [],
        "dms": [],
        "raise": None,
    }

    async def already_sent_this_week(sf, week_id):
        calls.append("already_sent")
        return state["already_sent"]

    async def enabled_sunday_channels(sf):
        calls.append("channels")
        return state["channels"]

    async def dm_subscriber_users(sf, kind):
        return state["dm_users"]

    async def select_sunday_events(nexon):
        calls.append("fetch")
        if state["raise"] is not None:
            raise state["raise"]
        return state["events"]

    async def mark_week_sent(sf, week_id):
        calls.append("mark")

    async def broadcast_sunday(bot, channels, events):
        calls.append("broadcast")
        return len(channels)

    async def send_alert(bot, sf, user_id, **kwargs):
        state["dmed"].append(user_id)
        state["dms"].append(kwargs)
        return True

    async def record(sf, **kwargs):
        calls.append(f"error_log:{kwargs.get('error_type')}")

    monkeypatch.setattr(
        scheduler.service, "already_sent_this_week", already_sent_this_week
    )
    monkeypatch.setattr(
        scheduler.service, "enabled_sunday_channels", enabled_sunday_channels
    )
    monkeypatch.setattr(scheduler.service, "dm_subscriber_users", dm_subscriber_users)
    monkeypatch.setattr(scheduler.service, "select_sunday_events", select_sunday_events)
    monkeypatch.setattr(scheduler.service, "mark_week_sent", mark_week_sent)
    monkeypatch.setattr(scheduler, "broadcast_sunday", broadcast_sunday)
    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    monkeypatch.setattr(scheduler.error_log, "record", record)
    return calls, state


async def test_happy_path_marks_then_broadcasts(patched):
    calls, _ = patched
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    # 순서: 주차→채널→페치→마킹→발송. 보내다 멈춘 잡을 다시 돌려도 두 번 보내지 않는다(#157).
    assert calls == ["already_sent", "channels", "fetch", "mark", "broadcast"]


async def test_already_sent_skips_everything(patched):
    calls, state = patched
    state["already_sent"] = True
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert calls == ["already_sent"]  # 넥슨 호출/발송/마킹 없음


async def test_no_channels_skips_nexon_call(patched):
    calls, state = patched
    state["channels"] = []
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert calls == ["already_sent", "channels"]  # 넥슨 호출 안 함(Q3②)


async def test_zero_match_does_not_mark(patched):
    calls, state = patched
    state["events"] = []
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert calls == [
        "already_sent",
        "channels",
        "fetch",
    ]  # 발송·마킹 없음(0매칭=마킹 안 함)


async def test_nexon_failure_records_error_and_does_not_mark(patched):
    calls, state = patched
    state["raise"] = NexonAPIError(
        "OPENAPI00001", "boom", error_class=ErrorClass.NEXON_API
    )
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert calls == ["already_sent", "channels", "fetch", "error_log:nexon_api"]
    assert "broadcast" not in calls and "mark" not in calls


# ── 개인 DM 팬아웃(ADR-0017): user distinct · 채널 0개라도 발송 · 마킹 게이트 ────


def _event() -> SundayEvent:
    return SundayEvent(
        title="썬데이 메이플", url="u", thumbnail_url=None, period_text="기간"
    )


async def test_dm_fanout_to_subscriber_users(patched):
    calls, state = patched
    state["channels"] = []  # 채널 0개라도 구독자가 있으면 페치·DM
    state["events"] = [_event()]
    state["dm_users"] = [10, 20]
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert state["dmed"] == [10, 20]  # distinct user 각 1건
    assert "mark" in calls  # DM 만으로도 주차 마킹(같은 주 1회)
    for message in state["dms"]:
        assert [b.custom_id for b in message["view"].children] == [
            "mm:sch:open",
            "mm:sch:open:alert",
        ]


async def test_no_channels_no_subs_skips_nexon(patched):
    calls, state = patched
    state["channels"] = []
    state["dm_users"] = []
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    assert calls == ["already_sent", "channels"]  # 채널·구독자 0 → 넥슨 호출 안 함
