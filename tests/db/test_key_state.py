"""죽은 키 — 감지, 빠지는 곳, 재등록, 통합 안내를 실제 Postgres 에서 (#109)."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime
from types import SimpleNamespace

import httpx
import pytest

from maple_mate.history.luck import summarize
from maple_mate.history.potential_service import fetch_potential_records
from maple_mate.history.service import get_history_targets, get_my_history_target
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.onboarding import key_notice
from maple_mate.registration import key_state, service
from maple_mate.registration.auto_sync import run_account_sync_job
from maple_mate.registration.key_state import KeyState
from maple_mate.registration.participants import participant_ids
from maple_mate.scheduler import fetch
from maple_mate.scheduler import service as scheduler
from tests.test_key_notice import Bot, Click

from .helpers import bot, insert
from .helpers import fetch as rows
from .test_accounts import (
    CIPHER,
    FRIEND,
    GUILD,
    ME,
    OTHER_GUILD,
    T0,
    add_characters,
    add_profile,
    add_year,
    join,
)
from .test_auto_sync import Nexon, account

pytestmark = pytest.mark.db

_NOW = datetime(2026, 12, 29, 12, tzinfo=UTC)
_INVALID = "SELECT discord_user_id FROM user_profile WHERE key_invalid_at IS NOT NULL"
_KEYS = "SELECT discord_user_id, api_key_encrypted FROM user_profile ORDER BY 1"
_FLAGS = "SELECT discord_user_id FROM user_profile WHERE key_merge_notice ORDER BY 1"


class World:
    """DB 하나, 가짜 넥슨, DM 을 받는 가짜 봇. 죽은 키를 알리는 함수까지 진짜처럼 잇는다."""

    def __init__(self, url: str, monkeypatch) -> None:
        self.url, self.monkeypatch = url, monkeypatch
        self.nexon = Nexon()
        self.bot = Bot()

    def run(self, work):
        async def go(sf):
            deps = SimpleNamespace(
                nexon=self.nexon.client(), cipher=CIPHER, session_factory=sf
            )

            async def on_dead(user_id):
                await key_notice.send_dead_key(self.bot, user_id)

            self.monkeypatch.setattr(key_state, "on_dead", on_dead)
            return await work(deps)

        return bot(self.url, go)

    def sync_job(self) -> None:
        self.run(lambda deps: run_account_sync_job(self.bot, deps))

    def dms(self) -> list[tuple[int, str]]:
        return [(user, message["embed"].title) for user, message in self.bot.dms]


@pytest.fixture
def world(user_db, monkeypatch):
    fetch._loaded.clear()
    return World(user_db, monkeypatch)


def _dead(user: int) -> tuple[int, str]:
    return user, "API 키가 더는 동작하지 않아요"


def _merged(user: int) -> tuple[int, str]:
    return user, "API 키를 하나로 모았어요"


# ── 감지 ────────────────────────────────────────────────────────────────────


def test_the_daily_job_finds_a_dead_key_and_tells_once(world, caplog):
    caplog.set_level(logging.DEBUG)
    add_profile(world.url, ME)
    add_profile(world.url, FRIEND)
    keys = rows(world.url, _KEYS)
    world.nexon.accounts = {ME: "OPENAPI00005", FRIEND: account(1)}
    for _ in range(3):
        world.sync_job()
    assert rows(world.url, _INVALID) == [(ME,)]
    assert world.dms() == [_dead(ME)]
    assert world.nexon.calls[ME, "character/list"] == 1  # 다음 날부터 부르지 않는다
    assert world.nexon.calls[FRIEND, "character/list"] == 3
    assert rows(world.url, _KEYS) == keys  # 저장된 키는 그대로다
    sent = caplog.text + str([m["embed"].to_dict() for _, m in world.bot.dms])
    secrets = {f"key-{ME}", keys[0][1], CIPHER.account_key(f"key-{ME}")}
    assert not [secret for secret in secrets if secret in sent]


@pytest.mark.parametrize("answer", ["OPENAPI00002", "OPENAPI00010", "timeout"])
def test_other_troubles_leave_the_key_alone(world, monkeypatch, answer):
    add_profile(world.url, ME)

    async def trouble(request):
        if answer == "timeout":
            raise httpx.ReadTimeout("x")
        status = 403 if answer == "OPENAPI00002" else 503
        return httpx.Response(status, json={"error": {"name": answer, "message": "x"}})

    monkeypatch.setattr(world.nexon, "_answer", trouble)
    world.sync_job()
    assert rows(world.url, _INVALID) == [] and world.dms() == []


def test_a_blocked_dm_is_not_tried_again(world):
    add_profile(world.url, ME)
    world.bot.blocked = (ME,)
    world.nexon.accounts = {ME: "OPENAPI00005"}
    world.sync_job()
    world.bot.blocked = ()
    world.sync_job()
    assert world.dms() == [] and rows(world.url, _INVALID) == [(ME,)]


def test_two_histories_at_once_tell_once(world):
    """강화 운을 여는 사이 소식이 잠재 기록을 받는다."""
    add_profile(world.url, ME)
    add_year(world.url, _NOW.date(), f"key-{ME}")
    add_characters(world.url, ME, "a")
    join(world.url, (GUILD, ME))
    world.nexon.accounts = {ME: "OPENAPI00005"}

    async def look(deps):
        [target] = await get_history_targets(deps.session_factory, GUILD)
        for _ in range(2):  # 두 번째는 무효가 되기 전에 읽어 둔 키다
            both = await asyncio.gather(
                summarize(deps, target, _NOW),
                fetch_potential_records(deps, target, [_NOW.date()], now=_NOW),
                return_exceptions=True,
            )
            assert [type(got) for got in both] == [NexonAPIError] * 2
        for marking in list(key_state._marking):
            await marking

    world.run(look)
    assert world.dms() == [_dead(ME)]


def test_a_new_key_is_not_blamed_for_the_old_one(world):
    """부르는 사이 새 키를 넣었다."""
    add_profile(world.url, ME)
    old = rows(world.url, _KEYS)[0][1]

    async def go(deps):
        sf = deps.session_factory
        async with sf() as session:
            profile = await session.get(service.UserProfile, ME)
            profile.api_key_encrypted = CIPHER.encrypt("new")
            await session.commit()
        return [await key_state.mark_invalid(sf, user, old) for user in (ME, FRIEND)]

    assert world.run(go) == [False, False]
    assert rows(world.url, _INVALID) == []


def test_the_first_time_it_died_is_kept(world):
    add_profile(world.url, ME, key_invalid_at=T0)
    key = rows(world.url, _KEYS)[0][1]
    assert not world.run(lambda d: key_state.mark_invalid(d.session_factory, ME, key))
    [(at,)] = rows(world.url, "SELECT key_invalid_at FROM user_profile")
    assert at == T0


# ── 무효인 동안 ─────────────────────────────────────────────────────────────


def test_a_dead_key_is_out_and_never_used(world):
    for user in (ME, FRIEND):
        add_profile(world.url, user)
        add_characters(world.url, user, f"o{user}")
    join(world.url, (GUILD, ME), (GUILD, FRIEND))
    subscription = {"hour": 21, "enabled": True}
    insert(
        world.url,
        "user_scheduler_subscription",
        [{"discord_user_id": user, **subscription} for user in (ME, FRIEND)],
    )

    async def look(deps):
        sf = deps.session_factory
        targets = await service.get_targets(sf, GUILD)
        histories = await get_history_targets(sf, GUILD)
        return (
            await participant_ids(sf, GUILD),  # 소식
            sorted(t.discord_user_id for t in targets),
            sorted(t.discord_user_id for t in histories),
            [s.discord_user_id for s in await scheduler.subscriptions_at_hour(sf, 21)],
        )

    everyone = [ME, FRIEND]
    assert world.run(look) == (everyone, everyone, everyone, everyone)
    key = rows(world.url, _KEYS)[0][1]
    assert world.run(lambda d: key_state.mark_invalid(d.session_factory, ME, key))
    only = [FRIEND]
    assert world.run(look) == (only, only, only, only)

    async def use(deps):
        sf = deps.session_factory
        assert await key_state.key_state(sf, ME) is KeyState.INVALID
        assert (await get_my_history_target(sf, ME)).api_key_encrypted is None
        listed, _ = await service.fetch_account_characters(
            nexon=deps.nexon, cipher=CIPHER, session_factory=sf, discord_user_id=ME
        )
        assert listed is None
        assert (await fetch.load(deps, ME)).characters == ()

    world.run(use)
    assert not world.nexon.calls


# ── 재등록 ──────────────────────────────────────────────────────────────────

_KEPT = {
    "user_profile": "discord_user_id, representative_ocid",
    # `missed_on` 에는 같은 계정인지 새 목록으로 볼 때까지 표시가 남는다 (test_auto_sync.py)
    "user_character": "discord_user_id, ocid, maple_nickname, level, world, pinned,"
    " excluded, scheduler_hidden, created_at",
    "user_scheduler_subscription": "*",
    "user_notification": "*",
    "news_member": "*",
    "guild_welcome": "*",
    "user_exp_snapshot": "*",
}


def _kept(url: str) -> dict[str, list]:
    return {
        table: sorted(rows(url, f"SELECT {columns} FROM {table}"), key=repr)
        for table, columns in _KEPT.items()
    }


def test_a_new_key_brings_everything_back(world):
    add_profile(world.url, ME, representative_ocid="pin")
    add_characters(world.url, ME, "auto", "rep")
    add_characters(world.url, ME, "pin", pinned=True, scheduler_hidden=True)
    add_characters(world.url, ME, "out", excluded=True)
    me = {"discord_user_id": ME}
    insert(
        world.url,
        "user_scheduler_subscription",
        [me | {"hour": 8, "enabled": True, "excluded_categories": "길드"}],
    )
    insert(world.url, "user_notification", [me | {"kind": "sunday"}])
    member = me | {"created_at": T0, "enhance_news": False, "destroy_news": True}
    insert(
        world.url,
        "news_member",
        [member | {"guild_id": guild} for guild in (GUILD, OTHER_GUILD)],
    )
    insert(world.url, "guild_welcome", [me | {"guild_id": GUILD}])
    record = me | {"ocid": "pin", "character_level": 200, "realm": "본서버"}
    record |= {"snapshot_date": date(2026, 12, 1), "fetched_at": T0}
    insert(world.url, "user_exp_snapshot", [record])
    before = _kept(world.url)
    assert all(before.values())

    world.nexon.accounts = {ME: "OPENAPI00005"}
    world.sync_job()
    assert rows(world.url, _INVALID) == [(ME,)] and _kept(world.url) == before

    class Accepts:
        async def verify_personal_key(self, key):
            return True

    def register(deps):
        return service.register_key(
            nexon=Accepts(),
            cipher=CIPHER,
            session_factory=deps.session_factory,
            discord_user_id=ME,
            api_key=f"new-{ME}",
        )

    assert world.run(register).ok
    assert rows(world.url, _INVALID) == [] and _kept(world.url) == before
    for guild in (GUILD, OTHER_GUILD):
        assert world.run(lambda d: participant_ids(d.session_factory, guild)) == [ME]
    world.sync_job()  # 새 키도 죽으면 한 번 더 알린다
    assert world.dms() == [_dead(ME)] * 2


# ── 키 통합 안내 ────────────────────────────────────────────────────────────

BLOCKED, DEAD, NO_KEY = 103, 104, 105


def _add_merged(world: World) -> None:
    for user in (ME, BLOCKED):
        add_profile(world.url, user, key_merge_notice=True)
    add_profile(world.url, DEAD, key_merge_notice=True, key_invalid_at=T0)
    add_profile(world.url, NO_KEY, key=None, key_merge_notice=True)
    add_profile(world.url, FRIEND)
    world.nexon.accounts = {user: [] for user in (ME, BLOCKED, FRIEND)}
    world.bot.blocked = (BLOCKED,)


def test_merge_notices_go_out_with_the_first_job_only(world):
    _add_merged(world)
    world.sync_job()
    assert world.dms() == [_merged(ME)]
    assert rows(world.url, _FLAGS) == [(BLOCKED,), (DEAD,), (NO_KEY,)]
    world.bot.blocked = ()
    world.sync_job()
    assert world.dms() == [_merged(ME)]


def test_whoever_missed_the_dm_sees_it_on_the_next_screen(world):
    _add_merged(world)
    world.sync_job()

    async def open_twice(deps):
        shown = {}
        for user in (ME, BLOCKED, DEAD, NO_KEY, FRIEND):
            click = Click()
            click.user = SimpleNamespace(id=user)
            for _ in range(2):
                await key_notice.show_merge_notice(deps, click)
            shown[user] = len(click.sent)
        return shown

    shown = world.run(open_twice)
    assert shown == {ME: 0, BLOCKED: 1, DEAD: 0, NO_KEY: 0, FRIEND: 0}
    assert rows(world.url, _FLAGS) == [(DEAD,), (NO_KEY,)]


def test_a_screen_seen_first_replaces_the_dm(world):
    _add_merged(world)
    click = Click()
    click.user = SimpleNamespace(id=ME)
    world.run(lambda deps: key_notice.show_merge_notice(deps, click))
    world.sync_job()
    assert len(click.sent) == 1 and world.dms() == []


def test_a_key_changed_meanwhile_needs_no_notice(world):
    """보내지 못해 표시를 되돌릴 때 그 사이 넣은 새 키에는 켜지 않는다."""
    add_profile(world.url, ME, key_merge_notice=True)

    async def go(deps):
        async def send():
            async with deps.session_factory() as session:
                profile = await session.get(service.UserProfile, ME)
                profile.api_key_encrypted = CIPHER.encrypt("new")
                await session.commit()
            return False

        return await key_state.tell_merge(deps.session_factory, ME, send)

    assert world.run(go) is False
    assert rows(world.url, _FLAGS) == []
