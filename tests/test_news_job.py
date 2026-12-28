"""서버 소식 잡·버튼 단위테스트 (ADR-0031). DB·넥슨·디스코드는 페이크로 막고 제어흐름만 본다."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.news import broadcast, commands, service
from maple_mate.news.messages import Message
from maple_mate.news.rules import Entry, PairState
from maple_mate.news.service import Current, NewsChannel
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

NOW = datetime(2027, 1, 8, 22, 45, tzinfo=KST)
NAMES = {1: "동민", 2: "수찬", 3: "진혁"}


def _entry(progress: float) -> Entry:
    return Entry(int(progress), progress)


def _guild(members=NAMES, chunked=True):
    return SimpleNamespace(
        id=9,
        chunked=chunked,
        get_member=lambda uid: (
            SimpleNamespace(display_name=members[uid]) if uid in members else None
        ),
    )


def _http(cls, status):
    return cls(SimpleNamespace(status=status, reason="x"), "x")


def _channel(**kwargs) -> NewsChannel:
    base = dict(
        guild_id=9, channel_id=100, private=False, board_message_id=None, thread_id=None
    )
    return NewsChannel(**{**base, **kwargs})


class _Store:
    """service 의 DB 함수를 대신하는 메모리 저장소."""

    def __init__(self, monkeypatch) -> None:
        self.members = [1, 2]
        self.realms = {1: Realm.MAIN, 2: Realm.MAIN, 3: Realm.MAIN}
        self.progress = {"o1": 288.30, "o2": 288.34, "o3": 287.0}
        self.entries: dict[str, Entry] = {}
        self.pairs: dict = {}
        self.pruned: list = []
        self.channels: list[NewsChannel] = []
        self.updates: list[dict] = []
        self.fetched = 0

        async def member_ids(sf, guild_id):
            return list(self.members)

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            return [
                Target(guild_id, uid, f"닉{uid}", f"o{uid}")
                for uid in user_ids
                if self.realms[uid] is realm
            ]

        async def prune(sf, guild_id, realm, ocids):
            self.pruned.append((realm, sorted(ocids)))

        async def fetch_current(deps, targets, cache=None):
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

        async def days_led(sf, guild_id, loser, winner, today):
            return 67

        async def enabled_channels(sf, guild_id=None):
            return list(self.channels)

        async def update_channel(sf, guild_id, channel_id, **values):
            self.updates.append(values)

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(commands, "get_targets", get_targets)


@pytest.fixture
def store(monkeypatch) -> _Store:
    return _Store(monkeypatch)


@pytest.fixture
def built(monkeypatch) -> list:
    """build_message 를 기록용으로 대체 — (이벤트, 장면, 밤사이?)."""
    recorded: list = []

    async def build_message(nexon, events, scene, *, overnight):
        recorded.append((events, scene, overnight))
        return Message(discord.Embed(title="t"))

    monkeypatch.setattr(broadcast, "build_message", build_message)
    return recorded


DEPS = SimpleNamespace(session_factory=object(), nexon=object())


async def _check(guild=None, realm=Realm.MAIN, now=NOW):
    return await broadcast.check_guild(DEPS, guild or _guild(), realm, now, {})


# ── 확인 ────────────────────────────────────────────────────────────────────


async def test_first_check_is_silent_then_overtake_is_reported(store, built):
    store.progress = {"o1": 288.30, "o2": 288.20}
    assert await _check() is None
    assert set(store.entries) == {"o1", "o2"}
    store.progress["o2"] = 288.34
    assert await _check() is not None
    events, scene, overnight = built[0]
    assert [e.actor for e in events] == ["o2"]
    assert scene.caption == "67일 만에 바뀐 1위"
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
    assert store.pruned == [(Realm.MAIN, ["o1"]), (Realm.CHALLENGERS, ["o2", "o3"])]


async def test_departed_member_is_dropped(store, built):
    await _check(guild=_guild({1: "동민"}))
    assert store.pruned == [(Realm.MAIN, ["o1"])]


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
    assert built[0][1].forecast == "이 속도면 10일쯤 뒤에 역전이에요."
    then.clear()
    store.entries["o2"] = _entry(287.0)
    store.pairs = {("o1", "o2"): PairState("o1", 1.7)}
    await _check()
    assert built[1][1].forecast == ""


# ── 잡 ──────────────────────────────────────────────────────────────────────


class _Dest:
    def __init__(self, id=100, fail=False):
        self.id, self.fail, self.sent = id, fail, []

    async def send(self, **kwargs):
        if self.fail:
            raise _http(discord.Forbidden, 403)
        self.sent.append(kwargs)


async def test_job_without_channels_calls_nothing(store):
    bot = SimpleNamespace(get_guild=lambda gid: pytest.fail("호출되면 안 됨"))
    await broadcast.run_news_job(bot, DEPS)
    assert store.fetched == 0


async def test_job_skips_guild_until_members_are_loaded(store):
    store.channels = [_channel()]
    bot = SimpleNamespace(get_guild=lambda gid: _guild(chunked=False))
    await broadcast.run_news_job(bot, DEPS)
    assert store.pruned == []  # 전원이 떠난 것으로 오해해 기억을 지우지 않는다


async def test_job_sends_and_one_failure_does_not_stop_others(store, monkeypatch):
    async def check_guild(deps, guild, realm, now, cache):
        if realm is Realm.MAIN:
            return Message(discord.Embed(title="본"))
        raise RuntimeError("boom")

    monkeypatch.setattr(broadcast, "check_guild", check_guild)
    bad, good = _Dest(100, fail=True), _Dest(200)
    store.channels = [_channel(channel_id=100), _channel(channel_id=200)]
    bot = SimpleNamespace(
        get_guild=lambda gid: _guild(), get_channel={100: bad, 200: good}.get
    )
    await broadcast.run_news_job(bot, DEPS)
    assert [m["embed"].title for m in good.sent] == ["본"]
    ids = [b.custom_id for b in good.sent[0]["view"].children]
    assert ids == ["mm:news:position:main", "mm:news:board"]
    assert good.sent[0]["allowed_mentions"].users is False


async def test_private_news_goes_to_the_thread(store):
    thread, channel = _Dest(300), _Dest(100)
    bot = SimpleNamespace(get_channel={100: channel, 300: thread}.get)
    target = _channel(private=True, thread_id=300)
    assert await broadcast._destination(bot, DEPS, target) is thread


async def test_deleted_thread_is_recreated_and_members_invited(store):
    added: list[int] = []

    class _Thread(_Dest):
        async def add_user(self, user):
            added.append(user.id)

    class _Text(_Dest):
        guild = SimpleNamespace(id=9)

        async def create_thread(self, **kwargs):
            assert kwargs["type"] is discord.ChannelType.private_thread
            assert kwargs["invitable"] is False
            return _Thread(301)

    async def fetch_channel(cid):
        raise _http(discord.NotFound, 404)

    bot = SimpleNamespace(get_channel={100: _Text()}.get, fetch_channel=fetch_channel)
    target = _channel(private=True, thread_id=300)
    result = await broadcast._destination(bot, DEPS, target)
    assert result.id == 301 and added == [1, 2]
    assert store.updates == [{"news_thread_id": 301}]


async def test_private_news_never_falls_back_to_the_channel(store):
    # 일시 장애로 스레드를 못 찾으면 이번 소식은 건너뛴다 — 채널에 공개하지 않는다.
    async def fetch_channel(cid):
        raise _http(discord.HTTPException, 500)

    bot = SimpleNamespace(get_channel={100: _Dest()}.get, fetch_channel=fetch_channel)
    target = _channel(private=True, thread_id=300)
    assert await broadcast._destination(bot, DEPS, target) is None


# ── 버튼·명령 ───────────────────────────────────────────────────────────────


class _Response:
    def __init__(self):
        self.sent, self.modals, self.deferred = [], [], 0

    def is_done(self):
        return bool(self.deferred or self.sent)

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)

    async def send_modal(self, modal):
        self.modals.append(modal)

    async def defer(self, **kwargs):
        self.deferred += 1


def _interaction(custom_id="", user_id=1, at=0.0, enabled=True, channel=None):
    edits, followups = [], []

    async def edit(**kwargs):
        edits.append(kwargs["embed"].description)

    async def send(**kwargs):
        followups.append(kwargs)

    async def original_response():
        return SimpleNamespace(id=555)

    deps = SimpleNamespace(
        session_factory=object(),
        nexon=object(),
        config=SimpleNamespace(news_enabled=enabled),
    )
    return SimpleNamespace(
        data={"custom_id": custom_id},
        created_at=datetime.fromtimestamp(1_000_000 + at, tz=timezone.utc),
        guild=_guild(),
        guild_id=9,
        channel_id=100,
        channel=channel,
        user=SimpleNamespace(id=user_id),
        client=SimpleNamespace(deps=deps),
        message=SimpleNamespace(edit=edit),
        response=_Response(),
        followup=SimpleNamespace(send=send),
        original_response=original_response,
        app_permissions=discord.Permissions.none(),
        edits=edits,
        followups=followups,
    )


@pytest.fixture(autouse=True)
def fresh_cooldowns():
    commands._POSITION_COOLDOWN._buckets.clear()
    commands._SETTING_COOLDOWN._buckets.clear()


@pytest.fixture
def membership(store, monkeypatch):
    async def join(sf, guild_id, user_id):
        store.members.append(user_id)

    async def leave(sf, guild_id, user_id):
        store.members.remove(user_id)

    async def get_characters(sf, guild_id, user_id):
        return ["캐릭터"] if user_id != 99 else []

    monkeypatch.setattr(service, "join", join)
    monkeypatch.setattr(service, "leave", leave)
    monkeypatch.setattr(commands, "get_characters", get_characters)
    return store


async def test_join_and_leave_edit_the_board_in_place(membership):
    joining = _interaction(commands.JOIN_ID, user_id=3)
    await commands.handle_component(joining)
    assert "**본서버** 동민, 수찬, 진혁" in joining.edits[0]
    assert joining.response.sent == []  # 새 메시지를 만들지 않는다
    leaving = _interaction(commands.LEAVE_ID, user_id=3)
    leaving.created_at += timedelta(seconds=10)
    await commands.handle_component(leaving)
    assert "진혁" not in leaving.edits[0]


async def test_join_without_character_opens_the_register_dialog(membership):
    interaction = _interaction(commands.JOIN_ID, user_id=99)
    await commands.handle_component(interaction)
    assert isinstance(interaction.response.modals[0], commands.JoinModal)
    assert 99 not in membership.members


async def test_leaving_removes_from_dormant_threads_too(membership, monkeypatch):
    # 지금은 채널 전체로 켜져 있어도 예전 스레드가 남아 있으면 내보낸다.
    changed = []

    async def find_thread(bot, thread_id):
        return SimpleNamespace(id=thread_id), False

    async def set_thread_member(thread, user_id, *, present):
        changed.append((thread.id, user_id, present))

    monkeypatch.setattr(broadcast, "find_thread", find_thread)
    monkeypatch.setattr(broadcast, "set_thread_member", set_thread_member)
    membership.channels = [
        _channel(thread_id=300),
        _channel(channel_id=200, private=True, thread_id=400),
    ]
    await commands.handle_component(_interaction(commands.LEAVE_ID, user_id=1))
    assert changed == [(300, 1, False), (400, 1, False)]
    changed.clear()
    await commands.handle_component(_interaction(commands.JOIN_ID, user_id=3))
    assert changed == [(400, 3, True)]


async def test_board_hides_nothing_but_participants(store):
    embed = await commands.build_board(DEPS, _guild(), private=False)
    assert "진혁" not in embed.description
    store.members = [1]
    embed = await commands.build_board(DEPS, _guild(), private=True)
    assert "두 명이 모이면" in embed.description
    assert "서버 관리자는 참여하지 않아도" in embed.description


async def test_enable_requires_the_flag(store):
    interaction = _interaction(enabled=False)
    await commands.handle_enable(interaction.client.deps, interaction, private=False)
    assert interaction.response.sent[0]["ephemeral"] is True
    assert "준비 중" in interaction.response.sent[0]["embed"].description


async def test_private_enable_lists_missing_permissions(store):
    channel = object.__new__(discord.TextChannel)
    interaction = _interaction(channel=channel)
    await commands.handle_enable(interaction.client.deps, interaction, private=True)
    text = interaction.response.sent[0]["embed"].description
    assert "비공개 스레드 만들기" in text and "공개: 채널 전체" in text


async def test_new_board_replaces_the_old_one(store):
    deleted = []

    async def delete():
        deleted.append(True)

    channel = SimpleNamespace(
        get_partial_message=lambda mid: SimpleNamespace(delete=delete)
    )
    store.channels = [_channel(board_message_id=444)]
    interaction = _interaction(commands.BOARD_ID, channel=channel)
    await commands.handle_component(interaction)
    assert "ephemeral" not in interaction.response.sent[0]  # 채널에 공개
    assert store.updates == [{"news_board_message_id": 555}] and deleted == [True]


async def test_position_is_public_and_limited(store, monkeypatch):
    async def progress_on(deps, ocid, day):
        return None

    async def build_position(nexon, me, scene, weekly):
        assert me == "o1" and scene.realm is Realm.MAIN
        return Message(discord.Embed(title="위치"))

    monkeypatch.setattr(service, "progress_on", progress_on)
    monkeypatch.setattr(commands, "build_position", build_position)
    first = _interaction("mm:news:position:main")
    await commands.handle_component(first)
    assert first.followups[0]["embed"].title == "위치"
    assert "ephemeral" not in first.followups[0]
    again = _interaction("mm:news:position:main", at=299)
    await commands.handle_component(again)
    assert again.followups == [] and again.response.sent[0]["ephemeral"] is True
    later = _interaction("mm:news:position:main", at=301)
    await commands.handle_component(later)
    assert len(later.followups) == 1


async def test_position_for_non_participant_does_not_use_the_cooldown(store):
    for at in (0, 1):
        interaction = _interaction("mm:news:position:main", user_id=3, at=at)
        await commands.handle_component(interaction)
        assert "참여하면" in interaction.response.sent[0]["embed"].description


async def test_other_components_are_ignored(store):
    interaction = _interaction("mm:panel:exp")
    await commands.handle_component(interaction)
    assert not interaction.response.is_done()
