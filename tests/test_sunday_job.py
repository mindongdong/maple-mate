"""run_sunday_job 오케스트레이션 단위테스트 — 가지치기 순서 + 발송→마킹 (작업지시서 Q3·Q4·#3).

모든 I/O(DB·넥슨·디스코드)를 페이크로 막고 제어흐름만 검증한다. 실 스케줄러/디스코드
통합은 일회성 스크립트로 확인(작업지시서 Q8)하므로 여기선 다루지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.notification.service import SundayEvent


class _Nexon:
    pass


def _deps():
    # session_factory/nexon 은 페이크 서비스가 가로채므로 더미면 충분.
    return SimpleNamespace(
        session_factory=object(), nexon=_Nexon(), unmarked_sundays=set()
    )


def _event() -> SundayEvent:
    return SundayEvent(
        title="썬데이 메이플", url="u", thumbnail_url=None, period_text="기간"
    )


@pytest.fixture
def patched(monkeypatch):
    """service/broadcast/error_log/DM 을 페이크로 교체하고 호출 순서를 기록한다."""
    calls: list[str] = []
    state = {
        "already_sent": False,
        "channels": [(1, 100)],
        "events": [_event()],
        "dm_users": [],
        "dmed": [],
        "dms": [],
        "raise": None,
        "now": datetime(2026, 12, 22, 10, 10, tzinfo=KST),  # 화요일
    }

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return state["now"]

    monkeypatch.setattr(scheduler, "datetime", Clock)

    async def already_sent_this_week(sf, week_id):
        calls.append("already_sent")
        return state["already_sent"]

    async def enabled_sunday_channels(sf):
        calls.append("channels")
        return state["channels"]

    async def dm_subscriber_users(sf, kind):
        return state["dm_users"]

    async def select_sunday_events(nexon, now):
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


async def test_happy_path_marks_after_the_first_place(patched):
    calls, state = patched
    state["channels"] = [(1, 100), (2, 200)]
    await scheduler.run_sunday_job(bot=object(), deps=_deps())
    # 처음 한 곳이 받은 바로 뒤에 적는다. 보내다 멈춘 잡을 다시 돌려도 두 번 보내지 않는다(#157).
    looked = ["already_sent", "channels", "fetch"]
    assert calls == [*looked, "broadcast", "mark", "broadcast"]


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


async def test_dm_fanout_to_subscriber_users(patched):
    calls, state = patched
    state["channels"] = []  # 채널 0개라도 구독자가 있으면 페치·DM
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


# ── 한 주를 예약된 시각마다 돌려 보기 (#380) ────────────────────────────────


BOOM = NexonAPIError("OPENAPI00001", "boom", error_class=ErrorClass.NEXON_API)


def _at(month: int, day: int, hour: int = 10, minute: int = 10) -> datetime:
    return datetime(2027 if month == 1 else 2026, month, day, hour, minute, tzinfo=KST)


def _sunday(day: datetime, title: str = "썬데이 메이플") -> dict:
    return {
        "title": title,
        "url": "https://maplestory.nexon.com/News/Event/1",
        "date_event_start": f"{day:%Y-%m-%d}T00:00+09:00",
        "date_event_end": f"{day:%Y-%m-%d}T23:59+09:00",
    }


class _World:
    """시계, 넥슨의 목록, 채널과 DM, 보낸 주의 표시. 예약된 시각마다 잡을 돌린다."""

    def __init__(self):
        self.now = _at(12, 21, 0, 0)
        self.posted: list[tuple[datetime, dict]] = []  # (올라온 때, 이벤트)
        self.down: list[tuple[datetime, datetime]] = []  # 넥슨이 멈춘 동안
        self.channels, self.people = [(1, 100)], [10]
        self.channel_ok = self.dm_ok = True
        self.week: str | None = None
        self.mark_error: Exception | None = None  # 표시를 적지 못하는 DB
        self.calls: list[datetime] = []
        self.sent: list[tuple[datetime, str]] = []
        self.errors: list[tuple[datetime, str]] = []
        self.details: list[str] = []

    async def notice_event(self):
        self.calls.append(self.now)
        if any(start <= self.now < end for start, end in self.down):
            raise BOOM
        return [event for at, event in self.posted if at <= self.now]

    def get_channel(self, channel_id):
        return self

    async def send(self, *, embeds):
        if not self.channel_ok:
            raise TimeoutError
        self.sent.append((self.now, "채널"))

    async def dm(self, bot, sf, user_id, **kwargs):
        if self.dm_ok:
            self.sent.append((self.now, "DM"))
        return self.dm_ok

    def deps(self):
        return SimpleNamespace(
            session_factory=object(), nexon=self, unmarked_sundays=set()
        )

    async def run(self, until: datetime) -> None:
        """until 까지 예약된 회차를 모두 돌린다. 지금이 봇이 뜬 때다."""
        started = scheduler.start_scheduler(object(), object())
        trigger = started.get_job("sunday").trigger
        scheduler.shutdown(started)
        deps = self.deps()
        while (due := trigger.get_next_fire_time(None, self.now)) <= until:
            self.now = due.astimezone(KST)
            await scheduler.run_sunday_job(self, deps)
            self.now += timedelta(seconds=1)
        self.now = until


@pytest.fixture
def world(monkeypatch):
    world = _World()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return world.now

    async def already_sent(sf, week_id):
        return world.week == week_id

    async def mark(sf, week_id):
        if world.mark_error:
            raise world.mark_error
        world.week = week_id

    async def channels(sf):
        return world.channels

    async def people(sf, kind):
        return world.people

    async def record(sf, **kwargs):
        world.errors.append((world.now, kwargs["error_type"]))
        world.details.append(kwargs["detail"])

    monkeypatch.setattr(scheduler, "datetime", Clock)
    monkeypatch.setattr(scheduler, "send_alert", world.dm)
    monkeypatch.setattr(scheduler.error_log, "record", record)
    monkeypatch.setattr(scheduler.service, "already_sent_this_week", already_sent)
    monkeypatch.setattr(scheduler.service, "mark_week_sent", mark)
    monkeypatch.setattr(scheduler.service, "enabled_sunday_channels", channels)
    monkeypatch.setattr(scheduler.service, "dm_subscriber_users", people)
    return world


@pytest.mark.parametrize(
    ("posted", "sunday"),
    [
        (_at(12, 18, 10, 0), _at(12, 20)),  # 보통 주는 금요일
        (_at(12, 24, 10, 0), _at(12, 27)),  # 금요일이 휴일
        (_at(9, 23, 10, 0), _at(9, 27)),  # 목·금이 휴일
        (_at(12, 31, 10, 0), _at(1, 3)),  # 연도가 바뀌는 주
    ],
    ids=["금요일", "목요일", "수요일", "연말"],
)
async def test_the_week_is_sent_once_on_the_day_it_is_posted(world, posted, sunday):
    monday = sunday - timedelta(days=6, hours=10)
    last_week = sunday - timedelta(days=7)
    world.posted = [(monday, _sunday(last_week)), (posted, _sunday(sunday))]
    world.now = monday
    await world.run(sunday.replace(hour=23, minute=59))
    due = posted.replace(minute=10)
    assert world.sent == [(due, "채널"), (due, "DM")]
    assert world.calls[-1] == due  # 보낸 뒤에는 넥슨을 부르지 않는다
    assert world.errors == []


async def test_looks_every_hour_from_ten_to_twenty_one(world):
    world.now = _at(12, 21, 0, 0)
    await world.run(_at(12, 21, 23, 59))
    assert world.calls == [_at(12, 21, hour) for hour in range(10, 22)]


async def test_a_failed_look_is_tried_again_an_hour_later(world):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.down = [(_at(12, 18, 10, 0), _at(12, 18, 10, 30))]
    world.now = _at(12, 18, 0, 0)
    await world.run(_at(12, 18, 23, 59))
    assert world.errors == [(_at(12, 18), "nexon_api")]
    assert [at for at, _ in world.sent] == [_at(12, 18, 11)] * 2


async def test_a_bot_started_just_after_the_time_sends_an_hour_later(world):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.now = _at(12, 18, 10, 12)
    await world.run(_at(12, 18, 23, 59))
    assert [at for at, _ in world.sent] == [_at(12, 18, 11)] * 2


async def test_a_new_bot_does_not_repeat_the_week_the_old_bot_sent(world):
    """옛 봇은 금요일 10:10에 보내고 같은 표시를 남긴다."""
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.week, world.now = "2026-W51", _at(12, 18, 10, 12)
    await world.run(_at(12, 20, 23, 59))
    assert world.sent == [] and world.calls == [] and world.errors == []


@pytest.mark.parametrize(
    ("channel_ok", "dm_ok"), [(False, False), (True, False), (False, True)]
)
async def test_the_week_is_marked_only_when_someone_got_it(world, channel_ok, dm_ok):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.now = _at(12, 18, 0, 0)
    world.channel_ok, world.dm_ok = channel_ok, dm_ok
    await world.run(_at(12, 18, 10, 30))
    got = channel_ok or dm_ok
    assert (world.week, len(world.sent)) == ("2026-W51" if got else None, int(got))

    world.channel_ok = world.dm_ok = True
    await world.run(_at(12, 18, 23, 59))
    later = [] if got else [(_at(12, 18, 11), "채널"), (_at(12, 18, 11), "DM")]
    assert [s for s in world.sent if s[0] > _at(12, 18)] == later


@pytest.mark.parametrize("why", ["못 찾음", "조회 실패", "보내기 실패"])
async def test_an_unsent_week_is_reported_once_on_friday_night(world, why):
    if why == "조회 실패":
        world.down = [(_at(12, 14), _at(12, 21))]
    if why == "보내기 실패":
        world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
        world.channel_ok = world.dm_ok = False
    world.now = _at(12, 14, 0, 0)
    await world.run(_at(12, 20, 23, 59))
    missing = [at for at, kind in world.errors if kind == "sunday_missing"]
    assert missing == [_at(12, 18, 21)]
    assert world.calls[-1] == _at(12, 20, 21)  # 일요일까지 계속 본다


async def test_a_week_sent_at_the_last_look_on_friday_is_not_reported(world):
    world.posted = [(_at(12, 18, 20, 30), _sunday(_at(12, 20)))]
    world.now = _at(12, 18, 0, 0)
    await world.run(_at(12, 20, 23, 59))
    assert [at for at, _ in world.sent] == [_at(12, 18, 21)] * 2
    assert world.errors == []


async def test_a_late_start_on_friday_night_is_still_reported(world):
    world.now = _at(12, 18, 21, 40)  # 회차가 밀려도 50분까지는 돈다
    await scheduler.run_sunday_job(world, world.deps())
    assert world.errors == [(world.now, "sunday_missing")]


async def test_nothing_is_reported_when_nobody_asked_for_the_alert(world):
    world.channels, world.people = [], []
    world.now = _at(12, 18, 0, 0)
    await world.run(_at(12, 20, 23, 59))
    assert world.calls == [] and world.errors == []


async def test_a_missed_look_runs_late_but_never_past_the_next_one():
    started = scheduler.start_scheduler(object(), object())
    late = timedelta(seconds=started.get_job("sunday").misfire_grace_time)
    scheduler.shutdown(started)
    assert timedelta(minutes=30) <= late < timedelta(hours=1)


# ── 보낸 뒤 표시를 적지 못하는 DB ──────────────────────────────────────────


async def test_a_week_that_cannot_be_marked_is_not_sent_again(world):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.now = _at(12, 18, 0, 0)
    world.mark_error = OSError("디스크 /data 가 찼음")
    await world.run(_at(12, 20, 23, 59))
    assert world.sent == [(_at(12, 18), "채널"), (_at(12, 18), "DM")]
    assert world.calls == [_at(12, 18)]  # 넥슨도 다시 부르지 않는다
    assert {kind for _, kind in world.errors} == {"internal"}  # sunday_missing 이 없다
    assert all("OSError" in d and "/data" not in d for d in world.details)


async def test_the_mark_is_written_at_the_next_look(world):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.now, world.mark_error = _at(12, 18), OSError()
    deps = world.deps()
    await scheduler.run_sunday_job(world, deps)
    assert world.week is None and len(world.sent) == 2

    world.now, world.mark_error = _at(12, 18, 11), None
    await scheduler.run_sunday_job(world, deps)
    assert world.week == "2026-W51" and len(world.sent) == 2
    assert deps.unmarked_sundays == set()

    # 다음 주는 전처럼 보낸다
    world.posted.append((_at(12, 24, 10, 0), _sunday(_at(12, 27))))
    world.now = _at(12, 24)
    await scheduler.run_sunday_job(world, deps)
    assert world.week == "2026-W52" and len(world.sent) == 4


async def test_a_week_sent_by_hand_but_not_marked_is_not_sent_by_the_job(world):
    world.posted = [(_at(12, 18, 10, 0), _sunday(_at(12, 20)))]
    world.now, world.mark_error = _at(12, 18, 9, 0), OSError()
    deps = world.deps()
    sent = await scheduler.manual_broadcast_sunday(world, deps, _event())
    assert sent == (1, 1, 1)  # 표시를 못 적어도 보낸 수를 답한다

    world.now, world.mark_error = _at(12, 18), None
    await scheduler.run_sunday_job(world, deps)
    assert world.week == "2026-W51" and len(world.sent) == 2
