"""서버 소식 잡 단위테스트 (ADR-0031). DB·넥슨·디스코드는 페이크로 막고 제어흐름만 본다."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from types import SimpleNamespace

import discord
import httpx
import pytest

from maple_mate.news import broadcast, service
from maple_mate.news.messages import Message, Scene
from maple_mate.news.rules import DAY_START_HOUR, Entry, Event, Kind, PairState
from maple_mate.news.service import Current
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.onboarding import renewal_notice
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .news_helpers import CONFIG, news_in, nothing_achieved

NOW = datetime(2027, 1, 8, 22, 45, tzinfo=KST)
NAMES = {1: "예린", 2: "서준", 3: "지훈"}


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
        self.boards: list[tuple[int, int]] = []
        self.fetched = 0

        async def participant_ids(sf, guild_id):
            return [m for m in self.members if m in self.keys]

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
        monkeypatch.setattr(broadcast, "find_achieved", nothing_achieved)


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
    """build_message 를 기록용으로 대체 — (이벤트, 장면)."""
    recorded: list = []

    async def build_message(nexon, event, scene, *, motion):
        recorded.append((event, scene))
        files = ((f"{scene.realm.name}.png", b"x"),)
        return Message(scene.realm.value, as_of=scene.now, files=files)

    monkeypatch.setattr(broadcast, "build_message", build_message)
    return recorded


DEPS = SimpleNamespace(
    config=CONFIG, cipher=None, session_factory=object(), nexon=object()
)


async def _check(guild=None, realm=Realm.MAIN, now=NOW) -> list[Message]:
    plan = await broadcast.plan_realm(DEPS, guild or _guild(), realm)
    if plan is None:
        return []
    check = broadcast.Check(now, await service.fetch_current(DEPS, plan.targets))
    return await broadcast.check_realm(DEPS, 9, plan, check)


# ── 확인 ────────────────────────────────────────────────────────────────────


async def test_first_check_is_silent_then_overtake_is_reported(store, built):
    store.progress = {"o1": 288.30, "o2": 288.20}
    assert await _check() == []
    assert set(store.entries) == {"o1", "o2"}
    store.progress["o2"] = 288.34
    assert len(await _check()) == 1
    [(event, scene)] = built
    assert event.actor == "o2"
    assert scene.caption == "67일 만에"
    assert scene.names == {"o1": "예린", "o2": "서준"}
    # 같은 값으로 다시 확인하면(봇 재시작 포함) 되풀이하지 않는다.
    assert await _check() == []


@pytest.mark.parametrize("motion", [True, False])
async def test_the_card_moves_only_when_it_is_on(store, monkeypatch, motion):
    asked = []

    async def build_message(nexon, event, scene, **kwargs):
        asked.append(kwargs["motion"])
        return Message("소식")

    monkeypatch.setattr(broadcast, "build_message", build_message)
    monkeypatch.setattr(DEPS, "config", SimpleNamespace(card_motion=motion))
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    store.progress["o2"] = 288.4
    assert len(await _check()) == 1
    assert asked == [motion]


@pytest.mark.parametrize(
    ("event", "led", "caption"),
    [
        (Event(Kind.OVERTAKE, "o2", ("o1",)), 67, "67일 만에"),
        (Event(Kind.OVERTAKE, "o2", ("o1",)), None, "이제 1위"),
        # 되찾은 날은 소식의 첫 줄과 같은 말이다. 기록을 다시 세지 않는다
        (Event(Kind.RECLAIM, "o2", ("o1",), days=3), 67, "사흘 만에"),
    ],
)
async def test_the_line_under_an_overtake(monkeypatch, event, led, caption):
    async def days_led(*_):
        return led

    monkeypatch.setattr(service, "days_led", days_led)
    roster = {"o1": Entry(288, 288.3), "o2": Entry(288, 288.34)}
    scene = Scene(Realm.MAIN, {}, {}, roster, NOW)
    assert await broadcast._caption(DEPS, event, scene) == caption


async def test_alone_is_not_compared_or_fetched(store, built):
    store.members = [1]
    assert await _check() == []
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
    await _check(guild=_guild({1: "예린", 3: "지훈"}))
    assert store.pruned == [(Realm.MAIN, ["o1", "o3"])]


async def test_stale_state_is_dropped_while_nobody_to_compare(store, built):
    # 혼자 남은 동안의 묵은 값으로 재개 첫 확인에 역전이 쏟아지면 안 된다.
    await _check()
    store.members = [1]
    await _check()
    assert store.entries == {} and store.pairs == {}
    store.members, store.progress["o1"] = [1, 3], 291.0
    assert await _check() == []


async def test_a_day_starts_at_eight(store, built):
    # 자정 직후의 재역전은 같은 날로 보아 걸러진다("하루 만에"가 아니다).
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    assert len(await _check(now=NOW.replace(hour=23, minute=45))) == 1
    store.progress["o1"] = 288.4
    midnight = (NOW + timedelta(days=1)).replace(hour=0, minute=15)
    assert await _check(now=midnight) == []


async def test_failed_character_keeps_its_state(store, built):
    store.entries = {"o1": _entry(288.3), "o2": _entry(288.2)}
    store.progress = {"o2": 288.5}
    assert await _check() == []
    assert store.entries["o1"].progress == 288.3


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
    # 키를 등록하면 다시 나온다. 그 첫 확인은 조용하다(지훈이 맨 앞으로 들어와도).
    store.keys.add(3)
    store.progress["o3"] = 290.0
    assert await _check() == []
    assert set(store.entries) == {"o1", "o2", "o3"}


async def test_a_level_up_waits_for_the_daily_news(store, built):
    store.entries = {"o1": _entry(288.9), "o2": _entry(284.9)}
    store.pairs = {("o1", "o2"): PairState("o1", 4.0)}
    store.progress = {"o1": 289.1, "o2": 285.1}
    assert await _check(now=NOW.replace(hour=9, minute=45)) == []
    assert store.entries["o1"].level == 289


async def test_an_older_level_from_nexon_is_not_news_twice(store, built):
    # 285 → 284(옛 값) → 285. 그 사이 순위가 바뀐 것을 다시 알리지 않는다.
    store.entries = {"o1": _entry(284.9), "o2": _entry(285.0)}
    store.pairs = {("o1", "o2"): PairState("o2", 0.1)}
    store.progress = {"o1": 285.1, "o2": 285.0}
    assert len(await _check()) == 1
    store.progress["o1"] = 284.9
    assert await _check(now=NOW + timedelta(days=1)) == []
    assert store.entries["o1"].progress == 285.1
    store.progress["o1"] = 285.1
    assert await _check(now=NOW + timedelta(days=1, minutes=15)) == []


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
            return [Message("본", as_of=NOW)]
        raise RuntimeError("boom")

    monkeypatch.setattr(broadcast, "check_realm", check_realm)
    _both_realms(store)
    bad, good = _Dest(100, fail=error), _Dest(200)
    store.channels = [(9, 100), (9, 200)]
    bot = SimpleNamespace(
        get_guild=lambda gid: _guild(), get_channel={100: bad, 200: good}.get
    )
    await broadcast.run_news_job(bot, DEPS)
    assert [news_in(m) for m in good.sent] == [[("본", "")]]
    ids = [b.custom_id for b in good.sent[0]["view"].children]
    assert ids == ["mm:me:home"]
    assert good.sent[0]["allowed_mentions"].users is False


class _Flaky(_Dest):
    """둘째로 보낸 글만 실패하는 채널."""

    async def send(self, **kwargs):
        self.tried = getattr(self, "tried", 0) + 1
        if self.tried == 2:
            raise self.fail
        self.sent.append(kwargs)


async def _send_four(channel):
    """한 건씩 네 건. (센 수, 채널에 온 글)"""
    bot = SimpleNamespace(get_channel=lambda cid: channel)
    messages = [Message(f"소식{i}", as_of=NOW) for i in range(1, 5)]
    count = await broadcast._send(bot, DEPS, [(9, 100)], messages, apart=True)
    return count, [title for sent in channel.sent for title, _ in news_in(sent)]


@pytest.fixture
def stopped(monkeypatch) -> list:
    """멈춘 채널. 보낸 수는 세지 않는다."""
    channels = []

    async def stop_channel(sf, guild_id, channel_id):
        channels.append((guild_id, channel_id))

    async def count(*args):
        pass

    monkeypatch.setattr(service, "stop_channel", stop_channel)
    monkeypatch.setattr(broadcast.metrics, "count", count)
    return channels


@pytest.mark.parametrize("status", [400, 429, 500, 503])
async def test_a_failed_piece_costs_only_itself(stopped, status):
    channel = _Flaky(fail=_http(discord.HTTPException, status))
    assert await _send_four(channel) == (3, ["소식1", "소식3", "소식4"])
    assert stopped == []


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (discord.NotFound, 404, 10003),
        (discord.Forbidden, 403, 50001),
        (discord.Forbidden, 403, 50013),
    ],
)
async def test_nothing_more_goes_to_a_closed_channel(stopped, error, status, code):
    response = SimpleNamespace(status=status, reason="x")
    channel = _Flaky(fail=error(response, {"code": code, "message": "x"}))
    assert await _send_four(channel) == (1, ["소식1"])
    assert channel.tried == 2 and stopped == [(9, 100)]


async def _run_job(store, guild=None):
    """잡을 한 번 돌려 채널에 온 메시지를 돌려준다."""
    dest = _Dest()
    store.channels = [(9, 100)]
    guild = guild or _guild(NAMES | {4: "민지"})
    bot = SimpleNamespace(get_guild=lambda gid: guild, get_channel=lambda cid: dest)
    await broadcast.run_news_job(bot, DEPS)
    return dest.sent


async def test_news_of_each_realm_is_its_own_message(store, built):
    _both_realms(store)
    store.progress |= {"o2": 288.4, "o4": 281.4}
    main, challengers = await _run_job(store)
    assert main["content"].startswith("**본서버**") and "embeds" not in main
    assert challengers["content"].startswith("**챌린저스**")
    assert [m["files"][0].filename for m in (main, challengers)] == [
        "MAIN.png",
        "CHALLENGERS.png",
    ]
    assert [m["silent"] for m in (main, challengers)] == [False, True]


async def test_one_that_cannot_be_made_does_not_stop_the_other(store, monkeypatch):
    async def build_message(nexon, event, scene, *, motion):
        if event.actor == "o2":
            raise RuntimeError("boom")
        return Message(event.actor, as_of=scene.now)

    monkeypatch.setattr(broadcast, "build_message", build_message)
    store.members = store.keys = {1, 2, 3}
    store.entries = {
        f"o{i}": _entry(p) for i, p in ((1, 288.3), (2, 288.2), (3, 288.1))
    }
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 288.5}
    [sent] = await _run_job(store)
    assert sent["content"].startswith("**o3**")


def _news(title, **kwargs) -> Message:
    files = ((f"{title}.png", b"x"),)
    return Message(title, ("글",), NOW, files=files, **kwargs)


def test_news_is_content_and_a_notice_is_an_embed():
    one = broadcast.payload([_news("한 건")])
    when = "2027년 1월 8일 오후 10:45 확인 · NEXON Open API"
    assert one["content"] == f"**한 건**\n글\n-# {when}" and "embeds" not in one
    assert [file.filename for file in one["files"]] == ["한 건.png"]
    notice = broadcast.payload([_news("안내", bundled=True)])
    [embed] = notice["embeds"]
    assert (embed.title, embed.description) == ("안내", "글")
    assert embed.footer.text == when
    assert embed.image.url == "attachment://안내.png"
    # 임베드를 끄면 안내가 빈 메시지가 된다
    assert not {"content", "suppress_embeds"} & notice.keys()


def test_two_realms_show_both_cards():
    both = broadcast.payload([_news("main"), _news("challengers")])
    pictures = [embed.image.url for embed in both["embeds"]]
    assert pictures == ["attachment://main.png", "attachment://challengers.png"]
    assert [file.filename for file in both["files"]] == ["main.png", "challengers.png"]
    assert "content" not in both


@pytest.mark.parametrize(
    ("silent", "expected"),
    [([True], True), ([False], False), ([True, True], True), ([True, False], False)],
)
def test_one_loud_piece_makes_the_message_loud(silent, expected):
    messages = [_news(str(i), silent=quiet) for i, quiet in enumerate(silent)]
    assert broadcast.payload(messages)["silent"] is expected


async def test_an_outage_only_delays_the_news(store, built):
    _both_realms(store)
    before = dict(store.entries)
    store.progress = {}
    for _ in range(2):
        assert await _run_job(store) == []
    assert store.entries == before
    store.progress = {"o1": 288.3, "o2": 288.4}  # 챌린저스는 아직이다
    [main] = await _run_job(store)
    assert "본서버" in main["content"]
    store.progress |= {"o3": 281.3, "o4": 281.4}
    [challengers] = await _run_job(store)
    assert "챌린저스" in challengers["content"]


async def test_one_failed_friend_does_not_delay_the_news(store, built):
    _both_realms(store)
    store.progress = {"o1": 288.3, "o2": 288.4, "o3": 281.3}
    assert len(await _run_job(store)) == 1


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
        deps = SimpleNamespace(
            config=CONFIG, cipher=None, session_factory=object(), nexon=self.nexon
        )
        await broadcast.run_news_job(bot, deps)
        return {guild_id: len(dest.sent) for guild_id, dest in self.dest.items()}


@pytest.fixture
def servers(store, monkeypatch) -> _Servers:
    return _Servers(monkeypatch)


async def test_same_overtake_goes_to_every_server_with_its_own_names(servers, built):
    assert await servers.run() == {9: 1, 10: 1}
    assert [event.actor for event, _ in built] == ["o2", "o2"]
    assert [scene.names for _, scene in built] == [
        {"o1": "예린", "o2": "서준"},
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
    # 지훈(3)은 두 서버의 멤버지만 서버 9에만 참여했다. 두 서버 모두에서 맨 앞으로 나선다.
    servers.joined[9] = [1, 2, 3]
    servers.entries[9, Realm.MAIN]["o3"] = _entry(287.0)
    servers.nexon.progress["o3"] = 288.9
    assert await servers.run() == {9: 2, 10: 1}
    *mine, (event, other) = built
    assert "o3" in {e.actor for e, _ in mine} and "o3" in mine[0][1].roster
    assert event.actor == "o2"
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
    assert [scene.names["o1"] for _, scene in built[before:]] == ["탱커"]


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
async def test_job_removes_old_boards(store, monkeypatch, error, left):
    # 현황판에는 나중에 참여를 취소한 사람의 이름도 남아 있다. 일시 오류만 다음에 다시 한다.
    deleted = []
    monkeypatch.setattr(renewal_notice, "settled", lambda: True)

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
    deps = SimpleNamespace(
        config=CONFIG, cipher=None, session_factory=object(), nexon=nexon
    )
    target = [Target(9, 1, "닉", "o1")]
    first = await service.fetch_current(deps, target)
    second = await service.fetch_current(deps, target)
    assert (first["o1"].entry.progress, second["o1"].entry.progress) == (288.33, 288.4)
    await nexon.aclose()
