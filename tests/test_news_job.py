"""서버 소식 잡·버튼 단위테스트 (ADR-0031). DB·넥슨·디스코드는 페이크로 막고 제어흐름만 본다."""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from types import SimpleNamespace

import discord
import httpx
import pytest

from maple_mate.compare import people
from maple_mate.news import broadcast, commands, service
from maple_mate.news.messages import Message
from maple_mate.news.rules import DAY_START_HOUR, Entry, PairState
from maple_mate.news.service import Current
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.onboarding import start
from maple_mate.registration import service as registration
from maple_mate.registration.key_state import KeyState
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

NOW = datetime(2027, 1, 8, 22, 45, tzinfo=KST)
NAMES = {1: "동민", 2: "수찬", 3: "진혁"}


_fetch_current = service.fetch_current  # _Store 가 가짜로 바꾸기 전의 것


def _entry(progress: float) -> Entry:
    return Entry(int(progress), progress)


def _guild(members=NAMES, chunked=True, id=9):
    return SimpleNamespace(
        id=id,
        chunked=chunked,
        get_member=lambda uid: (
            SimpleNamespace(display_name=members[uid]) if uid in members else None
        ),
    )


def _http(cls, status):
    return cls(SimpleNamespace(status=status, reason="x"), "x")


class _Store:
    """service 의 DB 함수를 대신하는 메모리 저장소."""

    def __init__(self, monkeypatch) -> None:
        self.members = [1, 2]  # 참여를 누른 사람
        self.keys = {1, 2, 3}  # 키를 등록한 사람
        self.realms = {1: Realm.MAIN, 2: Realm.MAIN, 3: Realm.MAIN}
        self.progress = {"o1": 288.30, "o2": 288.34, "o3": 287.0}
        self.entries: dict[str, Entry] = {}
        self.pairs: dict = {}
        self.pruned: list = []
        self.channels: list[tuple[int, int]] = []
        self.stopped = False  # 참여자만 보던 방식으로 켜져 있던 서버
        self.boards: list[tuple[int, int]] = []
        self.fetched = 0

        async def participant_ids(sf, guild_id):
            return [m for m in self.members if m in self.keys]

        async def is_member(sf, guild_id, user_id):
            return user_id in self.members

        async def has_personal_key(sf, user_id):
            return user_id in self.keys

        async def join(sf, guild_id, user_id):
            if user_id not in self.members:
                self.members.append(user_id)

        async def leave(sf, guild_id, user_id):
            if user_id in self.members:
                self.members.remove(user_id)

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            return [
                Target(guild_id, uid, f"닉{uid}", f"o{uid}")
                for uid in user_ids
                if self.realms[uid] is realm
            ]

        async def prune(sf, guild_id, realm, ocids):
            keep = set(ocids)
            self.pruned.append((realm, sorted(keep)))
            # 다른 realm 의 기억은 건드리지 않는다.
            keep |= {f"o{uid}" for uid, r in self.realms.items() if r is not realm}
            self.entries = {o: v for o, v in self.entries.items() if o in keep}
            self.pairs = {k: v for k, v in self.pairs.items() if set(k) <= keep}

        async def fetch_current(deps, targets):
            self.fetched += len(targets)
            return {
                t.ocid: Current(_entry(self.progress[t.ocid]), "https://img/x")
                for t in targets
                if t.ocid in self.progress
            }

        async def load_state(sf, guild_id, realm):
            return dict(self.entries), dict(self.pairs)

        async def save_state(sf, guild_id, realm, entries, pairs):
            self.entries.update(entries)
            self.pairs.update(pairs)

        async def days_led(sf, loser, winner, today):
            return 67

        async def enabled_channels(sf, guild_id=None):
            return list(self.channels)

        async def needs_channel(sf, guild_id):
            return self.stopped

        async def enable_channel(sf, guild_id, channel_id):
            self.channels, self.stopped = [(guild_id, channel_id)], False

        async def disable_channel(sf, guild_id, channel_id):
            was_on = self.stopped or (guild_id, channel_id) in self.channels
            self.channels, self.stopped = [], False
            return was_on

        async def enhance_switches(sf, guild_id):
            return {}  # 강화 소식은 `test_news_enhance_job.py` 가 본다

        async def prune_marks(sf, starforce, potential):
            pass

        async def boards(sf):
            return list(self.boards)

        async def forget_board(sf, channel_id, message_id):
            self.boards.remove((channel_id, message_id))

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast, "participant_ids", participant_ids)
        monkeypatch.setattr(commands, "has_personal_key", has_personal_key)


@pytest.fixture
def store(monkeypatch) -> _Store:
    return _Store(monkeypatch)


