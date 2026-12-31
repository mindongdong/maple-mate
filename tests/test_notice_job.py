"""run_notice_job 오케스트레이션 단위테스트 — 카테고리별 폴링·baseline·마킹→발송·에러격리.

모든 I/O(DB·넥슨·디스코드)를 페이크로 막고 제어흐름만 검증한다(test_sunday_job 과 동일 방침).
순수 로직(parse_notices·select_new·latest_id)은 그대로 통과시켜 실제 신규 판정을 함께 검증한다.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import aiohttp
import pytest

from maple_mate.bot.embeds import DATA_SOURCE
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.notification.notice_service import NoticeItem
from maple_mate.notification.service import SundayEvent


def _raw(*ids: int) -> list[dict]:
    """notice_id 만 채운 최소 raw 공지(파싱은 실제 parse_notices 가 처리)."""
    return [
        {"notice_id": i, "title": f"t{i}", "url": f"u{i}", "date": None} for i in ids
    ]


class _Nexon:
    def __init__(self, calls, notice_raw, update_raw, notice_err=None, update_err=None):
        self._calls = calls
        self._notice_raw = notice_raw
        self._update_raw = update_raw
        self._notice_err = notice_err
        self._update_err = update_err

    async def notice(self):
        self._calls.append("fetch:notice")
        if self._notice_err is not None:
            raise self._notice_err
        return self._notice_raw

    async def notice_update(self):
        self._calls.append("fetch:update")
        if self._update_err is not None:
            raise self._update_err
        return self._update_raw


def _deps(nexon):
    return type("Deps", (), {"session_factory": object(), "nexon": nexon})()


@pytest.fixture
def patched(monkeypatch):
    """notice_service DB 함수·broadcast·error_log·DM 을 페이크로 교체하고 호출을 기록한다."""
    calls: list = []
    state = {
        "channels": [(1, 100)],
        "last_ids": {},
        "dm_users": [],
        "dmed": [],
        "dms": [],
    }

    async def enabled_notice_channels(sf):
        calls.append("channels")
        return state["channels"]

    async def dm_subscriber_users(sf, kind):
        return state["dm_users"]

    async def get_last_notice_id(sf, category):
        return state["last_ids"].get(category)

    async def set_last_notice_id(sf, category, notice_id):
        calls.append(("mark", category, notice_id))

    async def broadcast_notices(bot, channels, items):
        calls.append(("broadcast", tuple(i.notice_id for i in items)))
        return len(channels)

    async def send_alert(bot, sf, user_id, **kwargs):
        state["dmed"].append(user_id)
        state["dms"].append(kwargs)
        return True

    async def record(sf, **kwargs):
        calls.append(("error_log", kwargs.get("error_type")))

    monkeypatch.setattr(
        scheduler.notice_service, "enabled_notice_channels", enabled_notice_channels
    )
    monkeypatch.setattr(scheduler.service, "dm_subscriber_users", dm_subscriber_users)
    monkeypatch.setattr(
        scheduler.notice_service, "get_last_notice_id", get_last_notice_id
    )
    monkeypatch.setattr(
        scheduler.notice_service, "set_last_notice_id", set_last_notice_id
    )
    monkeypatch.setattr(scheduler, "broadcast_notices", broadcast_notices)
    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    monkeypatch.setattr(scheduler.error_log, "record", record)
    return calls, state


async def test_new_items_are_marked_then_broadcast_per_category(patched):
    calls, state = patched
    state["last_ids"] = {"notice": 100, "notice-update": 200}
    nexon = _Nexon(calls, notice_raw=_raw(102, 101, 99), update_raw=_raw(201, 200))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == [
        "channels",
        "fetch:notice",
        ("mark", "notice", 102),  # 보내기 전에 적는다
        ("broadcast", (101, 102)),  # 100 초과만, 오름차순
        "fetch:update",
        ("mark", "notice-update", 201),
        ("broadcast", (201,)),
    ]


async def test_baseline_marks_without_broadcast(patched):
    calls, state = patched  # last_ids 비어 있음 → 두 카테고리 모두 baseline
    nexon = _Nexon(calls, notice_raw=_raw(11, 10), update_raw=_raw(20))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == [
        "channels",
        "fetch:notice",
        ("mark", "notice", 11),  # 발송 없이 최대 id 만 마킹
        "fetch:update",
        ("mark", "notice-update", 20),
    ]
    assert not any(c[0] == "broadcast" for c in calls if isinstance(c, tuple))


async def test_caught_up_does_not_rebroadcast_or_remark(patched):
    # 신규 없음(marker == last_id): 발송도 없고, 마커도 전진 안 하므로 재마킹도 없음(불필요 DB write 회피).
    calls, state = patched
    state["last_ids"] = {"notice": 11, "notice-update": 20}
    nexon = _Nexon(calls, notice_raw=_raw(11, 10), update_raw=_raw(20))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == ["channels", "fetch:notice", "fetch:update"]


async def test_marker_never_moves_backward_on_short_page(patched):
    # 일시적으로 짧은 페이지(max id < last_id): 발송 없음 + 마커 후퇴 금지(중복 재발송 방지).
    calls, state = patched
    state["last_ids"] = {"notice": 200, "notice-update": 300}
    nexon = _Nexon(calls, notice_raw=_raw(195, 194), update_raw=_raw(299))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == [
        "channels",
        "fetch:notice",
        "fetch:update",
    ]  # broadcast·mark 둘 다 없음


async def test_no_channels_skips_nexon(patched):
    calls, state = patched
    state["channels"] = []
    nexon = _Nexon(calls, notice_raw=_raw(1), update_raw=_raw(2))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == ["channels"]  # 넥슨 호출 안 함


async def test_fetch_error_isolated_to_category(patched):
    calls, state = patched  # baseline
    err = NexonAPIError("OPENAPI00001", "boom", error_class=ErrorClass.NEXON_API)
    nexon = _Nexon(calls, notice_raw=_raw(1), update_raw=_raw(20), notice_err=err)
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == [
        "channels",
        "fetch:notice",
        ("error_log", "nexon_api"),  # 공지 실패 → 마킹 안 함
        "fetch:update",
        ("mark", "notice-update", 20),  # 업데이트는 정상 진행
    ]


async def test_empty_category_does_not_mark(patched):
    calls, state = patched
    state["last_ids"] = {"notice-update": 20}
    nexon = _Nexon(calls, notice_raw=[], update_raw=_raw(21, 20))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == [
        "channels",
        "fetch:notice",  # 빈 목록 → 마킹·발송 없음
        "fetch:update",
        ("mark", "notice-update", 21),
        ("broadcast", (21,)),
    ]


# ── 개인 DM 팬아웃(ADR-0017): user distinct · 채널 0개라도 발송 · 실패 스킵 ──────


async def test_dm_fanout_to_subscriber_users(patched):
    calls, state = patched
    state["channels"] = []  # 채널 0개라도 구독자가 있으면 폴링·DM
    state["last_ids"] = {"notice": 100, "notice-update": 200}
    state["dm_users"] = [10, 20]
    nexon = _Nexon(calls, notice_raw=_raw(101), update_raw=_raw(201))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    # notice 신규 101 → user 10·20, update 신규 201 → user 10·20 = 4건(카테고리별 1회씩).
    assert state["dmed"] == [10, 20, 10, 20]


async def test_no_channels_no_subs_skips_nexon(patched):
    calls, state = patched
    state["channels"] = []
    state["dm_users"] = []
    nexon = _Nexon(calls, notice_raw=_raw(1), update_raw=_raw(2))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls == ["channels"]  # 채널·구독자 0 → 넥슨 호출 안 함


async def test_dm_ends_with_scheduler_buttons(patched):
    """공지가 두 메시지로 나뉘면 마지막에만 붙는다(#180)."""
    calls, state = patched
    state["last_ids"] = {"notice": 100, "notice-update": 200}
    state["dm_users"] = [10]
    nexon = _Nexon(calls, notice_raw=_raw(*range(101, 113)), update_raw=_raw(200))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    first, last = state["dms"]
    assert (len(first["embeds"]), len(last["embeds"])) == (10, 2)
    assert "view" not in first
    assert [(b.label, b.custom_id) for b in last["view"].children] == [
        ("스케줄러 열기", "mm:sch:open"),
        ("알림 설정", "mm:sch:open:alert"),
    ]


async def test_channel_notice_has_no_scheduler_buttons():
    sent: list[dict] = []

    async def send(**kwargs):
        sent.append(kwargs)

    bot = SimpleNamespace(get_channel=lambda channel_id: SimpleNamespace(send=send))
    item = NoticeItem(
        notice_id=1,
        title="점검",
        url="https://maplestory.nexon.com/News/Notice/1",
        date_text="오늘",
    )
    assert await scheduler.broadcast_notices(bot, [(1, 100)], [item]) == 1
    assert [set(message) for message in sent] == [{"embeds"}]


class _Channels:
    """채널마다 보내면 나는 오류. sent = 채널 → 받은 수."""

    def __init__(self, **errors: Exception) -> None:
        self.errors = {int(name[1:]): error for name, error in errors.items()}
        self.sent = {11: 0, 22: 0, 33: 0}
        self.missing: Exception | None = None  # 22 를 찾다가 나는 오류

    @property
    def rows(self) -> list[tuple[int, int]]:
        return [(1, channel_id) for channel_id in self.sent]

    def get_channel(self, channel_id: int):
        if channel_id == 22 and self.missing:
            return None

        async def send(**kwargs):
            if channel_id in self.errors:
                raise self.errors[channel_id]
            self.sent[channel_id] += 1

        return SimpleNamespace(send=send)

    async def fetch_channel(self, channel_id: int):
        raise self.missing


_TROUBLE = [
    aiohttp.ClientConnectionError(),
    TimeoutError(),
    AttributeError("send"),
    ValueError(),
]


@pytest.mark.parametrize("error", _TROUBLE, ids=lambda e: type(e).__name__)
@pytest.mark.parametrize("where", ["보내다", "찾다가"])
async def test_no_channel_stops_the_next_one(error, where):
    bot = _Channels(**({"c22": error} if where == "보내다" else {}))
    bot.missing = error if where == "찾다가" else None
    item = NoticeItem(notice_id=1, title="점검", url="", date_text="오늘")
    assert await scheduler.broadcast_notices(bot, bot.rows, [item]) == 2
    event = SundayEvent("썬데이 메이플", "", None, "오늘")
    assert await scheduler.broadcast_sunday(bot, bot.rows, [event]) == 2
    assert bot.sent == {11: 2, 22: 0, 33: 2}


async def test_no_person_stops_the_next_one(patched, monkeypatch):
    calls, state = patched
    state["last_ids"] = {"notice": 100, "notice-update": 200}
    state["dm_users"] = [10, 20]
    attempted: list[int] = []

    async def send_alert(bot, sf, user_id, **kwargs):
        attempted.append(user_id)
        raise ValueError

    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    nexon = _Nexon(calls, notice_raw=_raw(101), update_raw=_raw(201))
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert attempted == [10, 20, 10, 20]


async def test_a_job_that_stops_while_sending_does_not_repeat(patched, monkeypatch):
    calls, state = patched
    state["last_ids"] = {"notice": 100}

    async def stop(bot, channels, items):
        raise asyncio.CancelledError

    monkeypatch.setattr(scheduler, "broadcast_notices", stop)
    nexon = _Nexon(calls, notice_raw=_raw(101), update_raw=[])
    with pytest.raises(asyncio.CancelledError):
        await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert calls[-1] == ("mark", "notice", 101)


@pytest.mark.parametrize("reached", [None, "채널", "DM"])
async def test_a_notice_nobody_got_is_sent_again(patched, monkeypatch, reached):
    calls, state = patched
    state["last_ids"] = {"notice": 100}
    state["dm_users"] = [10]

    async def broadcast_notices(bot, channels, items):
        return int(reached == "채널")

    async def send_alert(bot, sf, user_id, **kwargs):
        return reached == "DM"

    monkeypatch.setattr(scheduler, "broadcast_notices", broadcast_notices)
    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    nexon = _Nexon(calls, notice_raw=_raw(102, 101), update_raw=[])
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    marks = [call[2] for call in calls if call[0] == "mark"]
    assert marks == ([102] if reached else [102, 100])


async def test_dm_failure_skips_to_next_user(patched, monkeypatch):
    calls, state = patched
    state["channels"] = []
    state["last_ids"] = {"notice": 100, "notice-update": 200}
    state["dm_users"] = [10, 20]
    attempted: list[int] = []

    async def send_alert(bot, sf, user_id, **kwargs):
        attempted.append(user_id)
        return user_id != 10  # 10 은 DM 차단

    monkeypatch.setattr(scheduler, "send_alert", send_alert)
    nexon = _Nexon(calls, notice_raw=_raw(101), update_raw=[])
    await scheduler.run_notice_job(bot=object(), deps=_deps(nexon))
    assert attempted == [10, 20]  # 차단된 10 이후에도 20 시도


# ── build_notice_embeds: 제목 + 링크 + 등록일 (scheduler 렌더 헬퍼) ───────────


def test_build_embeds_maps_title_url_date():
    [embed] = scheduler.build_notice_embeds(
        [
            NoticeItem(
                notice_id=1,
                title="정기 점검",
                url="https://maplestory.nexon.com/News/Notice/1",
                date_text="2026-01-15 10:00",
            )
        ]
    )
    assert embed.title == "🍄 정기 점검"  # 마스코트(미동기화 = 대체, ADR-0029)
    assert embed.url == "https://maplestory.nexon.com/News/Notice/1"
    assert embed.description == "2026-01-15 10:00"
    assert embed.footer.text == DATA_SOURCE  # 넥슨 출처표시(제6조④)


def test_build_embeds_url_none_when_empty():
    [embed] = scheduler.build_notice_embeds(
        [NoticeItem(notice_id=1, title="t", url="", date_text="d")]
    )
    assert embed.url is None
