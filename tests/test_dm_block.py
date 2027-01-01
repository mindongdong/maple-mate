"""DM 이 막힌 사람의 정기 알림 멈추기 (#131) — 멈추는 오류와 아닌 오류, 다시 켜기.

누가 대상에서 빠지는지와 저장은 `tests/db/test_send_stops.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

from types import SimpleNamespace

import aiohttp
import discord
import pytest

from maple_mate.bot import dm as bot_dm
from maple_mate.bot import texts
from maple_mate.bot.dm import Delivery
from maple_mate.notification import dm, scheduler, service
from maple_mate.notification.notice_service import NoticeItem

from .test_news_exceptions import http_error

ME, FRIEND = 9, 7

BLOCKED = {"받지 않음": http_error(discord.Forbidden, 403, 50007)}
NO_SERVER = http_error(discord.Forbidden, 403, 50278)
# 받는 사람의 일이 아닌 것. 이것으로 멈추면 모두의 알림이 한꺼번에 꺼질 수 있다
PASSING = {
    "500": http_error(discord.DiscordServerError, 500, 0),
    "503": http_error(discord.DiscordServerError, 503, 0),
    "429": http_error(discord.HTTPException, 429, 0),
    "시간 초과": TimeoutError(),
    "끊김": aiohttp.ServerDisconnectedError(),
    "앞단의 403": discord.Forbidden(SimpleNamespace(status=403, reason="x"), "<html>"),
    "DM 을 너무 빨리 엶": http_error(discord.Forbidden, 403, 40003),
    "스팸 표시": http_error(discord.Forbidden, 403, 20026),
    "함께 있는 서버 없음": NO_SERVER,
}


class Bot:
    """errors 의 유저에게는 그 오류가 난다. cached = 유저가 캐시에 있는지, guilds = 함께 있는 서버."""

    def __init__(self, errors=None, *, cached=True, guilds=("서버",)) -> None:
        self.errors, self.cached, self.guilds = errors or {}, cached, guilds
        self.tried: list[int] = []
        self.dms: list[tuple[int, dict]] = []

    def get_user(self, user_id):
        return self._user(user_id) if self.cached else None

    async def fetch_user(self, user_id):
        self.tried.append(user_id)
        raise self.errors[user_id]

    def _user(self, user_id):
        async def send(**kwargs):
            self.tried.append(user_id)
            if user_id in self.errors:
                raise self.errors[user_id]
            self.dms.append((user_id, kwargs))

        return SimpleNamespace(send=send, mutual_guilds=list(self.guilds))


@pytest.fixture
def apart(monkeypatch) -> set[int]:
    """함께 있는 서버가 없어 못 보냈다는 표시가 있는 유저 (#283)."""
    users: set[int] = set()

    async def mark_apart(sf, user_id):
        users.add(user_id)

    async def clear_apart(sf, user_id):
        users.discard(user_id)

    monkeypatch.setattr(service, "mark_apart", mark_apart)
    monkeypatch.setattr(service, "clear_apart", clear_apart)
    return users


@pytest.fixture
def blocked(monkeypatch, apart) -> set[int]:
    """멈춘 유저."""
    users: set[int] = set()

    async def block_dm(sf, user_id):
        users.add(user_id)

    async def unblock_dm(sf, user_id):
        users.discard(user_id)

    monkeypatch.setattr(service, "block_dm", block_dm)
    monkeypatch.setattr(service, "unblock_dm", unblock_dm)
    return users


# ── 멈추는 오류 ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("error", BLOCKED.values(), ids=BLOCKED)
async def test_someone_who_does_not_take_dms_is_stopped(blocked, error):
    bot = Bot({ME: error})
    assert await dm.send_alert(bot, "DB", ME, content="알림") is False
    assert blocked == {ME}


@pytest.mark.parametrize("cached", [True, False], ids=["보낼 때", "찾을 때"])
@pytest.mark.parametrize("error", PASSING.values(), ids=PASSING)
async def test_a_passing_error_stops_nobody(blocked, error, cached):
    bot = Bot({ME: error}, cached=cached)
    assert await dm.send_alert(bot, "DB", ME, content="알림") is False
    assert blocked == set() and bot.tried == [ME]


async def test_someone_who_shares_no_server_is_not_stopped(blocked):
    """봇을 내보냈거나 다른 토큰의 봇이면 모두에게 못 보낸다. 본인이 막은 것이 아니다."""
    bot = Bot({ME: BLOCKED["받지 않음"]}, guilds=())
    assert await dm.send_alert(bot, "DB", ME, content="알림") is False
    assert blocked == set() and bot.tried == [ME]


async def test_a_sent_alert_stops_nobody(blocked):
    bot = Bot()
    assert await dm.send_alert(bot, "DB", ME, content="알림") is True
    assert bot.dms == [(ME, {"content": "알림"})] and blocked == set()


@pytest.mark.parametrize("error", [*BLOCKED.values(), PASSING["시간 초과"]])
async def test_other_dms_do_not_stop_the_alerts(blocked, error):
    """키 안내처럼 정기 알림이 아닌 DM."""
    assert await bot_dm.send_dm(Bot({ME: error}), ME, content="키 안내") is False
    assert blocked == set()


# ── 함께 있는 서버가 없어 못 보낸 것 (#283) ──────────────────────────────────

NOT_TOLD = {name: e for name, e in PASSING.items() if e is not NO_SERVER}


@pytest.mark.parametrize(
    ("error", "guilds"),
    [(NO_SERVER, ()), (NO_SERVER, ("서버",)), (BLOCKED["받지 않음"], ())],
    ids=["50278", "50278, 캐시에는 서버", "50007, 서버 없음"],
)
async def test_someone_who_shares_no_server_is_marked(blocked, apart, error, guilds):
    apart.add(FRIEND)
    for _ in range(2):  # 다음 회차에도 보내 본다
        bot = Bot({ME: error}, guilds=guilds)
        assert await dm.send_alert(bot, "DB", ME, content="알림") is False
        assert bot.tried == [ME] and blocked == set()
    assert apart == {ME, FRIEND}


async def test_an_alert_that_arrives_removes_the_mark(blocked, apart):
    apart |= {ME, FRIEND}
    assert await dm.send_alert(Bot(guilds=()), "DB", ME, content="알림") is True
    assert apart == {FRIEND}


@pytest.mark.parametrize("marked", [True, False])
@pytest.mark.parametrize("error", [*NOT_TOLD.values(), BLOCKED["받지 않음"]])
async def test_other_failures_leave_the_mark_alone(blocked, apart, error, marked):
    apart |= {ME} if marked else set()
    assert await dm.send_alert(Bot({ME: error}), "DB", ME, content="알림") is False
    assert apart == ({ME} if marked else set())
    assert blocked == ({ME} if error is BLOCKED["받지 않음"] else set())


async def test_other_dms_do_not_mark(apart):
    assert await bot_dm.send_dm(Bot({ME: NO_SERVER}), ME, content="키 안내") is False
    assert apart == set()


async def test_an_alert_counts_as_sent_when_the_mark_stays(monkeypatch, caplog):
    async def broken(*args):
        raise RuntimeError("비밀")

    monkeypatch.setattr(service, "clear_apart", broken)
    assert await dm.send_alert(Bot(), "DB", ME, content="알림") is True
    assert "RuntimeError" in caplog.text and "비밀" not in caplog.text


# ── 공지와 썬데이 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("error", [BLOCKED["받지 않음"], *PASSING.values()])
async def test_one_failure_does_not_stop_the_next_person(blocked, error):
    """한 사람 때문에 잡이 죽으면 표시가 남지 않아 모두가 같은 공지를 또 받는다."""
    bot, deps = Bot({ME: error}), SimpleNamespace(session_factory="DB")
    item = NoticeItem(notice_id=1, title="점검", url="https://x/1", date_text="오늘")
    embeds = scheduler.build_notice_embeds([item] * 11)
    assert await scheduler._dm_embeds(bot, deps, [ME, FRIEND], embeds) == 1
    assert bot.tried == [ME, FRIEND, FRIEND]  # 막힌 사람에게 나머지를 또 보내지 않는다


async def test_failing_to_write_the_stop_does_not_stop_the_next_person(
    monkeypatch, caplog
):
    async def broken(*args):
        raise RuntimeError("비밀")

    monkeypatch.setattr(service, "block_dm", broken)
    bot, deps = Bot({ME: BLOCKED["받지 않음"]}), SimpleNamespace(session_factory="DB")
    embeds = [discord.Embed(title="공지")]
    assert await scheduler._dm_embeds(bot, deps, [ME, FRIEND], embeds) == 1
    assert "RuntimeError" in caplog.text and "비밀" not in caplog.text


# ── 다시 켜기 ───────────────────────────────────────────────────────────────


async def test_resuming_sends_one_dm_and_then_unblocks(blocked, apart):
    blocked |= {ME, FRIEND}
    apart |= {ME, FRIEND}
    bot = Bot()
    assert await dm.resume(bot, "DB", ME) is Delivery.SENT
    assert blocked == apart == {FRIEND}  # 갔으니 못 보냈다고 말하지 않는다
    [(user_id, message)] = bot.dms
    assert user_id == ME and message["embed"].description == "알림을 다시 켰어요"
    [button] = message["view"].children
    assert (button.label, button.custom_id) == ("스케줄러 열기", "mm:sch:open")


@pytest.mark.parametrize(
    ("error", "delivery", "text"),
    [
        (BLOCKED["받지 않음"], Delivery.BLOCKED, texts.SCHEDULER_DM_FAILED),
        (NO_SERVER, Delivery.APART, texts.ALERT_APART),
        (PASSING["500"], Delivery.FAILED, texts.BROKEN),
        (PASSING["시간 초과"], Delivery.FAILED, texts.BROKEN),
    ],
)
async def test_a_dm_that_does_not_arrive_keeps_the_stop(blocked, error, delivery, text):
    blocked.add(ME)
    assert await dm.resume(Bot({ME: error}), "DB", ME) is delivery
    assert blocked == {ME}
    assert dm.resume_answer(delivery).description == text