@pytest.fixture(autouse=True)
def no_daily_news(monkeypatch):
    """일일 소식은 `test_news_daily_job.py` 가 본다. 테스트를 돌리는 시각에 따라 끼어들지 않게 한다."""

    async def last_daily(sf):
        return None

    monkeypatch.setattr(service, "last_daily", last_daily)
    monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)


@pytest.fixture
def built(monkeypatch) -> list:
    """build_message 를 기록용으로 대체 — (이벤트, 장면, 밤사이?, 장애 뒤?)."""
    recorded: list = []

    async def build_message(nexon, events, scene, *, overnight, recovered):
        recorded.append((events, scene, overnight, recovered))
        name = f"{scene.realm.name}.png"
        return Message(discord.Embed(title=scene.realm.value), ((name, b"x"),))

    monkeypatch.setattr(broadcast, "build_message", build_message)
    return recorded


DEPS = SimpleNamespace(session_factory=object(), nexon=object())


async def _check(guild=None, realm=Realm.MAIN, now=NOW):
    plan = await broadcast.plan_realm(DEPS, guild or _guild(), realm)
    if plan is None:
        return None
    check = broadcast.Check(now, await service.fetch_current(DEPS, plan.targets))
    return await broadcast.check_realm(DEPS, 9, plan, check, recovered=False)


# ── 확인 ────────────────────────────────────────────────────────────────────


async def test_first_check_is_silent_then_overtake_is_reported(store, built):
    store.progress = {"o1": 288.30, "o2": 288.20}
    assert await _check() is None
    assert set(store.entries) == {"o1", "o2"}
    store.progress["o2"] = 288.34
    assert await _check() is not None
    events, scene, overnight, _ = built[0]
    assert [e.actor for e in events] == ["o2"]
    assert scene.caption == "67일 만에 바뀐 순위"
    assert scene.names == {"o1": "동민", "o2": "수찬"}
    assert overnight is False
    # 같은 값으로 다시 확인하면(봇 재시작 포함) 되풀이하지 않는다.
    assert await _check() is None


async def test_alone_is_not_compared_or_fetched(store, built):
    store.members = [1]
    assert await _check() is None
    assert store.fetched == 0


async def test_realms_never_mix(store, built):
    store.members = [1, 2, 3]
    store.realms = {1: Realm.MAIN, 2: Realm.CHALLENGERS, 3: Realm.CHALLENGERS}
    await _check(realm=Realm.MAIN)
    assert store.fetched == 0  # 본서버는 한 명뿐
    await _check(realm=Realm.CHALLENGERS)
    assert set(store.entries) == {"o2", "o3"}
    assert store.pruned == [(Realm.MAIN, []), (Realm.CHALLENGERS, ["o2", "o3"])]


async def test_departed_member_is_dropped(store, built):
    store.members = [1, 2, 3]
    await _check(guild=_guild({1: "동민", 3: "진혁"}))
    assert store.pruned == [(Realm.MAIN, ["o1", "o3"])]


async def test_stale_state_is_dropped_while_nobody_to_compare(store, built):
    # 혼자 남은 동안의 묵은 값으로 재개 첫 확인에 역전이 쏟아지면 안 된다.
    await _check()
    store.members = [1]
    await _check()
    assert store.entries == {} and store.pairs == {}
    store.members, store.progress["o1"] = [1, 3], 291.0
    assert await _check() is None


async def test_a_day_starts_at_eight(store, built):
    # 자정 직후의 재역전은 같은 날로 보아 걸러진다("하루 만에"가 아니다).
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    assert await _check(now=NOW.replace(hour=23, minute=45)) is not None
    store.progress["o1"] = 288.4
    midnight = (NOW + timedelta(days=1)).replace(hour=0, minute=15)
    assert await _check(now=midnight) is None


async def test_failed_character_keeps_its_state(store, built):
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    store.progress = {"o2": 288.5}
    assert await _check() is None
    assert store.entries["o1"].progress == 288.3


async def test_overnight_flag_only_on_the_first_check(store, built):
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    await _check(now=NOW.replace(hour=8, minute=0))
    assert built[0][2] is True


async def test_forecast(store, built, monkeypatch):
    then = {"o1": 287.35, "o2": 286.00}  # 7일 전 격차 1.35

    async def progress_on(deps, ocid, day):
        assert day == NOW.date() - timedelta(days=7)
        return then.get(ocid)

    monkeypatch.setattr(service, "progress_on", progress_on)
    store.entries = {"o1": _entry(287.90), "o2": _entry(287.0)}
    store.pairs = {("o1", "o2"): PairState("o1", 1.7)}
    store.progress = {"o1": 287.91, "o2": 287.12}
    await _check()
    # (1.35 - 0.79) / 6.95일 = 0.081/일 → 9.8일 → 10일
    assert built[0][1].forecast == "이 속도면 10일쯤 뒤에 역전이에요"
    then.clear()
    store.entries["o2"] = _entry(287.0)
    store.pairs = {("o1", "o2"): PairState("o1", 1.7)}
    await _check()
    assert built[1][1].forecast == ""


