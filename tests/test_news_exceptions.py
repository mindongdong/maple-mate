"""소식을 보낼 수 없거나 값이 늦을 때 (#131) — 멈추거나 건너뛰고, 같은 소식이 겹치거나 빠지지 않는다.

DB·넥슨·디스코드는 `test_news_headcount.py` 의 가짜다. 멈춤을 저장하는 SQL 은 `tests/db/test_send_stops.py` 가
실제 Postgres 에서 본다.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from types import SimpleNamespace

import aiohttp
import discord
import pytest

from maple_mate.news import broadcast, messages, service
from maple_mate.news.rules import Entry
from maple_mate.registration.realm import Realm

from .test_news_enhance_job import BOTH
from .test_news_headcount import DAY, ELEVEN, QUARTER, TEN, _Town

STAR = "민지 님이 22성에 성공했어요"
OVERTAKE = "하늘 님이 민지 님의 경험치를 앞질렀어요"


def http_error(kind, status: int, code: int):
    response = SimpleNamespace(status=status, reason="x")
    return kind(response, {"code": code, "message": "x"})


# 다시 보내도 같은 것 → 채널을 멈춘다
CLOSED = {
    "채널 없음": http_error(discord.NotFound, 404, 10003),
    "볼 수 없음": http_error(discord.Forbidden, 403, 50001),
    "권한 없음": http_error(discord.Forbidden, 403, 50013),
}
# 일시 장애와 봇 쪽의 제한 → 멈추지 않는다
PASSING = {
    "500": http_error(discord.DiscordServerError, 500, 0),
    "503": http_error(discord.DiscordServerError, 503, 0),
    "429": http_error(discord.HTTPException, 429, 0),
    "시간 초과": TimeoutError(),
    "끊김": aiohttp.ServerDisconnectedError(),
    "앞단의 403": discord.Forbidden(SimpleNamespace(status=403, reason="x"), "<html>"),
    "앞단의 404": discord.NotFound(SimpleNamespace(status=404, reason="x"), "<html>"),
    "스팸 표시": http_error(discord.Forbidden, 403, 20026),
}


class _Channel:
    """진짜 채널처럼 서버와 봇의 권한이 있다. fail 이 있으면 보낼 때 난다."""

    def __init__(self, id: int, fail=None, denied=()) -> None:
        self.id, self.fail, self.denied = id, fail, denied
        self.guild = SimpleNamespace(me="메이트")
        self.tried, self.sent = 0, []

    def permissions_for(self, member):
        granted = discord.Permissions.all()
        granted.update(**dict.fromkeys(self.denied, False))
        return granted

    async def send(self, **kwargs):
        self.tried += 1
        if self.fail:
            raise self.fail
        self.sent.append(kwargs)


class _Trouble(_Town):
    """서버 9의 소식 채널 9. places 에서 빼면 지워진 채널이고, 찾을 때 missing 이 난다."""

    def __init__(self, monkeypatch, count: int = 2) -> None:
        _Town.__init__(self, monkeypatch, count)
        self.places = {9: _Channel(9), 90: _Channel(90)}
        self.sent = {id: channel.sent for id, channel in self.places.items()}
        self.missing: Exception = CLOSED["채널 없음"]
        self.asked: list[int] = []
        self.stops: list[tuple[int, int]] = []

        async def stop_channel(sf, guild_id, channel_id):
            self.stops.append((guild_id, channel_id))
            self.channels.remove((guild_id, channel_id))
            if not self.channels:
                self.state, self.pairs, self.pending = {}, {}, []

        async def fetch_channel(channel_id):
            self.asked.append(channel_id)
            raise self.missing

        self.fetch_channel = fetch_channel
        monkeypatch.setattr(service, "stop_channel", stop_channel)

    async def run(self, now: datetime):
        self.now = now
        bot = SimpleNamespace(
            get_guild=self._guild,
            get_channel=self.places.get,
            fetch_channel=self.fetch_channel,
        )
        await broadcast.run_news_job(bot, self.deps)

    async def started(self) -> datetime:
        """첫 확인을 마쳤다. 다음 확인의 시각."""
        assert await self.news(ELEVEN) == []
        return ELEVEN + QUARTER

    def asks(self) -> int:
        """넥슨을 부른 수."""
        return self.nexon.calls.total()


@pytest.fixture
def town(monkeypatch) -> _Trouble:
    return _Trouble(monkeypatch)


# ── 소식 채널 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("error", CLOSED.values(), ids=CLOSED)
@pytest.mark.parametrize("when", ["찾을 때", "보낼 때"])
async def test_a_closed_channel_stops_at_once(town, error, when):
    now = await town.started()
    town.success(1, now)
    if when == "찾을 때":
        town.missing = error
        del town.places[9]
    else:
        town.places[9].fail = error
    await town.run(now)
    assert town.stops == [(9, 9)]

    asks, asked = town.asks(), list(town.asked)
    town.success(1, now + QUARTER)
    await town.run(now + QUARTER)
    assert town.asks() == asks and town.asked == asked  # 조회도 발송도 없다
    assert town.stops == [(9, 9)]


@pytest.mark.parametrize("error", PASSING.values(), ids=PASSING)
@pytest.mark.parametrize("when", ["찾을 때", "보낼 때"])
async def test_a_passing_error_costs_one_message_and_nothing_else(town, error, when):
    now = await town.started()
    town.success(1, now)
    channel = town.places[9]
    if when == "찾을 때":
        town.missing = error
        del town.places[9]
    else:
        channel.fail = error
    await town.run(now)
    assert town.stops == [] and channel.sent == []

    town.places[9], channel.fail = channel, None
    assert await town.news(now + QUARTER) == []  # 놓친 소식을 되풀이하지 않는다
    town.success(1, now + 2 * QUARTER)
    assert await town.news(now + 2 * QUARTER) == [STAR]


@pytest.mark.parametrize(
    "denied", ["view_channel", "send_messages", "embed_links", "attach_files"]
)
async def test_a_missing_permission_is_seen_before_sending(town, denied):
    """링크 첨부만 없으면 디스코드는 오류 없이 글을 뺀 메시지를 올린다."""
    now = await town.started()
    town.places[9].denied = (denied,)
    town.success(1, now)
    await town.run(now)
    assert town.places[9].tried == 0 and town.stops == [(9, 9)]


async def test_an_unknown_role_of_the_bot_is_not_a_missing_permission(town):
    now = await town.started()
    town.places[9].guild.me = None
    town.success(1, now)
    assert await town.news(now) == [STAR]


class _Thread(_Channel, discord.Thread):
    """옛 명령으로 스레드에 켠 소식."""


@pytest.mark.parametrize(("denied", "fine"), [("send_messages", 1), ("embed_links", 0)])
async def test_a_thread_does_not_need_the_permission_of_its_channel(town, denied, fine):
    now = await town.started()
    town.places[9] = _Thread(9, denied=(denied,))
    town.success(1, now)
    await town.run(now)
    assert len(town.places[9].sent) == fine and len(town.stops) == 1 - fine


async def test_one_closed_channel_does_not_stop_the_other(town):
    """여러 곳에 켠 옛 설정."""
    now = await town.started()
    town.channels = [(9, 9), (9, 90)]
    town.places[9].fail = CLOSED["권한 없음"]
    for at in (now, now + QUARTER):
        town.success(1, at)
        await town.run(at)
    assert town.stops == [(9, 9)] and town.places[9].tried == 1
    assert len(town.places[90].sent) == 2


async def test_failing_to_write_the_stop_does_not_stop_the_other(town, monkeypatch):
    async def broken(*args):
        raise RuntimeError("DB")

    monkeypatch.setattr(service, "stop_channel", broken)
    now = await town.started()
    town.channels = [(9, 9), (9, 90)]
    town.places[9].fail = CLOSED["권한 없음"]
    town.success(1, now)
    await town.run(now)
    assert len(town.places[90].sent) == 1


async def test_picking_a_channel_again_starts_with_a_first_check(town):
    now = await town.started()
    town.places[9].fail = CLOSED["권한 없음"]
    town.success(1, now)
    await town.run(now)
    town.nexon.level["o2"] = 251.0  # 멈춘 동안의 역전
    town.success(1, now + QUARTER)
    await town.run(now + QUARTER)

    town.places[9].fail, town.channels = None, [(9, 9)]
    now += 2 * QUARTER
    assert await town.news(now) == []
    town.nexon.level["o1"] = 252.0
    assert await town.news(now + QUARTER) == ["민지 님이 하늘 님의 경험치를 앞질렀어요"]


async def test_news_without_a_card_still_makes_sense(town, monkeypatch):
    """그림을 못 받아도 누가 무엇을 했는지 본문만으로 안다."""

    async def no_card(*args, **kwargs):
        return None

    monkeypatch.setattr(messages, "_render", no_card)
    now = await town.started()
    town.nexon.level["o2"] = 251.0
    await town.run(now)
    town.success(1, now + QUARTER)
    await town.run(now + QUARTER)
    race, star = town.places[9].sent
    assert race["files"] == star["files"] == []
    title, _, numbers, _ = race["content"].split("\n")
    assert title == "**하늘 님이 민지 님의 경험치를 앞질렀어요**"
    assert re.fullmatch(r"하늘 Lv\.251 \(0%\) · 민지 Lv\.\d+ \(\d+%\)", numbers)
    title, item, *_ = star["content"].split("\n")
    assert title == f"**{STAR}**" and item.startswith("장비")


async def test_daily_news_stops_the_same_way(town):
    await town.started()
    assert await town.news(TEN - DAY) == []
    town.nexon.level["o1"] = 285.2
    town.places[9].fail = CLOSED["권한 없음"]
    await town.run(TEN)
    assert town.stops == [(9, 9)] and town.pending == []


# ── 그 사이 빠진 사람 ───────────────────────────────────────────────────────


def _while_nexon_answers(town, monkeypatch, change) -> None:
    """넥슨의 답을 기다리는 사이에 일어난 일."""
    fetch = service.fetch_feats

    async def slow(*args):
        found = await fetch(*args)
        change()
        return found

    monkeypatch.setattr(service, "fetch_feats", slow)


def _leave(town) -> None:
    del town.switches[9][2]


def _leave_the_server(town) -> None:
    del town.names[9][2]


def _lose_the_members(town) -> None:
    town.unready.add(9)


@pytest.mark.parametrize("gone", [_leave, _leave_the_server])
async def test_someone_who_left_while_we_asked_is_not_in_the_news(
    town, monkeypatch, gone
):
    now = await town.started()
    town.nexon.level["o2"] = 251.0  # 하늘이 앞지르고 22성에도 성공했다
    town.success(2, now)
    town.success(1, now)
    _while_nexon_answers(town, monkeypatch, lambda: gone(town))
    assert await town.news(now) == [STAR]
    assert "하늘" not in town.places[9].sent[-1]["content"]
    assert "o2" not in town.state[9, Realm.MAIN]


async def test_the_first_check_after_coming_back_is_quiet(town):
    now = await town.started()
    _leave(town)
    town.nexon.level["o2"] = 251.0
    assert await town.news(now) == []
    town.switches[9][2] = BOTH
    assert await town.news(now + QUARTER) == []
    town.nexon.level["o1"] = 252.0
    assert await town.news(now + 2 * QUARTER) == [
        "민지 님이 하늘 님의 경험치를 앞질렀어요"
    ]


async def test_someone_who_joined_while_we_asked_waits_for_the_next_check(
    town, monkeypatch
):
    now = await town.started()
    town.nexon.level["o2"] = 251.0
    _while_nexon_answers(
        town, monkeypatch, lambda: town.switches[9].setdefault(3, BOTH)
    )
    assert await town.news(now) == [OVERTAKE]
    assert set(town.state[9, Realm.MAIN]) == {"o1", "o2"}


async def test_a_lost_member_list_is_not_everyone_leaving(town, monkeypatch):
    """다시 연결되는 중이면 멤버가 비어 보인다. 기억을 지우지 않고 다음 회차에 본다."""
    now = await town.started()
    town.nexon.level["o2"] = 251.0
    _while_nexon_answers(town, monkeypatch, lambda: _lose_the_members(town))
    assert await town.news(now) == []
    assert set(town.state[9, Realm.MAIN]) == {"o1", "o2"}
    town.unready.clear()
    monkeypatch.setattr(service, "fetch_feats", _nothing)
    assert await town.news(now + QUARTER) == [OVERTAKE]


async def test_a_server_in_a_discord_outage_rests(town, monkeypatch):
    """장애 중인 서버의 채널은 없는 것처럼 답할 수 있다. 그 오류로 멈추지 않는다."""
    now = await town.started()
    make, town.down = town._guild, True

    def guild(guild_id):
        found = make(guild_id)
        found.unavailable = town.down
        return found

    monkeypatch.setattr(town, "_guild", guild)
    town.nexon.level["o2"] = 251.0
    channel, town.places[9].fail = town.places[9], CLOSED["채널 없음"]
    assert await town.news(now) == []
    assert town.stops == [] and channel.tried == 0
    town.down, channel.fail = False, None
    assert await town.news(now + QUARTER) == [OVERTAKE]


async def _nothing(*args):
    return {}, {}


async def test_trouble_reading_the_members_again_is_only_that_server(
    town, monkeypatch, caplog
):
    now = await town.started()
    town.nexon.level["o2"] = 251.0

    async def broken(*args):
        raise RuntimeError("DB")

    real = broadcast.still_here
    monkeypatch.setattr(broadcast, "still_here", broken)
    assert await town.news(now) == []
    assert "소식 대상 다시 읽기 실패 (guild=9)" in caplog.text
    monkeypatch.setattr(broadcast, "still_here", real)
    assert await town.news(now + QUARTER) == [OVERTAKE]


async def test_someone_who_left_is_not_in_the_daily_news(town):
    await town.news(TEN - DAY)
    town.nexon.level |= {"o1": 285.2, "o2": 285.1}
    town.unready.add(9)  # 판정은 했는데 보내지 못해 줄이 남았다
    assert await town.news(TEN) == []
    assert {feat.ocid for feat in town.pending} == {"o1", "o2"}
    town.unready.clear()
    _leave_the_server(town)
    [said] = await town.news(TEN + DAY)
    assert "민지" in said and "하늘" not in said


# ── 넥슨 데이터 지연 ────────────────────────────────────────────────────────


async def test_an_old_level_is_neither_news_nor_saved(town):
    now = await town.started()
    town.nexon.level["o2"] = 251.2
    assert await town.news(now) == [OVERTAKE]
    town.nexon.level["o2"] = 248.5  # 하루 전의 값이 돌아왔다
    assert await town.news(now + DAY) == []
    assert town.state[9, Realm.MAIN]["o2"] == Entry(251, 251.2)
    town.nexon.level["o2"] = 251.3
    assert await town.news(now + DAY + QUARTER) == []


async def test_a_legendary_that_arrives_late_comes_once(town):
    at = await town.started()
    assert await town.news(at) == []
    now = at + 2 * QUARTER
    town.legend(1, at=now - timedelta(minutes=29))  # 넥슨에 30분 늦게 들어왔다
    assert await town.news(now) == ["민지 님이 레전드리를 띄웠어요"]
    assert await town.news(now + QUARTER) == []


async def test_a_missing_union_goes_to_the_next_day(town, monkeypatch):
    unions = {"o1": 7900}

    async def fetch_unions(deps, targets):
        return dict(unions)

    monkeypatch.setattr(service, "fetch_unions", fetch_unions)
    await town.news(TEN - DAY)
    unions.clear()  # 전날 값이 아직 준비 전이다
    town.nexon.level["o1"] = 285.2
    said = (await town.news(TEN))[-1]
    assert "Lv.285" in said
    unions["o1"] = 8100
    [said] = await town.news(TEN + DAY)
    assert "유니온 8,000" in said and "Lv." not in said


async def test_changes_during_an_outage_are_one_message(town):
    now = await town.started()
    values = dict(town.nexon.level)
    town.nexon.level.clear()
    for _ in range(3):
        assert await town.news(now) == []
        now += QUARTER
    town.nexon.level = values | {"o2": 251.0}
    assert await town.news(now) == [OVERTAKE]
    assert await town.news(now + QUARTER) == []
