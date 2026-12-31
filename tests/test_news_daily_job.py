"""일일 소식 잡 (#126) — 하루 한 번, 놓친 10시, 두 번 보내지 않기. DB·넥슨·디스코드는 가짜다.

저장하는 SQL 은 `tests/db/test_news_daily.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot.status import Missing
from maple_mate.compare import data as compare_data
from maple_mate.news import broadcast, daily, service
from maple_mate.news.rules import Kind
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .news_helpers import CONFIG, news_in, nothing_achieved

TEN = datetime(2027, 1, 8, 10, 0, tzinfo=KST)
DAY, QUARTER = timedelta(days=1), timedelta(minutes=15)
EOK = 100_000_000
NAMES = {1: "민지", 2: "하늘", 3: "지우", 4: "서연"}
CHALLENGER = "챌린저스3"


def _down():
    return NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)


class _Nexon:
    """부른 수를 센다. 값이 없는 캐릭터는 실패한다."""

    def __init__(self) -> None:
        self.level = {f"o{i}": 250.5 - i for i in range(1, 5)}
        self.union: dict[str, int | None] = {}
        self.calls: Counter[str] = Counter()

    async def character_basic(self, ocid, date=None, *, fresh=False):
        self.calls["basic", ocid] += 1
        if ocid not in self.level:
            raise _down()
        level, rate = divmod(self.level[ocid], 1)
        return {"character_level": int(level), "character_exp_rate": f"{rate * 100}"}

    async def union_level(self, ocid):
        self.calls["union", ocid] += 1
        if ocid not in self.union:
            raise _down()
        return {"union_level": self.union[ocid]}


class _World:
    """소식 채널을 켠 서버 9. 두 사람(1·2)이 참여했다. run(시각)이 소식 잡을 한 번 돌린다."""

    def __init__(self, monkeypatch) -> None:
        self.nexon = _Nexon()
        self.power: dict[str, int] = {}
        # 전투력을 계산하지 못해 7일 최고값으로 대신한 캐릭터
        self.fallback: set[str] = set()
        self.joined = {9: [1, 2]}
        self.world = dict.fromkeys(NAMES, "스카니아")
        self.names = {9: NAMES, 10: {uid: f"{name}이" for uid, name in NAMES.items()}}
        self.unready: set[int] = set()
        self.broken: set[int] = set()  # 발송이 실패하는 서버
        self.sent: dict[int, list[dict]] = {9: [], 10: []}
        self.now = TEN
        # DB
        self.state: dict = {}
        self.pairs: dict = {}
        self.marked: date | None = None
        self.bests: dict[str, dict[str, int]] = {}
        self.pending: dict[int, list[daily.Feat]] = {}

        async def enabled_channels(sf, guild_id=None):
            return [(guild_id, guild_id) for guild_id in self.joined]

        async def enhance_switches(sf, guild_id):
            return {}  # 강화 소식은 `test_news_enhance_job.py` 가 본다

        async def prune_marks(sf, starforce, potential):
            pass

        async def boards(sf):
            return []

        async def prune(sf, guild_id, realm, ocids):
            pass

        async def load_state(sf, guild_id, realm):
            key = guild_id, realm
            return dict(self.state.get(key, {})), dict(self.pairs.get(key, {}))

        async def save_state(sf, guild_id, realm, entries, pairs):
            self.state.setdefault((guild_id, realm), {}).update(entries)
            self.pairs.setdefault((guild_id, realm), {}).update(pairs)

        async def days_led(*args):
            return None

        async def last_daily(sf):
            return self.marked

        async def load_bests(sf, ocids):
            return {o: dict(self.bests[o]) for o in ocids if o in self.bests}

        async def save_daily(sf, now, values, feats, *, keep):
            self.bests = {o: b for o, b in self.bests.items() if o in set(keep)}
            for ocid, by_kind in values.items():
                best = self.bests.setdefault(ocid, {})
                for kind, value in by_kind.items():
                    best[kind] = max(value, best.get(kind, 0))
            for guild_id, new in feats.items():
                replaced = {(f.ocid, f.kind) for f in new if f.kind in daily.KINDS}
                old = self.pending.get(guild_id, [])
                left = [f for f in old if (f.ocid, f.kind) not in replaced]
                self.pending[guild_id] = left + list(new)
            self.marked = now.date()

        async def take_pending(sf, guild_id):
            return self.pending.pop(guild_id, [])

        async def participant_ids(sf, guild_id):
            return self.joined[guild_id]

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            users = self.joined[guild_id] if user_ids is None else user_ids
            return [
                Target(guild_id, uid, f"닉{uid}", f"o{uid}", self.world[uid])
                for uid in users
                if (self.world[uid] == CHALLENGER) is (realm is Realm.CHALLENGERS)
            ]

        async def record(*args, **kwargs):
            """error_log 에 적지 않는다."""

        async def union_latest(nexon, ocid, now):
            return await nexon.union_level(ocid)

        async def power(deps, player, kind, **kwargs):
            assert kind == "power"
            value = self.power.get(player.ocid)
            got = Missing.UNAVAILABLE
            if value is not None:
                computed = player.ocid not in self.fallback
                got = compare_data.Power(int(value), None, None, computed)
            return compare_data.Got(got, self.now)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.now

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast, "participant_ids", participant_ids)
        monkeypatch.setattr(broadcast, "datetime", Clock)
        monkeypatch.setattr(broadcast, "find_achieved", nothing_achieved)
        monkeypatch.setattr(broadcast.compare_data, "refresh", power)
        monkeypatch.setattr(registration.error_log, "record", record)
        broadcast._outages.clear()

    def _guild(self, guild_id):
        names = self.names[guild_id]

        async def chunk():
            raise discord.ClientException("아직")

        def get_member(uid):
            return SimpleNamespace(display_name=names[uid]) if uid in names else None

        ready = guild_id not in self.unready
        return SimpleNamespace(
            id=guild_id, chunked=ready, chunk=chunk, get_member=get_member
        )

    def _channel(self, channel_id):
        async def send(**kwargs):
            if channel_id in self.broken:
                raise OSError("끊김")
            self.sent[channel_id].append(kwargs)

        return SimpleNamespace(id=channel_id, send=send)

    async def run(self, now: datetime) -> list[str]:
        """이번에 서버 9에 온 소식의 첫 줄."""
        self.now, before = now, len(self.sent[9])
        bot = SimpleNamespace(get_guild=self._guild, get_channel=self._channel)
        deps = SimpleNamespace(
            config=CONFIG, cipher=None, session_factory=object(), nexon=self.nexon
        )
        await broadcast.run_news_job(bot, deps)
        return _lines(self.sent[9][before:])


def _lines(messages) -> list[str]:
    return [title for message in messages for title, _ in news_in(message)]


@pytest.fixture
def world(monkeypatch) -> _World:
    return _World(monkeypatch)


async def _seed(world, **levels) -> None:
    """어제 10시에 첫 확인을 마친 상태."""
    world.nexon.level |= levels
    assert await world.run(TEN - DAY) == []


# ── 하루 한 번 묶어서 ───────────────────────────────────────────────────────


async def test_everything_new_is_one_message(world):
    world.nexon.union = {"o1": 7900, "o2": 9100}
    world.power = {"o1": 290_000_000, "o2": EOK}
    await _seed(world, o1=286.5, o2=259.9)
    world.nexon.level |= {"o1": 287.1, "o2": 260.0}
    world.nexon.union["o1"] = 10_200
    world.power["o1"] = 520_000_000
    assert await world.run(TEN) == ["친구 2명이 새 기록을 세웠어요"]
    [message] = world.sent[9]
    as_of = int(TEN.timestamp())
    assert message["content"].endswith(f"\n-# <t:{as_of}:R> 기준 · NEXON Open API")
    assert "embeds" not in message and message["silent"] is True
    ids = [b.custom_id for b in message["view"].children]
    assert ids == ["mm:compare:level:main", "mm:news:cheer", "mm:me:home"]
    assert message["allowed_mentions"].users is False
    assert len(message["files"]) == 1


async def test_only_the_first_check_after_ten(world):
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 287.1
    world.nexon.calls.clear()
    assert await world.run(TEN - QUARTER) == []
    assert await world.run(TEN) == ["민지 님 Lv.287 달성!"]
    # 10시 뒤에 또 올라도 오늘은 끝났다. 유니온도 하루 한 번만 부른다.
    world.nexon.level["o1"] = 288.1
    assert await world.run(TEN + QUARTER) == []
    assert world.nexon.calls["union", "o1"] == 1
    assert world.nexon.calls["basic", "o1"] == 3  # 확인마다 한 번뿐이다
    assert await world.run(TEN + DAY) == ["민지 님 Lv.288 달성!"]


async def test_a_quiet_day_sends_nothing(world):
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 286.9
    assert await world.run(TEN) == []
    assert world.sent[9] == [] and world.marked == TEN.date()


async def test_without_a_channel_nexon_is_not_called(world):
    world.joined = {}
    await world.run(TEN)
    assert not world.nexon.calls


async def test_two_servers_share_one_fetch_and_keep_their_names(world):
    world.joined[10] = [1, 3]
    world.nexon.level["o3"] = 259.0
    await _seed(world, o1=265.5)
    world.nexon.level |= {"o1": 266.1, "o3": 260.1}
    world.nexon.calls.clear()
    assert await world.run(TEN) == ["민지 님 Lv.266 달성!"]
    assert set(world.nexon.calls.values()) == {1}
    [there] = world.sent[10]
    # 서버 9에 참여하지 않은 지우는 서버 10에만 나온다
    assert _lines([there]) == ["친구 2명이 새 기록을 세웠어요"]
    world.nexon.level["o1"] = 267.1  # 어느 서버에서나 같은 레벨업이 나온다
    assert await world.run(TEN + DAY) == ["민지 님 Lv.267 달성!"]
    assert _lines(world.sent[10][1:]) == ["민지이 님 Lv.267 달성!"]


async def test_both_realms_are_one_message(world):
    world.joined[9] = [1, 2, 3, 4]
    world.world |= {3: CHALLENGER, 4: CHALLENGER}
    await _seed(world, o1=286.5, o3=279.9)
    world.nexon.level |= {"o1": 287.1, "o3": 280.1}
    assert await world.run(TEN) == [
        "민지 님 Lv.287 달성!",
        "챌린저스 지우 님 Lv.280 달성!",
    ]
    [message] = world.sent[9]
    pictures = [e.image.url.removeprefix("attachment://") for e in message["embeds"]]
    assert pictures == [file.filename for file in message["files"]]
    assert len(set(pictures)) == 2 and message["silent"] is True
    assert world.nexon.calls["union", "o3"] == 0  # 챌린저스에는 유니온이 없다


async def test_a_server_of_one_gets_it_too_without_a_place(world, monkeypatch):
    monkeypatch.setattr("random.choice", lambda options: options[0])
    world.joined[9] = [1]
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 287.1
    await world.run(TEN)
    assert news_in(world.sent[9][0]) == [
        ("민지 님 Lv.287 달성!", "함께 축하해 주세요!")
    ]


async def test_place_counts_friends_who_got_there_before(world):
    await _seed(world, o1=286.5, o2=290.0)
    world.nexon.level["o1"] = 287.1
    del world.nexon.level["o2"]  # 오늘 조회에 실패해도 알고 있는 값으로 센다
    await world.run(TEN)
    [(_, text)] = news_in(world.sent[9][0])
    assert text == "함께하는 친구 중 두 번째예요"


async def test_a_member_who_left_the_server_is_not_shown(world):
    await _seed(world, o1=286.5, o2=259.0)
    world.nexon.level |= {"o1": 287.1, "o2": 260.1}
    world.names[9] = {1: "민지"}
    assert await world.run(TEN) == ["민지 님 Lv.287 달성!"]


async def test_power_is_read_from_what_compare_already_has(monkeypatch):
    async def no_unions(deps, targets):
        return {}

    monkeypatch.setattr(service, "fetch_unions", no_unions)
    power = compare_data.Power(5 * EOK, None, None, True)
    got = compare_data.Got(power, datetime.now(KST))
    monkeypatch.setitem(compare_data._values, ("power", "o1"), got)
    target = Target(9, 1, "닉1", "o1", "스카니아")
    entry = service.to_entry({"character_level": 270, "character_exp_rate": "1"})
    deps = SimpleNamespace(nexon=None)  # 넥슨을 부르면 실패한다
    values = await broadcast._daily_values(
        deps, [target], {"o1": service.Current(entry, None)}, {}
    )
    assert values == {"o1": {"level": 270, "power": 5 * EOK}}


# ── 같은 소식은 한 번만 ─────────────────────────────────────────────────────


async def test_values_already_passed_when_joining_are_silent(world):
    world.nexon.union = {"o1": 9500, "o2": 9500, "o3": 9500}
    world.power = {"o3": 12 * EOK}
    await _seed(world, o1=286.5)
    world.joined[9].append(3)
    world.nexon.level["o3"] = 292.0
    assert await world.run(TEN) == []
    world.nexon.level["o3"] = 293.0
    assert await world.run(TEN + DAY) == ["지우 님 Lv.293 달성!"]


async def test_coming_back_after_leaving_is_a_first_check(world):
    await _seed(world, o2=259.5)
    world.joined[9] = [1]
    await world.run(TEN)
    assert "o2" not in world.bests
    world.joined[9] = [1, 2]
    world.nexon.level["o2"] = 260.5
    assert await world.run(TEN + DAY) == []


async def test_a_value_that_fell_and_rose_again_is_not_news(world):
    world.power = {"o1": 290_000_000}
    await _seed(world)
    news = []
    for i, power in enumerate((310_000_000, 280_000_000, 320_000_000, 500_000_000)):
        world.power["o1"] = power
        news.append(await world.run(TEN + i * DAY))
    assert news == [
        ["민지 님 전투력 3억 달성!"],
        [],
        [],
        ["민지 님 전투력 5억 달성!"],
    ]


async def test_overtake_is_only_in_the_news_of_the_moment(world):
    await _seed(world, o1=270.5, o2=270.2)
    world.nexon.level["o2"] = 270.7
    [news] = await world.run(TEN)
    assert news.startswith("하늘 님이 민지 님의 경험치를 앞질렀어요")
    assert world.marked == TEN.date()  # 일일 소식도 판정했지만 실을 것이 없었다


async def test_a_failed_send_costs_only_that_server_and_is_not_repeated(world):
    world.joined[10] = [1, 2]
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 287.1
    world.broken = {9}
    assert await world.run(TEN) == []
    assert _lines(world.sent[10]) == ["민지이 님 Lv.287 달성!"]
    world.broken = set()
    assert await world.run(TEN + QUARTER) == []
    assert await world.run(TEN + DAY) == []
    assert len(world.sent[10]) == 1


async def test_an_error_while_building_one_server_does_not_stop_the_next(
    world, monkeypatch
):
    world.joined[10] = [1, 2]
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 287.1
    real = broadcast._daily_messages

    async def boom(deps, guild, *args):
        if guild.id == 9:
            raise RuntimeError("boom")
        return await real(deps, guild, *args)

    monkeypatch.setattr(broadcast, "_daily_messages", boom)
    assert await world.run(TEN) == []
    assert len(world.sent[10]) == 1


# ── 놓친 10시와 장애 ────────────────────────────────────────────────────────


async def test_the_bot_was_off_at_ten(world):
    await _seed(world, o1=286.5)
    world.nexon.level["o1"] = 287.1
    late = TEN.replace(hour=13, minute=30)
    assert await world.run(late) == ["민지 님 Lv.287 달성!"]
    assert await world.run(late + QUARTER) == []


async def test_after_midnight_it_waits_for_the_next_ten(world):
    await _seed(world, o1=286.5, o2=259.0)
    world.nexon.level["o1"] = 287.1  # 8일 10시부터 자정까지 꺼져 있었다
    midnight = (TEN + DAY).replace(hour=0, minute=15)
    assert await world.run(midnight) == []
    world.nexon.level["o2"] = 260.0
    assert await world.run(TEN + DAY) == ["친구 2명이 새 기록을 세웠어요"]


async def test_an_outage_is_tried_again_at_the_next_check(world):
    await _seed(world, o1=286.5)
    before, world.nexon.level = world.nexon.level, {}
    assert await world.run(TEN) == []
    assert world.marked == (TEN - DAY).date()
    world.nexon.level = before | {"o1": 287.1}
    assert await world.run(TEN + 2 * QUARTER) == ["민지 님 Lv.287 달성!"]


async def test_values_missed_today_are_caught_tomorrow(world):
    world.nexon.union = {"o1": 7900, "o2": 7900}
    await _seed(world, o2=259.0)
    del world.nexon.union["o1"], world.nexon.level["o2"]
    assert await world.run(TEN) == []
    world.nexon.union["o1"], world.nexon.level["o2"] = 8000, 260.0
    assert await world.run(TEN + DAY) == ["친구 2명이 새 기록을 세웠어요"]


@pytest.mark.parametrize("union", [None, "이상한 값"])
async def test_an_empty_union_is_skipped(world, union):
    await _seed(world, o1=286.5)
    world.nexon.union = {"o1": union}
    world.nexon.level["o1"] = 287.1
    assert await world.run(TEN) == ["민지 님 Lv.287 달성!"]
    assert "union" not in world.bests["o1"]


async def test_news_waits_for_a_server_whose_members_did_not_load(world):
    await _seed(world, o1=286.5, o2=259.0)
    world.nexon.level |= {"o1": 287.1, "o2": 260.1}
    world.unready = {9}
    assert await world.run(TEN) == []
    world.unready = set()
    world.joined[9] = [1]  # 그사이 하늘은 참여를 취소했다
    world.nexon.level["o1"] = 288.0  # 같은 종류는 높은 값 하나로
    assert await world.run(TEN + DAY) == ["민지 님 Lv.288 달성!"]
    assert await world.run(TEN + 2 * DAY) == []


# ── 전투력 역전 (#285) ──────────────────────────────────────────────────────

PASSED = "민지 님이 하늘 님의 전투력을 앞질렀어요"


async def _behind(world, **power) -> None:
    """민지(o1)가 하늘(o2)보다 1억 뒤에 있는 어제."""
    world.power = {"o1": 6 * EOK, "o2": 7 * EOK} | power
    await _seed(world)


async def test_power_overtake_is_one_line_the_next_morning(world, monkeypatch):
    monkeypatch.setattr("random.choice", lambda options: options[0])
    await _behind(world)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN - QUARTER) == []  # 즉시 카드에는 없다
    assert await world.run(TEN) == [PASSED]
    [message] = world.sent[9]
    assert news_in(message) == [(PASSED, "하늘 님, 다시 따라잡을 수 있어요!")]
    assert message["view"].children[0].custom_id == "mm:compare:power:main"
    assert message["silent"] is True and len(message["files"]) == 1
    assert await world.run(TEN + QUARTER) == []
    assert await world.run(TEN + DAY) == []


async def test_passing_two_friends_is_one_line(world):
    world.joined[9] = [1, 2, 3]
    await _behind(world, o3=9 * EOK)
    world.power["o1"] = 9.5 * EOK
    assert await world.run(TEN) == ["민지 님이 지우 님 외 1명의 전투력을 앞질렀어요"]


async def test_a_friend_who_got_weaker_is_not_passed(world):
    await _behind(world)
    world.power["o2"] = 3 * EOK  # 사냥 세팅으로 접속을 끝냈다
    assert await world.run(TEN) == []
    world.power["o1"] = 6.5 * EOK  # 올랐지만 하늘의 최고값에는 못 미친다
    assert await world.run(TEN + DAY) == []


async def test_a_friend_who_got_weaker_leaves_no_line(world):
    """약해진 친구의 줄은 만들지도 않는다. 보낼 때 거르는 것에 기대지 않는다."""
    await _behind(world)
    world.power["o2"], world.unready = 3 * EOK, {9}
    assert await world.run(TEN) == []
    assert world.pending[9] == []


async def test_wearing_the_old_set_again_is_not_a_second_overtake(world):
    """작은 차이의 두 사람이 세팅을 바꿔 가며 오르내려도 한 번이다."""
    await _behind(world, o1=700_000_000, o2=700_010_000)
    news = []
    for i, (o1, o2) in enumerate(
        [
            (700_020_000, 700_010_000),
            (690_000_000, 700_010_000),
            (700_020_000, 690_000_000),
            (700_020_000, 700_020_000),  # 따라잡기만 했다
            (700_010_000, 700_020_000),
        ]
    ):
        world.power = {"o1": o1, "o2": o2}
        news.append(await world.run(TEN + i * DAY))
    assert news == [[PASSED], [], [], [], []]


# 계산을 포기했다 돌아온 사람 — 7일 최고값은 계산값보다 훨씬 낮을 수 있다(ADR-0032)


async def test_a_calculation_that_came_back_is_not_growth(world):
    """첫 확인 때 계산하지 못한 사람. 대신 받은 값이 최고값으로 남으면 거짓 소식이 난다."""
    world.fallback = {"o1"}
    await _behind(world, o1=2 * EOK)
    assert "power" not in world.bests["o1"]
    world.fallback, world.power["o1"] = set(), 8 * EOK
    assert await world.run(TEN) == []  # 전투력 5억 기록도 아니다
    world.power["o2"] = 9 * EOK
    assert await world.run(TEN + DAY) == ["하늘 님이 민지 님의 전투력을 앞질렀어요"]


async def test_a_day_without_a_calculation_changes_nothing(world):
    await _behind(world)
    world.fallback, world.power["o1"] = {"o1"}, 2 * EOK
    assert await world.run(TEN) == []
    world.fallback, world.power["o1"] = set(), 6 * EOK
    assert await world.run(TEN + DAY) == []
    # 상대의 계산이 안 되는 날에는 상대의 예전 최고값과 견준다
    world.fallback, world.power = {"o2"}, {"o1": 6.5 * EOK, "o2": 2 * EOK}
    assert await world.run(TEN + 2 * DAY) == []
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN + 3 * DAY) == [PASSED]


async def test_a_friend_ahead_without_a_calculation_is_not_passed(world):
    """계산하지 못한 날에도 `/비교` 에서 앞에 있으면 앞지른 것이 아니다."""
    await _behind(world)
    world.fallback, world.power = {"o2"}, {"o1": 8 * EOK, "o2": 9 * EOK}
    assert await world.run(TEN) == []
    world.fallback, world.power["o2"] = set(), 9.2 * EOK
    assert await world.run(TEN + DAY) == []  # 하늘은 내내 앞이었다
    world.power["o1"] = 9.5 * EOK
    assert await world.run(TEN + 2 * DAY) == [PASSED]
    assert await world.run(TEN + 3 * DAY) == []


async def test_a_friend_never_calculated_is_not_passed(world):
    world.fallback = {"o2"}
    await _behind(world, o2=6.1 * EOK)
    world.power["o1"] = 6.5 * EOK
    assert await world.run(TEN) == []


async def test_challengers_always_use_the_weekly_best(world):
    world.world |= dict.fromkeys((1, 2), CHALLENGER)
    world.fallback = {"o1", "o2"}
    await _behind(world)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == [f"챌린저스 {PASSED}"]
    [message] = world.sent[9]
    assert message["view"].children[0].custom_id == "mm:compare:power:chal"


async def test_moving_from_challengers_is_a_first_check(world):
    """챌린저스의 7일 최고값과 본서버의 계산값을 견주지 않는다."""
    world.world[1], world.fallback = CHALLENGER, {"o1"}
    await _behind(world)
    assert world.bests["o1"] == {"level": 249, "weekly_power": 6 * EOK}
    # 시즌이 끝나 같은 캐릭터가 본서버로 왔다. 강해지지 않았고 재는 방법만 바뀌었다
    world.world[1], world.power["o1"] = "스카니아", 7.2 * EOK
    assert await world.run(TEN) == []  # 첫날도 계산값이 있어야 첫 확인이다
    assert "power" not in world.bests["o1"]
    world.fallback = set()
    assert await world.run(TEN + DAY) == []
    world.power["o2"] = 8 * EOK
    assert await world.run(TEN + 2 * DAY) == ["하늘 님이 민지 님의 전투력을 앞질렀어요"]


# 처음 보는 사람


async def test_a_new_member_neither_passes_nor_is_passed(world):
    await _behind(world)
    world.joined[9].append(3)
    world.power |= {"o1": 6.5 * EOK, "o3": 6.2 * EOK}
    assert await world.run(TEN) == []
    world.power["o3"] = 6.6 * EOK
    assert await world.run(TEN + DAY) == ["지우 님이 민지 님의 전투력을 앞질렀어요"]


async def test_the_day_my_main_character_changes_is_silent(world, monkeypatch):
    await _behind(world)
    real = broadcast.get_targets

    async def swapped(*args, **kwargs):
        found = await real(*args, **kwargs)
        return [replace(t, ocid="alt") if t.ocid == "o1" else t for t in found]

    monkeypatch.setattr(broadcast, "get_targets", swapped)
    world.nexon.level["alt"] = 250.0
    world.power["alt"] = 20 * EOK
    assert await world.run(TEN) == []
    assert "o1" not in world.bests
    # 먼저 캐릭터로 돌아온 날도 처음이다
    monkeypatch.setattr(broadcast, "get_targets", real)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN + DAY) == []


async def test_a_server_that_just_picked_a_channel_is_silent(world):
    world.joined = {}
    world.power = {"o1": 6 * EOK, "o2": 7 * EOK}
    assert await world.run(TEN - DAY) == []
    world.joined = {9: [1, 2]}
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == []


# 넥슨이 멈춘 날, 봇이 꺼진 날


async def test_missed_power_is_caught_the_next_day(world):
    await _behind(world)
    world.power = {}  # 전투력만 받지 못한 날
    assert await world.run(TEN) == []
    world.power = {"o1": 8 * EOK, "o2": 7 * EOK}
    assert await world.run(TEN + DAY) == [PASSED]
    assert await world.run(TEN + 2 * DAY) == []


async def test_both_grew_during_an_outage(world):
    """쉬는 동안 둘 다 올랐으면 끝난 뒤의 두 값만 견준다."""
    await _behind(world)
    levels, world.nexon.level, world.power = world.nexon.level, {}, {}
    assert await world.run(TEN) == []
    assert world.marked == (TEN - DAY).date()
    world.nexon.level = levels
    world.power = {"o1": 8 * EOK, "o2": 9 * EOK}
    assert await world.run(TEN + 2 * QUARTER) == []


async def test_two_days_off_is_one_message(world):
    await _behind(world)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN + 2 * DAY) == [PASSED]
    assert len(world.sent[9]) == 1


# 서버와 월드


async def test_every_server_with_both_gets_it_from_one_fetch(world, monkeypatch):
    world.joined |= {10: [2, 1]}
    asked = Counter()
    real = broadcast.compare_data.refresh

    async def counted(deps, player, kind, **kwargs):
        asked[player.ocid] += 1
        return await real(deps, player, kind, **kwargs)

    monkeypatch.setattr(broadcast.compare_data, "refresh", counted)
    await _behind(world)
    asked.clear()
    world.nexon.calls.clear()
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == [PASSED]
    assert _lines(world.sent[10]) == ["민지이 님이 하늘이 님의 전투력을 앞질렀어요"]
    assert asked == {"o1": 1, "o2": 1} and set(world.nexon.calls.values()) == {1}


async def test_only_friends_of_that_server_are_compared(world):
    world.joined |= {10: [1, 3]}
    await _behind(world, o3=20 * EOK)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == [PASSED]
    assert world.sent[10] == []


async def test_worlds_are_not_compared_with_each_other(world):
    world.world[2] = CHALLENGER
    await _behind(world)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == []


async def test_a_server_of_one_has_nobody_to_pass(world):
    world.joined[9] = [1]
    await _behind(world)
    world.power["o1"] = 8 * EOK
    assert await world.run(TEN) == []


# 판정과 발송 사이


async def test_a_friend_who_left_before_the_send_is_not_named(world):
    world.joined[9] = [1, 2, 3]
    await _behind(world, o3=7.5 * EOK)
    world.power["o1"] = 8 * EOK
    world.unready = {9}
    assert await world.run(TEN) == []
    world.unready, world.joined[9] = set(), [1, 2]
    assert await world.run(TEN + DAY) == [PASSED]


async def test_the_line_is_dropped_when_no_friend_is_left(world):
    world.joined[9] = [1, 2, 3]
    await _behind(world, o3=20 * EOK)
    world.power["o1"] = 8 * EOK
    world.unready = {9}
    assert await world.run(TEN) == []
    world.unready, world.joined[9] = set(), [1, 3]
    assert await world.run(TEN + DAY) == []


async def test_an_unsent_overtake_that_was_taken_back_is_not_told(world):
    await _behind(world)
    world.power["o1"] = 8 * EOK
    world.unready = {9}
    assert await world.run(TEN) == []
    world.unready, world.power["o2"] = set(), 9 * EOK
    assert await world.run(TEN + DAY) == ["하늘 님이 민지 님의 전투력을 앞질렀어요"]


async def test_unsent_overtakes_of_two_days_are_one_line(world):
    world.joined[9] = [1, 2, 3]
    await _behind(world, o3=9 * EOK)
    world.power["o1"] = 8 * EOK
    world.unready = {9}
    assert await world.run(TEN) == []
    world.unready, world.power["o1"] = set(), 9.5 * EOK
    [title] = await world.run(TEN + DAY)
    assert title.endswith("외 1명의 전투력을 앞질렀어요")


# 다른 소식과 함께


@pytest.fixture
def people(world, monkeypatch) -> list:
    """일일 소식에 실린 사람들."""
    found = []
    real = broadcast.build_daily

    async def spy(nexon, realm, persons, *args, **kwargs):
        found.extend(persons)
        return await real(nexon, realm, persons, *args, **kwargs)

    monkeypatch.setattr(broadcast, "build_daily", spy)
    return found


async def test_spilled_news_does_not_push_it_out(world, people, monkeypatch):
    """하루 상한을 넘친 소식(#128)과 같은 날에도 빠지지 않는다."""

    async def owners(sf, seats, ocids):
        return {"o1": 1, "o2": 2}

    monkeypatch.setattr(service, "owners", owners)
    await _behind(world)
    world.pending[9] = [
        daily.Feat(Realm.MAIN, "o2", Kind.OVERTAKE.value, others=("o1",))
    ]
    world.power["o1"] = 8 * EOK
    assert len(await world.run(TEN)) == 1
    assert {p.name: [f.kind for f in p.feats] for p in people} == {
        "민지": [daily.POWER_OVERTAKE],
        "하늘": [Kind.OVERTAKE],
    }


async def test_with_a_record_it_comes_first(world, people):
    await _behind(world)
    world.power["o1"] = 10 * EOK
    assert await world.run(TEN) == ["민지 님이 새 기록을 2개나 세웠어요"]
    [person] = people
    assert person.line() == "전투력으로 하늘 님을 역전 · 전투력 10억"


# ── 레벨업은 260부터 매 레벨 (#284) ─────────────────────────────────────────


async def test_three_levels_in_a_day_are_one_line(world):
    await _seed(world, o1=259.5)
    world.nexon.level["o1"] = 262.1
    assert await world.run(TEN) == ["민지 님 Lv.262 달성!"]
    world.nexon.level["o1"] = 263.0
    assert await world.run(TEN + DAY) == ["민지 님 Lv.263 달성!"]


async def test_below_260_is_quiet(world):
    await _seed(world, o1=257.5)
    world.nexon.level["o1"] = 259.1
    assert await world.run(TEN) == []