async def test_participant_without_a_key_is_left_out(store, built):
    store.members, store.keys = [1, 2, 3], {1, 2}
    await _check()
    assert store.pruned == [(Realm.MAIN, ["o1", "o2"])]
    # 키를 등록하면 다시 나온다. 그 첫 확인은 조용하다(진혁이 맨 앞으로 들어와도).
    store.keys.add(3)
    store.progress["o3"] = 290.0
    assert await _check() is None
    assert set(store.entries) == {"o1", "o2", "o3"}


async def test_a_level_up_waits_for_the_daily_news(store, built):
    store.entries = {"o1": _entry(288.9), "o2": _entry(284.9)}
    store.pairs = {("o1", "o2"): PairState("o1", 4.0)}
    store.progress = {"o1": 289.1, "o2": 285.1}
    assert await _check(now=NOW.replace(hour=9, minute=45)) is None
    assert store.entries["o1"].level == 289


async def test_an_older_level_from_nexon_is_not_news_twice(store, built):
    # 285 → 284(옛 값) → 285. 그 사이 순위가 바뀐 것을 다시 알리지 않는다.
    store.entries = {"o1": _entry(284.9), "o2": _entry(285.0)}
    store.pairs = {("o1", "o2"): PairState("o2", 0.1)}
    store.progress = {"o1": 285.1, "o2": 285.0}
    assert await _check() is not None
    store.progress["o1"] = 284.9
    assert await _check(now=NOW + timedelta(days=1)) is None
    assert store.entries["o1"].progress == 285.1
    store.progress["o1"] = 285.1
    assert await _check(now=NOW + timedelta(days=1, minutes=15)) is None


# ── 잡 ──────────────────────────────────────────────────────────────────────


def _both_realms(store) -> None:
    """본서버(1·2)와 챌린저스(3·4)에 두 명씩. 앞선 사람은 1과 3이다."""
    store.members, store.keys = [1, 2, 3, 4], {1, 2, 3, 4}
    store.realms = {
        1: Realm.MAIN,
        2: Realm.MAIN,
        3: Realm.CHALLENGERS,
        4: Realm.CHALLENGERS,
    }
    store.progress = {"o1": 288.3, "o2": 288.2, "o3": 281.3, "o4": 281.2}
    store.entries = {o: _entry(p) for o, p in store.progress.items()}


class _Dest:
    def __init__(self, id=100, fail=None):
        self.id, self.fail, self.sent = id, fail, []

    async def send(self, **kwargs):
        if self.fail:
            raise self.fail
        self.sent.append(kwargs)


async def test_news_rests_from_one_to_eight():
    started = scheduler.start_scheduler(object(), object())
    try:
        trigger = started.get_job("news").trigger
        midnight = datetime(2027, 1, 8, tzinfo=scheduler.KST_ZONE)
        runs, at = [], midnight
        while (at := trigger.get_next_fire_time(None, at)) < midnight + timedelta(1):
            runs.append(at.time())
            at += timedelta(seconds=1)
    finally:
        scheduler.shutdown(started)
    assert len(runs) == 68
    assert not [t for t in runs if time(1) <= t < time(DAY_START_HOUR)]
    # 쉬고 난 첫 확인이 하루의 시작과 같아야 밤사이 소식이 새 하루로 센다.
    assert min(t for t in runs if t >= time(1)) == time(DAY_START_HOUR) == time(8)


async def test_job_without_channels_calls_nothing(store):
    bot = SimpleNamespace(get_guild=lambda gid: pytest.fail("호출되면 안 됨"))
    await broadcast.run_news_job(bot, DEPS)
    assert store.fetched == 0


async def test_job_skips_guild_until_members_are_loaded(store):
    store.channels = [(9, 100)]
    guild = _guild(chunked=False)

    async def chunk():
        raise discord.ClientException("아직")

    guild.chunk = chunk
    bot = SimpleNamespace(get_guild=lambda gid: guild)
    await broadcast.run_news_job(bot, DEPS)
    assert store.pruned == []  # 전원이 떠난 것으로 오해해 기억을 지우지 않는다


