"""주간 경험치 그래프 (#269) — 월요일 10시 잡 뒤에 한 번, 놓친 주, 쉬는 주. DB·넥슨·디스코드는 가짜다.

끝낸 주를 적는 SQL 은 `tests/db/test_weekly_graph.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import io
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot import leaderboard_image
from maple_mate.leaderboard import broadcast
from maple_mate.leaderboard import service as exp
from maple_mate.news import broadcast as news
from maple_mate.news import service
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .news_helpers import news_in

pytestmark = pytest.mark.usefixtures("challengers_enabled")

MONDAY = datetime(2027, 1, 11, 10, 0, 5, tzinfo=KST)
DAY = timedelta(days=1)
TITLE = "지난 7일 동안 친구들이 오른 모습이에요"
CHALLENGER = "챌린저스3"


def _http(kind, status, code):
    body = {"code": code, "message": "-"}
    return kind(SimpleNamespace(status=status, reason="-"), body)


class World:
    """소식 채널을 켠 서버 9에 두 사람이 참여했다. run(시각)이 10시 잡을 한 번 돌린다."""

    def __init__(self, monkeypatch) -> None:
        self.now = MONDAY
        self.joined = {9: [1, 2]}
        self.world: dict[int, str] = {}
        self.gain = {uid: 0.1 for uid in range(1, 13)}  # 하루에 오르는 레벨
        self.since = date(2026, 1, 1)  # 캐릭터를 만든 날
        self.down = False  # 넥슨 장애
        self.live_down: set[int] = set()  # 지금 값만 받지 못하는 사람
        self.unready: set[int] = set()
        self.fail: dict[int, Exception] = {}
        self.channels = {9: 9}
        self.stopped: list[int] = []
        self.marks: dict[int, tuple[bool, date | None]] = {}
        self.snaps: dict[tuple[str, date], tuple[int, float]] = {}
        self.sent: dict[int, list[dict]] = {}
        self.graphs: list[leaderboard_image.Graph] = []
        self.motion = True
        self.during = lambda: None  # 지금 레벨을 받는 사이에 생기는 일

        async def upsert(sf, *, ocid, snapshot_date, character_level, exp_rate, **_):
            self.snaps[ocid, snapshot_date] = character_level, exp_rate

        async def existing(sf, user_id, ocid, dates):
            return {d for d in dates if (ocid, d) in self.snaps}

        async def snapshots_on(sf, ocids, day, realm=None):
            return [
                SimpleNamespace(ocid=o, character_level=level, exp_rate=rate)
                for o in ocids
                if (found := self.snaps.get((o, day)))
                for level, rate in [found]
            ]

        async def history(sf, labels, dates, *, realm=None):
            def point(ocid, day):
                found = self.snaps.get((ocid, day))
                return found and found[0] + found[1] / 100

            return {o: [(d, point(o, d)) for d in dates] for o in labels}

        async def record(*args, **kwargs):
            """error_log 에 적지 않는다."""

        for name, fake in {
            "_upsert_snapshot": upsert,
            "_existing_dates": existing,
            "snapshots_on": snapshots_on,
            "history_progress": history,
        }.items():
            monkeypatch.setattr(exp, name, fake)
        monkeypatch.setattr(exp.error_log, "record", record)

        async def everyone(sf):
            users = {uid for users in self.joined.values() for uid in users}
            return [self._target(uid) for uid in sorted(users)]

        async def participant_ids(sf, guild_id):
            return self.joined[guild_id]

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            return [
                self._target(uid)
                for uid in user_ids
                if (uid in self.world) is (realm is Realm.CHALLENGERS)
            ]

        async def enabled_channels(sf, guild_id=None):
            return [*self.channels.items()]

        async def stop_channel(sf, guild_id, channel_id):
            self.stopped.append(guild_id)

        async def count(sf, item, n=1):
            self.counted += n

        async def graph_state(sf, guild_id):
            return self.marks.get(guild_id, (True, None))

        async def end_graph_week(sf, guild_id, week):
            on, done = self.marks.get(guild_id, (True, None))
            self.marks[guild_id] = on, week
            return on and done != week

        self.counted = 0
        monkeypatch.setattr(broadcast, "get_all_character_targets", everyone)
        monkeypatch.setattr(broadcast, "get_representatives", everyone)
        monkeypatch.setattr(news, "participant_ids", participant_ids)
        monkeypatch.setattr(news, "get_targets", get_targets)
        monkeypatch.setattr(service, "enabled_channels", enabled_channels)
        monkeypatch.setattr(service, "stop_channel", stop_channel)
        monkeypatch.setattr(news.metrics, "count", count)
        monkeypatch.setattr(broadcast, "graph_state", graph_state)
        monkeypatch.setattr(broadcast, "end_graph_week", end_graph_week)

        async def no_prune(*args):
            raise AssertionError("소식 기억을 지우면 안 된다")

        monkeypatch.setattr(service, "prune", no_prune)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.now.astimezone(tz)

        monkeypatch.setattr(broadcast, "datetime", Clock)
        monkeypatch.setattr(exp, "datetime", Clock)

        class Graph(leaderboard_image.Graph):
            def __init__(graph, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.graphs.append(graph)

        monkeypatch.setattr(leaderboard_image, "Graph", Graph)

    def _target(self, uid):
        world = self.world.get(uid, "스카니아")
        return Target(None, uid, f"닉{uid}", f"o{uid}", world)

    async def character_basic(self, ocid, date_iso=None, *, fresh=False):
        uid = int(ocid[1:])
        if date_iso is None:
            self.during()
        day = date.fromisoformat(date_iso) if date_iso else self.now.date()
        gone = day < self.since or (date_iso is None and uid in self.live_down)
        if self.down or gone:
            raise NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)
        days = (day - date(2026, 12, 1)).days
        level, rate = divmod(290 - uid + self.gain[uid] * days, 1)
        return {"character_level": int(level), "character_exp_rate": f"{rate * 100}"}

    # ── 디스코드 ──

    def get_guild(self, guild_id):
        async def chunk():
            raise TimeoutError

        def get_member(uid):
            if uid in self.joined[guild_id]:
                return SimpleNamespace(display_name=f"별명{uid}")
            return None

        ready = guild_id not in self.unready
        return SimpleNamespace(
            id=guild_id, chunked=ready, chunk=chunk, get_member=get_member
        )

    def get_channel(self, channel_id):
        async def send(**message):
            if channel_id in self.fail:
                raise self.fail[channel_id]
            self.sent.setdefault(channel_id, []).append(message)

        return SimpleNamespace(id=channel_id, send=send)

    async def run(self, now=MONDAY) -> dict[int, list[str]]:
        """이번에 채널마다 올라온 메시지의 글."""
        self.now, self.sent, self.graphs = now, {}, []
        config = SimpleNamespace(card_motion=self.motion)
        deps = SimpleNamespace(session_factory=object(), nexon=self, config=config)
        await broadcast.run_exp_snapshot_job(self, deps)
        return {
            channel: ["\n".join(filter(None, news_in(m)[0])) for m in messages]
            for channel, messages in self.sent.items()
        }

    def names(self, i=0) -> list[str]:
        return [entry.name for entry in self.graphs[i].entries]


@pytest.fixture
def world(monkeypatch):
    return World(monkeypatch)


# ── 한 주에 한 번 ───────────────────────────────────────────────────────────


async def test_monday_posts_the_last_seven_days_once(world):
    assert await world.run() == {9: [TITLE]}
    [message] = world.sent[9]
    as_of = int(MONDAY.timestamp())
    assert message["content"].endswith(f"\n-# <t:{as_of}:R> 기준 · NEXON Open API")
    assert "embeds" not in message and message["silent"] is True
    buttons = {b.label: b.custom_id for b in message["view"].children}
    assert [*buttons.items()] == [
        ("비교하기", "mm:compare:level:main"),
        ("30일 보기", "mm:graph:main:30:0:news"),
        ("내 설정", "mm:me:home"),
    ]
    [file] = message["files"]
    assert file.filename == "exp_graph.gif"
    image = Image.open(io.BytesIO(file.fp.read()))
    assert image.n_frames == 21 and "loop" not in image.info

    [graph] = world.graphs
    assert [e.name for e in graph.entries] == ["별명1", "별명2"]
    assert not any(e.mine or e.challengers for e in graph.entries)
    days = [day for day, _ in graph.entries[0].points]
    assert days == [date(2027, 1, 4) + i * DAY for i in range(8)]
    assert None not in [value for _, value in graph.entries[0].points]
    assert (graph.period, graph.challengers, graph.stale) == (7, False, False)
    assert world.counted == 1

    # 같은 날 다시 돌거나 다른 날의 잡이 돌아도 다음 주까지 조용하다
    for later in (timedelta(minutes=20), *(i * DAY for i in range(1, 7))):
        assert await world.run(MONDAY + later) == {}
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


async def test_a_job_missed_on_monday_is_made_up_on_tuesday(world):
    await world.run(MONDAY - 7 * DAY)
    assert await world.run(MONDAY + DAY) == {9: [TITLE]}
    assert await world.run(MONDAY + 2 * DAY) == {}
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


async def test_paused_news_waits_like_a_missed_job(world, turn_off):
    """기록은 그대로 하고, 그 주를 끝낸 것으로 적지 않는다."""
    await world.run(MONDAY - 7 * DAY)
    turn_off("news")
    assert await world.run() == {} and world.marks == LAST_WEEK
    assert ("o1", MONDAY.date() - DAY) in world.snaps
    turn_off()
    assert await world.run(MONDAY + DAY) == {9: [TITLE]}


LAST_WEEK = {9: (True, MONDAY.date() - 7 * DAY)}


@pytest.mark.parametrize(("late", "posted"), [(1, True), (2, True), (3, False)])
async def test_nobodys_record_of_yesterday_waits_until_wednesday(world, late, posted):
    world.down = True
    for day in range(late):
        assert await world.run(MONDAY + day * DAY) == {}
    assert world.marks == LAST_WEEK
    world.down = False
    expected = {9: [TITLE]} if posted else {}
    assert await world.run(MONDAY + late * DAY) == expected
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


@pytest.mark.parametrize("first", range(1, 7))
async def test_a_server_seen_first_mid_week_starts_on_monday(world, first):
    """일요일에 배포해도 이틀 이어서 올리지 않는다."""
    assert await world.run(MONDAY + first * DAY) == {}
    assert world.marks[9] == (True, MONDAY.date())
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


async def test_without_motion_the_picture_is_still(world):
    world.motion = False
    await world.run()
    [file] = world.sent[9][0]["files"]
    assert file.filename == "exp_graph.png"
    assert Image.open(io.BytesIO(file.fp.read())).format == "PNG"


async def test_a_name_that_can_not_be_drawn_becomes_the_character(world):
    await world.run()
    assert [entry.character for entry in world.graphs[0].entries] == ["닉1", "닉2"]


async def test_a_failed_send_is_not_repeated(world):
    world.fail[9] = _http(discord.DiscordServerError, 500, 0)
    assert await world.run() == {}
    del world.fail[9]
    assert await world.run(MONDAY + DAY) == {}
    assert world.stopped == [] and world.counted == 0


# ── 쉬는 주 ─────────────────────────────────────────────────────────────────


async def _rests(world) -> None:
    """이번 주에는 올리지 않고, 까닭이 없어져도 다음 월요일부터다."""
    assert await world.run() == {}
    assert world.marks[9] == (True, MONDAY.date())
    world.joined[9] = [1, 2]
    world.gain[2] = 0.2
    assert await world.run(MONDAY + 2 * DAY) == {}
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


@pytest.mark.parametrize("users", [[], [1]], ids=["아무도 없음", "한 명"])
async def test_a_week_with_fewer_than_two_rests(world, users):
    world.joined[9] = users
    await _rests(world)


async def test_a_week_nobody_rose_rests(world):
    world.gain = dict.fromkeys(world.gain, 0.0005)  # 그림에 `+0.00레벨` 로 적힌다
    await _rests(world)


async def test_a_week_with_one_day_of_records_rests(world):
    world.since = MONDAY.date() - DAY
    world.live_down = {1, 2}
    await _rests(world)


async def test_ten_flat_friends_rest_even_if_the_eleventh_rose(world):
    """그림에 없는 사람만 올랐으면 `오른 모습` 이 아니다."""
    world.joined[9] = [*range(1, 12)]
    world.gain = {uid: 0.02 if uid == 11 else 0 for uid in world.gain}
    assert await world.run() == {}


# ── 사람 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [10, 11, 12])
async def test_the_ten_highest_levels_are_drawn(world, count):
    world.joined[9] = [*range(1, count + 1)]
    more = "\n레벨이 높은 10명만 담았어요" if count > 10 else ""
    assert await world.run() == {9: [TITLE + more]}
    assert world.names() == [f"별명{i}" for i in range(1, 11)]


async def test_each_world_gets_its_own_message(world):
    world.joined[9] = [1, 2, 3, 4, 5]
    world.world = {3: CHALLENGER, 4: CHALLENGER}
    assert await world.run() == {9: [TITLE, f"챌린저스 {TITLE}"]}
    assert [world.names(i) for i in (0, 1)] == [
        ["별명1", "별명2", "별명5"],
        ["별명3", "별명4"],
    ]
    assert [g.challengers for g in world.graphs] == [False, True]
    ids = [m["view"].children[0].custom_id for m in world.sent[9]]
    assert ids == ["mm:compare:level:main", "mm:compare:level:chal"]
    ids = [m["view"].children[1].custom_id for m in world.sent[9]]
    assert ids == ["mm:graph:main:30:0:news", "mm:graph:chal:30:0:news"]
    assert world.counted == 2


async def test_a_friend_without_the_current_level_stands_with_yesterdays(world):
    world.live_down = {2}
    await world.run()
    [graph] = world.graphs
    assert world.names() == ["별명1", "별명2"] and graph.stale
    assert graph.entries[1].points[-1] == (MONDAY.date(), None)
    midnight = int(datetime(2027, 1, 11, tzinfo=KST).timestamp())
    assert f"<t:{midnight}:R> 기준" in world.sent[9][0]["content"]


async def test_a_friend_without_yesterday_stands_with_the_current_level(
    world, monkeypatch
):
    world.joined[9] = [1, 2, 3]
    fetch = world.character_basic

    async def character_basic(ocid, date_iso=None, *, fresh=False):
        if ocid == "o2" and date_iso == "2027-01-10":
            raise NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)
        return await fetch(ocid, date_iso)

    monkeypatch.setattr(world, "character_basic", character_basic)
    await world.run()
    assert world.names() == ["별명1", "별명2", "별명3"]


@pytest.mark.parametrize("left", [[1, 3], [1]], ids=["둘이 남음", "혼자 남음"])
async def test_who_leaves_while_nexon_answers_is_not_drawn(world, left):
    world.joined[9] = [1, 2, 3]
    world.during = lambda: world.joined.update({9: left})
    posted = await world.run()
    if len(left) < 2:
        assert posted == {} and world.graphs == []
    else:
        assert posted == {9: [TITLE]} and world.names() == ["별명1", "별명3"]


# ── 곳 ──────────────────────────────────────────────────────────────────────


async def test_without_a_news_channel_nothing_is_posted(world):
    world.channels = {}
    assert await world.run() == {} and world.marks == {}


async def test_an_unknown_member_list_waits_for_the_next_day(world):
    world.unready = {9}
    assert await world.run() == {} and world.marks == LAST_WEEK
    world.unready = set()
    assert await world.run(MONDAY + DAY) == {9: [TITLE]}


async def test_switched_off_rests_and_coming_back_waits_for_monday(world):
    world.marks[9] = (False, None)
    assert await world.run() == {} and world.graphs == []
    assert world.marks[9] == (False, MONDAY.date())
    world.marks[9] = (True, MONDAY.date())
    assert await world.run(MONDAY + DAY) == {}
    assert await world.run(MONDAY + 7 * DAY) == {9: [TITLE]}


async def test_switched_off_while_drawing_is_not_posted(world):
    world.during = lambda: world.marks.update({9: (False, None)})
    assert await world.run() == {}


async def test_a_channel_that_refuses_is_stopped(world):
    world.fail[9] = _http(discord.Forbidden, 403, 50013)
    assert await world.run() == {} and world.stopped == [9]


async def test_a_broken_server_does_not_stop_the_next(world, monkeypatch, caplog):
    world.joined[10] = [1, 2]
    world.channels = {9: 9, 10: 10}
    ids = news.participant_ids

    async def participant_ids(sf, guild_id):
        if guild_id == 9:
            raise RuntimeError("boom")
        return await ids(sf, guild_id)

    monkeypatch.setattr(news, "participant_ids", participant_ids)
    assert await world.run() == {10: [TITLE]}
    assert "주간 경험치 그래프 실패 (guild=9)" in caplog.text


# ── 주 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("day", "hour", "week"),
    [(10, 23, 4), (11, 9, 4), (11, 10, 11), (13, 0, 11), (17, 23, 11), (18, 10, 18)],
)
def test_the_week_turns_on_monday_at_ten(day, hour, week):
    now = datetime(2027, 1, day, hour, tzinfo=KST)
    assert service.graph_week(now) == date(2027, 1, week)