@pytest.mark.parametrize("error", [_http(discord.Forbidden, 403), OSError("끊김")])
async def test_job_sends_and_one_failure_does_not_stop_others(
    store, monkeypatch, error
):
    async def check_realm(deps, guild_id, plan, check, **kwargs):
        if plan.realm is Realm.MAIN:
            return Message(discord.Embed(title="본"))
        raise RuntimeError("boom")

    monkeypatch.setattr(broadcast, "check_realm", check_realm)
    _both_realms(store)
    bad, good = _Dest(100, fail=error), _Dest(200)
    store.channels = [(9, 100), (9, 200)]
    bot = SimpleNamespace(
        get_guild=lambda gid: _guild(), get_channel={100: bad, 200: good}.get
    )
    await broadcast.run_news_job(bot, DEPS)
    assert [[e.title for e in m["embeds"]] for m in good.sent] == [["본"]]
    ids = [b.custom_id for b in good.sent[0]["view"].children]
    assert ids == ["mm:me:home"]
    assert good.sent[0]["allowed_mentions"].users is False


async def _run_job(store, guild=None):
    """잡을 한 번 돌려 채널에 온 메시지를 돌려준다."""
    dest = _Dest()
    store.channels = [(9, 100)]
    guild = guild or _guild(NAMES | {4: "민지"})
    bot = SimpleNamespace(get_guild=lambda gid: guild, get_channel=lambda cid: dest)
    await broadcast.run_news_job(bot, DEPS)
    return dest.sent


async def test_news_of_both_realms_is_one_message(store, built):
    _both_realms(store)
    store.progress |= {"o2": 288.4, "o4": 281.4}
    [sent] = await _run_job(store)
    assert [e.title for e in sent["embeds"]] == ["본서버", "챌린저스"]
    assert [f.filename for f in sent["files"]] == ["MAIN.png", "CHALLENGERS.png"]


async def test_news_after_an_outage_is_one_message(store, built):
    _both_realms(store)
    before = dict(store.entries)
    store.progress = {}
    for _ in range(2):
        assert await _run_job(store) == []
    assert store.entries == before
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 281.3, "o4": 281.4}
    [sent] = await _run_job(store)
    assert len(sent["embeds"]) == 2 and [b[3] for b in built] == [True, True]
    # 다음 소식부터는 다시 보통 소식이다.
    store.pairs = {}
    store.progress["o1"] = 288.5
    assert len(await _run_job(store)) == 1
    assert built[-1][3] is False


async def test_partial_recovery_waits_for_the_rest_only_once(store, built):
    _both_realms(store)
    before = dict(store.entries)
    store.progress = {}
    await _run_job(store)
    store.progress = {"o1": 288.3, "o2": 288.4}  # 챌린저스는 아직이다
    assert await _run_job(store) == []
    assert store.entries == before  # 저장하면 두 메시지로 나뉜다
    store.progress |= {"o3": 281.3, "o4": 281.4}
    [sent] = await _run_job(store)
    assert len(sent["embeds"]) == 2


async def test_partial_recovery_does_not_wait_forever(store, built):
    _both_realms(store)
    store.progress = {}
    await _run_job(store)
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 281.3}
    assert await _run_job(store) == []
    store.progress = {}  # 다시 끊겨도 기다리는 것은 장애마다 한 번이다
    assert await _run_job(store) == []
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 281.3}
    [sent] = await _run_job(store)
    assert [e.title for e in sent["embeds"]] == ["본서버"]


async def test_one_failed_friend_does_not_delay_the_news(store, built):
    _both_realms(store)
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 281.3}
    assert len(await _run_job(store)) == 1
    assert built[0][3] is False


# ── 여러 서버 (#130) ────────────────────────────────────────────────────────


class _Nexon:
    """부른 (ocid, 날짜)를 적는다. progress 에 없는 캐릭터는 실패한다."""

    def __init__(self) -> None:
        self.progress = {"o1": 288.3, "o2": 288.4, "o3": 287.0}
        self.week_ago: dict[str, float] = {}
        self.calls: list[tuple[str, str | None]] = []

    async def character_basic(self, ocid, date=None, *, fresh=False):
        self.calls.append((ocid, date))
        values = self.week_ago if date else self.progress
        if ocid not in values:
            raise NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)
        level = int(values[ocid])
        rate = f"{(values[ocid] - level) * 100:.2f}"
        return {"character_level": level, "character_exp_rate": rate}


class _Servers:
    """소식 채널을 켠 서버 둘(9, 10). 참여와 직전 값은 서버마다 따로 있다."""

    def __init__(self, monkeypatch) -> None:
        self.nexon = _Nexon()
        self.names = {9: NAMES, 10: {1: "탱커", 2: "힐러", 3: "궁수"}}
        self.joined = {9: [1, 2], 10: [1, 2]}
        self.characters = {(uid, Realm.MAIN): f"o{uid}" for uid in NAMES}
        before = {"o1": _entry(288.3), "o2": _entry(288.2)}  # o2 가 앞지른다
        self.entries = {
            (guild_id, realm): dict(before) if realm is Realm.MAIN else {}
            for guild_id in (9, 10)
            for realm in Realm
        }
        self.pairs: dict = {key: {} for key in self.entries}
        self.dest = {9: _Dest(), 10: _Dest()}

        async def participant_ids(sf, guild_id):
            return self.joined[guild_id]

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            return [
                Target(guild_id, uid, f"닉{uid}", self.characters[uid, realm])
                for uid in user_ids
                if (uid, realm) in self.characters
            ]

        async def prune(sf, guild_id, realm, ocids):
            keep, kept = set(ocids), self.entries[guild_id, realm]
            self.entries[guild_id, realm] = {o: kept[o] for o in kept if o in keep}

        async def load_state(sf, guild_id, realm):
            key = guild_id, realm
            return dict(self.entries[key]), dict(self.pairs[key])

        async def save_state(sf, guild_id, realm, entries, pairs):
            self.entries[guild_id, realm].update(entries)
            self.pairs[guild_id, realm].update(pairs)

        async def enabled_channels(sf, guild_id=None):
            return [(9, 9), (10, 10)]

        async def record(*args, **kwargs):
            """error_log 에 적지 않는다."""

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(service, "fetch_current", _fetch_current)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast, "participant_ids", participant_ids)
        monkeypatch.setattr(registration.error_log, "record", record)

    async def run(self) -> dict[int, int]:
        """잡을 한 번 돌리고 서버마다 지금까지 온 메시지 수를 돌려준다."""
        guilds = {id: _guild(names, id=id) for id, names in self.names.items()}
        bot = SimpleNamespace(get_guild=guilds.get, get_channel=self.dest.get)
        deps = SimpleNamespace(session_factory=object(), nexon=self.nexon)
        await broadcast.run_news_job(bot, deps)
        return {guild_id: len(dest.sent) for guild_id, dest in self.dest.items()}


@pytest.fixture
def servers(store, monkeypatch) -> _Servers:
    return _Servers(monkeypatch)


async def test_same_overtake_goes_to_every_server_with_its_own_names(servers, built):
    assert await servers.run() == {9: 1, 10: 1}
    assert [e.actor for events, *_ in built for e in events] == ["o2", "o2"]
    assert [scene.names for _, scene, *_ in built] == [
        {"o1": "동민", "o2": "수찬"},
        {"o1": "탱커", "o2": "힐러"},
    ]
    assert servers.nexon.calls == [("o1", None), ("o2", None)]


async def test_a_failed_character_is_not_asked_again_for_the_next_server(
    servers, built
):
    del servers.nexon.progress["o1"]
    assert await servers.run() == {9: 0, 10: 0}
    assert servers.nexon.calls == [("o1", None), ("o2", None)]
    for guild_id in (9, 10):  # 두 서버 모두 실패로 보고 직전 값을 둔다
        assert servers.entries[guild_id, Realm.MAIN]["o1"].progress == 288.3


async def test_only_servers_with_someone_to_compare_are_fetched(servers, built):
    servers.joined[10] = [1]
    assert await servers.run() == {9: 1, 10: 0}
    assert servers.nexon.calls == [("o1", None), ("o2", None)]
    servers.joined[9] = [2]
    await servers.run()
    assert len(servers.nexon.calls) == 2


async def test_week_old_values_are_fetched_once_for_every_server(servers, built):
    servers.nexon.week_ago = {"o1": 287.35}  # 실패한 o2 도 다시 부르지 않는다
    servers.nexon.progress |= {"o1": 287.91, "o2": 287.12}
    for guild_id in (9, 10):
        key = guild_id, Realm.MAIN
        servers.entries[key] = {"o1": _entry(287.90), "o2": _entry(287.0)}
        servers.pairs[key] = {("o1", "o2"): PairState("o1", 1.7)}
    assert await servers.run() == {9: 1, 10: 1}
    assert sorted(ocid for ocid, day in servers.nexon.calls if day) == ["o1", "o2"]


async def test_a_character_in_each_realm_is_fetched_once_each(servers, built):
    servers.characters |= {(1, Realm.CHALLENGERS): "c1", (2, Realm.CHALLENGERS): "c2"}
    servers.nexon.progress |= {"c1": 281.3, "c2": 281.2}
    await servers.run()
    assert sorted(servers.nexon.calls) == [(o, None) for o in ("c1", "c2", "o1", "o2")]


async def test_a_friend_appears_only_where_they_joined(servers, built):
    # 진혁(3)은 두 서버의 멤버지만 서버 9에만 참여했다. 두 서버 모두에서 맨 앞으로 나선다.
    servers.joined[9] = [1, 2, 3]
    servers.entries[9, Realm.MAIN]["o3"] = _entry(287.0)
    servers.nexon.progress["o3"] = 288.9
    assert await servers.run() == {9: 1, 10: 1}
    (events, joined, *_), (other_events, other, *_) = built
    assert "o3" in {e.actor for e in events} and "o3" in joined.roster
    assert {e.actor for e in other_events} == {"o2"}
    for shown in (other.names, other.current, other.roster):
        assert set(shown) == {"o1", "o2"}
    assert set(servers.entries[10, Realm.MAIN]) == {"o1", "o2"}


@pytest.mark.parametrize("step", ["plan_realm", "check_realm", "send"])
async def test_trouble_in_one_server_does_not_stop_the_next(
    servers, built, monkeypatch, step
):
    if step == "send":
        servers.dest[9].fail = _http(discord.Forbidden, 403)
    else:
        real = getattr(broadcast, step)

        async def boom(deps, guild, *args, **kwargs):
            if getattr(guild, "id", guild) == 9:
                raise RuntimeError("boom")
            return await real(deps, guild, *args, **kwargs)

        monkeypatch.setattr(broadcast, step, boom)
    assert await servers.run() == {9: 0, 10: 1}


async def test_an_unexpected_error_costs_only_that_character(servers, built):
    # 조회를 한 번에 모아 하므로, 한 명의 예상 밖 오류가 모든 서버의 소식을 막으면 안 된다.
    servers.joined[9] = [3, 1, 2]
    servers.nexon.progress["o3"] = float("nan")  # 조회가 ValueError 로 끝난다
    assert await servers.run() == {9: 1, 10: 1}


async def test_each_server_compares_with_its_own_last_values(servers, built):
    servers.entries[10, Realm.MAIN] = {}  # 이제 막 소식을 켠 서버
    assert await servers.run() == {9: 1, 10: 0}
    servers.nexon.progress["o1"] = 288.6
    servers.entries[9, Realm.MAIN]["o1"] = _entry(288.6)  # 서버 9는 이미 알고 있다
    servers.pairs[9, Realm.MAIN] = {}
    before = len(built)
    await servers.run()
    assert [scene.names["o1"] for _, scene, *_ in built[before:]] == ["탱커"]


@pytest.mark.parametrize(
    ("error", "left"),
    [
        (None, []),
        (_http(discord.NotFound, 404), []),
        (_http(discord.Forbidden, 403), []),
        (_http(discord.DiscordServerError, 503), [(100, 555)]),
        (OSError("끊김"), [(100, 555)]),
    ],
)
async def test_job_removes_old_boards(store, error, left):
    # 현황판에는 나중에 참여를 취소한 사람의 이름도 남아 있다. 일시 오류만 다음에 다시 한다.
    deleted = []

    async def delete():
        if error:
            raise error
        deleted.append(555)

    def get_partial_messageable(channel_id):
        assert channel_id == 100
        return SimpleNamespace(
            get_partial_message=lambda mid: SimpleNamespace(delete=delete)
        )

    store.boards = [(100, 555)]
    bot = SimpleNamespace(get_partial_messageable=get_partial_messageable)
    await broadcast.run_news_job(bot, DEPS)
    assert store.boards == left
    assert deleted == ([] if error else [555])


# ── 버튼·명령 ───────────────────────────────────────────────────────────────


class _Response:
    def __init__(self):
        self.sent, self.edited, self.modals, self.deferred = [], [], [], []

    def is_done(self):
        return bool(self.deferred or self.sent or self.edited or self.modals)

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)

    async def edit_message(self, **kwargs):
        self.edited.append(kwargs)

    async def send_modal(self, modal):
        self.modals.append(modal)

    async def defer(self, **kwargs):
        self.deferred.append(kwargs)


class _Message:
    """버튼이 달린 메시지. ephemeral=False 면 채널에 남은 옛 현황판이나 소식이다."""

    def __init__(self, *, ephemeral=False):
        self.flags, self.deleted = SimpleNamespace(ephemeral=ephemeral), False

    async def delete(self):
        self.deleted = True


def _interaction(
    custom_id="",
    user_id=1,
    at=0.0,
    message=None,
    manager=False,
    channel_type=discord.ChannelType.text,
    bot_permissions=None,
    options=(),
):
    followups = []

    async def send(**kwargs):
        followups.append(kwargs)

    deps = SimpleNamespace(session_factory=object(), nexon=object())
    return SimpleNamespace(
        data={"custom_id": custom_id},
        created_at=datetime.fromtimestamp(1_000_000 + at, tz=timezone.utc),
        guild=_guild(),
        guild_id=9,
        channel_id=100,
        channel=SimpleNamespace(type=channel_type),
        user=SimpleNamespace(id=user_id),
        client=SimpleNamespace(deps=deps),
        message=message or _Message(),
        response=_Response(),
        followup=SimpleNamespace(send=send),
        permissions=discord.Permissions(manage_guild=manager),
        app_permissions=bot_permissions or discord.Permissions.all(),
        namespace=discord.app_commands.Namespace(
            SimpleNamespace(_state=None, guild=None, guild_id=9), {}, list(options)
        ),
        followups=followups,
    )


@pytest.fixture(autouse=True)
def fresh_memory():
    broadcast._outages.clear()
    commands._POSITION_COOLDOWN._buckets.clear()
    commands._SETTING_COOLDOWN._buckets.clear()


def _shown(message: dict) -> tuple[str, list[str]]:
    """(본인만 보이는 답의 문구, 버튼 id)."""
    return message["embed"].description, [b.custom_id for b in message["view"].children]


async def _click(custom_id, **kwargs):
    interaction = _interaction(custom_id, **kwargs)
    await commands.handle_component(interaction)
    return interaction


@pytest.mark.parametrize(
    ("user_id", "button"), [(3, "mm:start:join"), (99, "mm:start:key")]
)
@pytest.mark.parametrize("on_board", [True, False])
async def test_old_join_button_opens_start_and_does_not_join(
    store, monkeypatch, user_id, button, on_board
):
    """새 참여는 강화·파괴 소식도 켠다. 그 말이 있는 동의 화면을 거쳐야 한다."""

    async def characters(*args):
        return [start.service.CharacterInfo("o", "캐릭", 200, True)]

    async def no_picture(*args):
        return None

    async def no_key(*args):
        return KeyState.NONE

    async def edit(**kwargs):
        edits.append(kwargs)

    for name in ("is_member", "has_personal_key"):
        fake = getattr(commands if name == "has_personal_key" else service, name)
        monkeypatch.setattr(people, name, fake)
    monkeypatch.setattr(start.service, "get_characters", characters)
    monkeypatch.setattr(start, "render_list", no_picture)
    monkeypatch.setattr(start, "key_state", no_key)
    start._OPEN_COOLDOWN._buckets.clear()
    edits: list[dict] = []
    message = _Message(ephemeral=not on_board)
    interaction = _interaction(commands.JOIN_ID, user_id=user_id, message=message)
    interaction.edit_original_response = edit
    await commands.handle_component(interaction)
    assert store.members == [1, 2]
    answers = interaction.response.sent if on_board else interaction.response.edited
    assert len(answers) == 1 and (not on_board or answers[0]["ephemeral"] is True)
    shown = (answers + edits)[-1]
    assert button in [b.custom_id for b in shown["view"].children]
    assert message.deleted is on_board  # 옛 현황판에는 명단이 있다


async def test_leave_from_an_old_board_answers_privately_and_removes_it(store):
    interaction = await _click(commands.LEAVE_ID, user_id=1)
    assert store.members == [2]
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True and _shown(sent)[1] == [commands.JOIN_ID]
    assert interaction.message.deleted


async def test_my_status_message_is_changed_in_place(store):
    message = _Message(ephemeral=True)
    interaction = await _click(commands.LEAVE_ID, message=message)
    assert interaction.response.sent == [] and not message.deleted
    assert _shown(interaction.response.edited[0])[1] == [commands.JOIN_ID]


async def test_settings_show_only_my_status(store):
    interaction = _interaction()
    await commands.handle_settings(DEPS, interaction)
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True and _shown(sent)[1] == [commands.LEAVE_ID]
    # 키를 지운 참여자는 참여가 남아 있고, 그대로 두거나 취소할 수 있다.
    store.keys.remove(1)
    interaction = _interaction()
    await commands.handle_settings(DEPS, interaction)
    text, ids = _shown(interaction.response.sent[0])
    assert "API 키를 등록하면" in text and ids == [commands.JOIN_ID, commands.LEAVE_ID]


async def test_only_managers_are_told_to_pick_a_channel_again(store):
    store.stopped = True
    member = _interaction(user_id=2)
    await commands.handle_settings(DEPS, member)
    text, _ = _shown(member.response.sent[0])
    assert "없어져" not in text and "소식을 올리는 채널이 없어요" in text
    manager = _interaction(manager=True)
    await commands.handle_settings(DEPS, manager)
    text, _ = _shown(manager.response.sent[0])
    assert "참여자만 보던 방식이 없어져" in text and "`/소식알림 켜기`" in text
    store.members = []
    manager = await _click("mm:news:position:main", manager=True)
    [notice] = manager.followups
    assert notice["ephemeral"] is True and "없어져" in notice["embed"].description
    # 다시 고르면 안내가 사라진다.
    await commands.handle_enable(DEPS, _interaction(manager=True))
    manager = _interaction(manager=True)
    await commands.handle_settings(DEPS, manager)
    assert "없어" not in _shown(manager.response.sent[0])[0]


async def test_enable_picks_this_channel(store):
    store.channels = [(9, 200), (9, 300)]
    interaction = _interaction(manager=True)
    await commands.handle_enable(DEPS, interaction)
    assert store.channels == [(9, 100)]
    assert _shown(interaction.response.sent[0])[1] == ["mm:me:home"]


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"manager": False}, "서버 관리 권한"),
        ({"channel_type": discord.ChannelType.private_thread}, "비공개 스레드"),
        (
            {"options": [{"type": 3, "name": "공개", "value": "members"}]},
            "채널에 공개",
        ),
        ({"bot_permissions": discord.Permissions(view_channel=True)}, "파일 첨부"),
    ],
)
async def test_enable_is_refused(store, kwargs, reason):
    interaction = _interaction(**{"manager": True, **kwargs})
    await commands.handle_enable(DEPS, interaction)
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True and reason in sent["embed"].description
    assert store.channels == []


async def test_disable_needs_permission_and_works_on_a_stopped_channel(store):
    store.stopped = True
    member = _interaction()
    await commands.handle_disable(DEPS, member)
    assert store.stopped and member.response.sent[0]["ephemeral"] is True
    await commands.handle_disable(DEPS, _interaction(manager=True))
    assert not store.stopped
    again = _interaction(manager=True)
    await commands.handle_disable(DEPS, again)
    assert "받고 있지 않았어요" in again.response.sent[0]["embed"].description


def test_channel_command_is_shown_to_managers_only():
    from maple_mate.bot.core import MapleMateBot

    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    group = bot.tree.get_command("소식알림")
    assert group.default_permissions == discord.Permissions(manage_guild=True)
    assert group.get_command("켜기").parameters == []


async def test_position_keeps_the_place_of_a_friend_whose_check_failed(
    store, monkeypatch
):
    async def progress_on(deps, ocid, day):
        return None

    async def build_position(nexon, me, scene, weekly):
        assert set(scene.roster) == {"o1", "o2"} and "o2" not in scene.current
        return Message(discord.Embed(title="위치"))

    monkeypatch.setattr(service, "progress_on", progress_on)
    monkeypatch.setattr(commands, "build_position", build_position)
    store.channels = [(9, 100)]
    store.entries = {"o2": _entry(288.34), "gone": _entry(295.0)}
    store.progress = {"o1": 288.30}
    interaction = _interaction("mm:news:position:main")
    await commands.handle_component(interaction)
    assert interaction.followups[0]["embed"].title == "위치"


async def test_position_is_private_and_limited(store, monkeypatch):
    async def progress_on(deps, ocid, day):
        return None

    async def build_position(nexon, me, scene, weekly):
        assert me == "o1" and scene.realm is Realm.MAIN
        return Message(discord.Embed(title="위치"))

    monkeypatch.setattr(service, "progress_on", progress_on)
    monkeypatch.setattr(commands, "build_position", build_position)
    # 채널 설정은 보지 않는다 — 소식을 끈 채널에 남은 버튼도 본인에게만 답한다.
    first = await _click("mm:news:position:main")
    assert first.response.deferred[0]["ephemeral"] is True
    assert first.followups[0]["embed"].title == "위치"
    assert first.followups[0]["ephemeral"] is True
    again = await _click("mm:news:position:main", at=9)
    assert again.followups == [] and again.response.sent[0]["ephemeral"] is True
    later = await _click("mm:news:position:main", at=11)
    assert len(later.followups) == 1


async def test_position_for_non_participant_does_not_use_the_cooldown(store):
    store.members, store.keys = [1, 2, 3], {1, 2}  # 3은 키가 없는 참여자
    for user_id, at in ((3, 0), (3, 1), (99, 0)):
        interaction = await _click("mm:news:position:main", user_id=user_id, at=at)
        [sent] = interaction.response.sent
        assert sent["ephemeral"] is True and "참여하면" in sent["embed"].description


async def test_other_components_are_ignored(store):
    interaction = _interaction("mm:panel:exp")
    await commands.handle_component(interaction)
    assert not interaction.response.is_done()


# ── 넥슨 조회(실제 클라이언트) ──────────────────────────────────────────────


async def test_checks_do_not_reuse_the_spec_cache():
    # /스펙 용 30분 캐시를 쓰면 사람마다 다른 시점의 값이 섞여 없던 역전이 생긴다.
    from maple_mate.nexon.client import NexonClient

    rates = iter(["33.0", "40.0"])

    def handler(request):
        return httpx.Response(
            200, json={"character_level": 288, "character_exp_rate": next(rates)}
        )

    nexon = NexonClient("k", throttle=0.0, transport=httpx.MockTransport(handler))
    deps = SimpleNamespace(session_factory=object(), nexon=nexon)
    target = [Target(9, 1, "닉", "o1")]
    first = await service.fetch_current(deps, target)
    second = await service.fetch_current(deps, target)
    assert (first["o1"].entry.progress, second["o1"].entry.progress) == (288.33, 288.4)
    await nexon.aclose()
