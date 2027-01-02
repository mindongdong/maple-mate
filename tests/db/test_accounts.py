"""유저 단위 키·캐릭터·알림·참여를 실제 Postgres에서 — 봇이 쓰는 서비스 함수 그대로 (#105)."""

from __future__ import annotations

import asyncio
import secrets
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from maple_mate.compare import people
from maple_mate.history.service import get_history_targets, get_my_history_target
from maple_mate.leaderboard import service as exp
from maple_mate.news import service as news
from maple_mate.news.daily import Feat
from maple_mate.notification import service as notification
from maple_mate.notification.models import APART_KEY
from maple_mate.registration import service
from maple_mate.registration.key_state import KeyState, key_state
from maple_mate.registration.participants import participant_ids
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target
from maple_mate.scheduler import service as scheduler
from maple_mate.scheduler.models import ALERTED_KEY
from maple_mate.security.crypto import KeyCipher
from scripts.account_merge_dry_run import LEGACY_REVISION
from scripts.refresh_challengers import Refreshed, _apply

from .helpers import alembic, bot, fetch, insert, on_db

pytestmark = pytest.mark.db

MASTER = Fernet.generate_key().decode()
CIPHER = KeyCipher(MASTER)
T0 = datetime(2026, 12, 1, tzinfo=UTC)
GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102

LEGACY = (
    "registration",
    '"character"',
    "scheduler_subscription",
    "notification_subscription",
    "exp_snapshot",
)
USER_TABLES = (
    "user_profile",
    "user_character",
    "user_notification",
    "user_dm_block",
    "user_scheduler_subscription",
    "user_exp_snapshot",
    "news_member",
    "news_enhance_mark",
    "news_game_achievement",
    "guild_welcome",
    "plan_member",
)


class Nexon:
    """키는 모두 맞다고 하고, 닉네임마다 정해 둔 ocid 를 준다."""

    def __init__(self, **ocids: str):
        self.ocids = ocids

    async def verify_personal_key(self, key):
        return True

    async def get_ocid(self, nickname):
        return self.ocids[nickname]

    async def character_basic(self, ocid, date_iso=None):
        return {
            "character_level": 280,
            "character_exp_rate": "12.5",
            "world_name": "스카니아",
        }


def register_key(url: str, user: int, key: str) -> None:
    result = bot(
        url,
        lambda sf: service.register_key(
            nexon=Nexon(),
            cipher=CIPHER,
            session_factory=sf,
            discord_user_id=user,
            api_key=key,
        ),
    )
    assert result.ok


def add_profile(url: str, user: int, key: str | None = "key", **columns) -> None:
    encrypted = key and CIPHER.encrypt(f"{key}-{user}")
    insert(
        url,
        "user_profile",
        [{"discord_user_id": user, "api_key_encrypted": encrypted, **columns}],
    )


def add_characters(url: str, user: int, *ocids: str, **columns) -> None:
    insert(
        url,
        "user_character",
        [
            {
                "discord_user_id": user,
                "ocid": ocid,
                "maple_nickname": f"닉{ocid}",
                "level": 200 + i,
                "created_at": T0 + timedelta(days=i),
                **columns,
            }
            for i, ocid in enumerate(ocids)
        ],
    )


def join(url: str, *members: tuple[int, int]) -> None:
    insert(
        url,
        "news_member",
        [
            {
                "guild_id": guild,
                "discord_user_id": user,
                "created_at": T0 + timedelta(minutes=i),
            }
            for i, (guild, user) in enumerate(members)
        ],
    )


def add_legacy_keys(url: str, *rows: tuple[int, int, str | None]) -> None:
    """(서버, 유저, 키). 암호문을 직접 넘기면 그대로 넣는다."""
    insert(
        url,
        "registration",
        [
            {
                "guild_id": guild,
                "discord_user_id": user,
                "api_key_encrypted": key
                if key is None or key.startswith("gAAAA")
                else CIPHER.encrypt(key),
                "updated_at": T0,
            }
            for guild, user, key in rows
        ],
    )


def add_history(url: str, *keys: str) -> None:
    insert(
        url,
        "history_cache",
        [
            {
                "account_key": CIPHER.account_key(key),
                "type": "starforce",
                "date": date(2026, 12, 1),
                "payload": "{}",
            }
            for key in keys
        ],
    )


def add_year(url: str, today: date, *keys: str) -> None:
    """지난 1년의 스타포스 기록을 미리 받아 두었다. 모두 강화하지 않은 날이다 (#400)."""
    insert(
        url,
        "history_cache",
        [
            {
                "account_key": CIPHER.account_key(key),
                "type": "starforce",
                "date": today - timedelta(days=ago),
                "payload": '{"starforce": []}',
            }
            for key in keys
            for ago in range(1, 365)
        ],
    )


def cached(url: str, *keys: str) -> set[str]:
    """`keys` 중 이력 캐시가 남아 있는 키."""
    stored = {name for (name,) in fetch(url, "SELECT account_key FROM history_cache")}
    return {key for key in keys if CIPHER.account_key(key) in stored}


def legacy_keys(url: str, user: int) -> list[str | None]:
    rows = fetch(
        url,
        "SELECT api_key_encrypted FROM registration"
        f" WHERE discord_user_id = {user} ORDER BY guild_id",
    )
    return [key and CIPHER.decrypt(key) for (key,) in rows]


# ── 키 등록과 교체 ──────────────────────────────────────────────────────────

_KEY_STATE = (
    "SELECT key_registered_at IS NOT NULL, key_invalid_at, key_merge_notice"
    f" FROM user_profile WHERE discord_user_id = {ME}"
)


def test_first_key_records_when_it_was_registered(user_db):
    register_key(user_db, ME, "new-key")
    assert fetch(user_db, _KEY_STATE) == [(True, None, False)]
    assert bot(user_db, lambda sf: service.has_personal_key(sf, ME))
    assert not bot(user_db, lambda sf: service.has_personal_key(sf, FRIEND))
    assert fetch(user_db, "SELECT count(*) FROM registration") == [(0,)]


def test_replacing_a_key_leaves_no_trace_of_the_old_ones(user_db):
    """이관 때 고르지 않은 서버별 키까지 모두 새 키로 덮고, 그 키들의 이력 캐시도 지운다."""
    add_profile(user_db, ME, None, key_merge_notice=True, key_invalid_at=T0)
    fetch(
        user_db,
        f"UPDATE user_profile SET api_key_encrypted = '{CIPHER.encrypt('chosen')}'"
        " RETURNING 1",
    )
    add_legacy_keys(
        user_db,
        (1, ME, "chosen"),
        (2, ME, "not-chosen"),
        (3, ME, None),
        (1, FRIEND, "shared"),
        (4, ME, "shared"),
    )
    add_history(user_db, "chosen", "not-chosen", "shared", "new-key")
    old = {key for (key,) in fetch(user_db, _ALL_CIPHERTEXTS)}

    register_key(user_db, ME, "new-key")

    assert fetch(user_db, _KEY_STATE) == [(True, None, False)]
    assert legacy_keys(user_db, ME) == ["new-key"] * 4
    left = {key for (key,) in fetch(user_db, _ALL_CIPHERTEXTS)}
    assert {CIPHER.decrypt(key) for key in left & old} == {"shared"}  # 친구의 것
    # 친구도 쓰는 키의 기록은 남긴다
    assert cached(user_db, "chosen", "not-chosen", "shared", "new-key") == {
        "shared",
        "new-key",
    }
    # 다시 이관할 때 '가장 최근 서버'가 바뀌지 않는다
    assert fetch(user_db, "SELECT DISTINCT updated_at FROM registration") == [(T0,)]


_ALL_CIPHERTEXTS = (
    "SELECT api_key_encrypted FROM user_profile UNION ALL"
    " SELECT api_key_encrypted FROM registration WHERE api_key_encrypted IS NOT NULL"
)


def test_registering_the_same_key_again_revives_it_without_a_new_date(user_db):
    register_key(user_db, ME, "same")
    fetch(
        user_db,
        "UPDATE user_profile SET key_registered_at = NULL, key_invalid_at = now(),"
        " key_merge_notice = true RETURNING 1",
    )
    add_history(user_db, "same")
    assert not bot(user_db, lambda sf: service.has_personal_key(sf, ME))  # 무효

    register_key(user_db, ME, "same")
    assert fetch(user_db, _KEY_STATE) == [
        (False, None, False)
    ]  # 이관된 키는 시각을 모른다
    assert cached(user_db, "same") == {"same"}


def test_unreadable_old_keys_do_not_block_registering(user_db):
    broken = KeyCipher(Fernet.generate_key()).encrypt("x")
    insert(
        user_db,
        "user_profile",
        [{"discord_user_id": ME, "api_key_encrypted": broken}],
    )
    add_legacy_keys(user_db, (1, ME, broken), (1, FRIEND, broken))
    register_key(user_db, ME, "new-key")
    assert legacy_keys(user_db, ME) == ["new-key"]


# ── 키 삭제 ─────────────────────────────────────────────────────────────────


def add_achieved(url: str, user: int) -> None:
    """이룬 메이플 업적을 저장해 둔 사람(#309)."""
    fetch(
        url,
        "INSERT INTO news_game_achievement (discord_user_id, accounts, states, checked_at)"
        f""" VALUES ({user}, 1, '{{"숙적": true}}', '2026-12-01') RETURNING 1""",
    )


def seed_everything(url: str, user: int) -> None:
    add_profile(url, user)
    add_characters(url, user, f"a{user}", f"b{user}")
    insert(url, "user_notification", [{"discord_user_id": user, "kind": "notice"}])
    insert(url, "user_dm_block", [{"discord_user_id": user}])
    insert(url, "user_scheduler_subscription", [{"discord_user_id": user, "hour": 21}])
    snapshot = {
        "discord_user_id": user,
        "ocid": f"a{user}",
        "snapshot_date": date(2026, 12, 1),
        "realm": "본서버",
        "character_level": 280,
    }
    insert(url, "user_exp_snapshot", [snapshot])
    join(url, (GUILD, user), (OTHER_GUILD, user))
    insert(url, "guild_welcome", [{"guild_id": GUILD, "discord_user_id": user}])
    plan = {"id": user, "kind": "other", "title": "가", "start_at": T0}
    insert(url, "plan", [{**plan, "guild_id": GUILD, "creator_id": user}])
    insert(url, "plan_member", [{"plan_id": user, "discord_user_id": user}])
    mark = {"discord_user_id": user, "kind": "starforce", "seen_at": T0}
    insert(url, "news_enhance_mark", [mark])
    add_achieved(url, user)
    place = {"guild_id": GUILD, "discord_user_id": user}
    add_legacy_keys(url, (GUILD, user, f"key-{user}"), (0, user, f"old-{user}"))
    insert(url, "character", [{**place, "ocid": f"a{user}", "maple_nickname": "닉"}])
    insert(url, "scheduler_subscription", [{**place, "hour": 21}])
    insert(url, "notification_subscription", [{**place, "kind": "notice"}])
    insert(url, "exp_snapshot", [{**place, **snapshot}])
    insert(
        url,
        "news_state",
        [
            {
                "guild_id": GUILD,
                "realm": "본서버",
                "ocid": f"a{user}",
                "level": 280,
                "progress": 280.1,
            }
        ],
    )
    best = {"ocid": f"a{user}", "kind": "level", "value": 280}
    insert(url, "news_best", [best])
    line = {"ocid": f"a{user}", "realm": "본서버", "kind": "level", "detail": "{}"}
    pending = sa.text(
        "INSERT INTO news_pending (guild_id, realm, ocid, kind, detail)"
        " VALUES (1, :realm, :ocid, :kind, CAST(:detail AS jsonb))"
    )
    on_db(url, lambda conn: conn.execute(pending, line))
    add_history(url, f"key-{user}", f"old-{user}")
    add_links(url, (GUILD, user, []), (OTHER_GUILD, user, []))


def add_links(url: str, *links: tuple[int, int, list[int]]) -> None:
    """공유 링크(#367). (서버, 만든 유저, 이름이 보이는 친구들)"""
    insert(
        url,
        "share_link",
        [
            {
                "code": f"code-{secrets.token_hex(4)}",
                "guild_id": guild,
                "discord_user_id": user,
                "field": "power",
                "realm": "본서버",
                "friend_ids": friends,
                "expires_at": T0 + timedelta(days=30),
            }
            for guild, user, friends in links
        ],
    )


def owners(url: str, table: str) -> set[int]:
    return {u for (u,) in fetch(url, f"SELECT discord_user_id FROM {table}")}


def test_deleting_the_key_removes_only_that_user_everywhere(user_db):
    for user in (ME, FRIEND):
        seed_everything(user_db, user)
    insert(
        user_db,
        "news_pair_state",
        [
            {
                "guild_id": GUILD,
                "realm": "본서버",
                "ocid_a": f"a{ME}",
                "ocid_b": f"a{FRIEND}",
                "leader": f"a{ME}",
            }
        ],
    )
    assert bot(user_db, lambda sf: service.delete_user(sf, CIPHER, ME)) is True

    for table in (*USER_TABLES, *LEGACY):
        assert owners(user_db, table) == {FRIEND}, table
    for table in ("news_state", "news_best", "news_pending"):
        assert fetch(user_db, f"SELECT ocid FROM {table}") == [(f"a{FRIEND}",)], table
    assert fetch(user_db, "SELECT count(*) FROM news_pair_state") == [(0,)]
    keys = [f"{kind}-{user}" for kind in ("key", "old") for user in (ME, FRIEND)]
    assert cached(user_db, *keys) == {f"key-{FRIEND}", f"old-{FRIEND}"}

    assert bot(user_db, lambda sf: service.delete_user(sf, CIPHER, ME)) is False


def test_deleting_and_registering_at_once_do_not_block_each_other(user_db, monkeypatch):
    """둘 다 프로필부터 잠근다. 등록한 적이 없는 사람이 삭제하는 사이 키를 두 번 넣어도 차례로 끝난다."""
    forget, registering = service._forget_history, []

    async def go(sf):
        async def register():
            return await service.register_key(
                nexon=Nexon(),
                cipher=CIPHER,
                session_factory=sf,
                discord_user_id=ME,
                api_key="new-key",
            )

        async def forget_slowly(session, cipher, user, **kwargs):
            if kwargs:  # 등록
                return await forget(session, cipher, user, **kwargs)
            registering.append(asyncio.create_task(register()))
            await asyncio.wait(registering, timeout=0.3)
            await forget(session, cipher, user)
            registering.append(asyncio.create_task(register()))
            await asyncio.sleep(0.2)

        monkeypatch.setattr(service, "_forget_history", forget_slowly)
        had_key = await service.delete_user(sf, CIPHER, ME)
        return had_key, await asyncio.gather(*registering)

    had_key, registered = bot(user_db, go)
    assert had_key is False and [result.ok for result in registered] == [True, True]
    assert fetch(user_db, "SELECT count(*) FROM user_profile") == [(1,)]


def test_deleting_the_key_leaves_no_trace_in_any_table(user_db):
    """DB 의 모든 표를 훑는다. 유저나 캐릭터가 든 표를 새로 만들고 지우지 않으면 여기서 드러난다."""
    user, friend = 900000000000000101, 900000000000000102
    for someone in (user, friend):
        seed_everything(user_db, someone)
    pair = {"guild_id": GUILD, "realm": "본서버", "leader": f"a{user}"}
    insert(
        user_db,
        "news_pair_state",
        [{**pair, "ocid_a": f"a{user}", "ocid_b": f"a{friend}"}],
    )
    race = Feat(Realm.MAIN, f"a{friend}", "overtake", others=(f"a{user}", f"b{user}"))
    bot(user_db, lambda sf: news.add_overflow(sf, GUILD, [race], T0))
    marks = [{"category": f"{key}{user}"} for key in (ALERTED_KEY, APART_KEY)]
    insert(user_db, "notice_state", marks)
    error = {"error_type": "internal", "discord_user_id": user, "guild_id": GUILD}
    insert(user_db, "error_log", [{**error, "target_ocid": f"a{user}"}])
    add_links(user_db, (GUILD, friend, [user]))  # 친구의 링크에 내가 보인다
    accounts = [CIPHER.account_key(f"{kind}-{user}") for kind in ("key", "old")]

    def traces() -> set[str]:
        """유저 ID, 캐릭터 식별자(`a<유저 ID>`), 이력 캐시의 이름표가 어느 열에든 남은 표."""
        return {
            table
            for (table,) in fetch(
                user_db,
                "SELECT table_name FROM information_schema.tables"
                " WHERE table_schema = 'public'",
            )
            for (row,) in fetch(user_db, f'SELECT t::text FROM "{table}" t')
            if any(name in row for name in (str(user), *accounts))
        }

    personal = fetch(
        user_db,
        "SELECT DISTINCT table_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND (column_name LIKE '%ocid%'"
        " OR column_name IN ('discord_user_id', 'creator_id', 'account_key'))",
    )
    # 빠짐없이 채웠다. notice_state 는 이름에 ID 가 든다
    assert traces() == {"notice_state", *(table for (table,) in personal)}
    bot(user_db, lambda sf: service.delete_user(sf, CIPHER, user))
    assert traces() == {"error_log"}  # 90일 뒤 지운다
    # 링크는 저장소의 파일을 지울 때까지 코드와 시각만 남는다. 내가 나오지 않은 친구의 것은 그대로다
    links = "SELECT discord_user_id, count(*) FROM share_link GROUP BY 1 ORDER BY 1"
    assert fetch(user_db, links) == [(friend, 2), (None, 3)]


def test_history_of_a_key_a_friend_also_uses_is_kept(user_db):
    for user in (ME, FRIEND):
        register_key(user_db, user, "same")
    add_history(user_db, "same")
    bot(user_db, lambda sf: service.delete_user(sf, CIPHER, ME))
    assert cached(user_db, "same") == {"same"}
    bot(user_db, lambda sf: service.delete_user(sf, CIPHER, FRIEND))
    assert cached(user_db, "same") == set()


def test_a_key_that_cannot_be_read_can_still_be_deleted(user_db):
    broken = KeyCipher(Fernet.generate_key()).encrypt("x")
    insert(
        user_db,
        "user_profile",
        [{"discord_user_id": ME, "api_key_encrypted": broken}],
    )
    assert bot(user_db, lambda sf: service.delete_user(sf, CIPHER, ME)) is True
    assert owners(user_db, "user_profile") == set()


# ── 비교 대상: 참여했고, 키가 있고, 무효가 아닌 사람 ────────────────────────

JOINED, NO_KEY, INVALID, NOT_JOINED, ELSEWHERE, NO_CHARACTER = range(201, 207)


@pytest.fixture
def guild_db(user_db):
    for user in (JOINED, NOT_JOINED, ELSEWHERE, NO_CHARACTER):
        add_profile(user_db, user)
    add_profile(user_db, NO_KEY, None)
    add_profile(user_db, INVALID, key_invalid_at=T0)
    for user in (JOINED, NO_KEY, INVALID, NOT_JOINED, ELSEWHERE):
        add_characters(user_db, user, f"main{user}")
    add_characters(user_db, JOINED, "removed", excluded=True)
    join(
        user_db,
        (GUILD, NO_CHARACTER),
        (GUILD, NO_KEY),
        (GUILD, INVALID),
        (GUILD, JOINED),
        (OTHER_GUILD, ELSEWHERE),
    )
    return user_db


EVERYONE = [JOINED, NO_KEY, INVALID, NOT_JOINED, ELSEWHERE, NO_CHARACTER]


def test_people_outside_the_comparison_are_told_why(guild_db):
    """무효인 키는 없는 키와 다르고, 참여하지 않은 사람도 자기 캐릭터는 본다(#119)."""

    async def work(sf):
        invalid = {u for u in EVERYONE if await key_state(sf, u) is KeyState.INVALID}
        return invalid, {u: await people.my_character(sf, u) for u in EVERYONE}

    invalid, mine = bot(guild_db, work)
    assert invalid == {INVALID}
    world, target = mine[NOT_JOINED]
    assert (world, target.ocid) == (Realm.MAIN, f"main{NOT_JOINED}")
    assert mine[NO_CHARACTER] is None


def test_only_participants_with_a_working_key_are_compared(guild_db):
    async def work(sf):
        return {
            "participant_ids": await participant_ids(sf, GUILD),
            "get_targets": await service.get_targets(sf, GUILD),
            "지정": await service.get_targets(sf, GUILD, EVERYONE),
            "이력": await get_history_targets(sf, GUILD, EVERYONE),
        }

    found = bot(guild_db, work)
    # 참여를 누른 순서. 캐릭터가 없어도 참여자다
    assert found.pop("participant_ids") == [NO_CHARACTER, JOINED]
    for name, targets in found.items():
        assert [t.discord_user_id for t in targets] == [JOINED], name
        assert [t.ocid for t in targets] == [f"main{JOINED}"], name
        assert {t.guild_id for t in targets} == {GUILD}, name


def test_my_own_data_does_not_depend_on_joining(guild_db):
    async def work(sf):
        return [
            (
                await service.get_my_target(sf, user),
                await service.get_my_character_targets(sf, user),
                await get_my_history_target(sf, user),
                await service.get_characters(sf, user),
            )
            for user in (NOT_JOINED, NO_KEY)
        ]

    for user, (target, targets, history, characters) in zip(
        (NOT_JOINED, NO_KEY), bot(guild_db, work), strict=True
    ):
        assert [t.ocid for t in (target, *targets, history, *characters)] == [
            f"main{user}"
        ] * 4
        assert (history.api_key_encrypted is None) == (user == NO_KEY)
    assert bot(guild_db, lambda sf: service.get_my_target(sf, NO_CHARACTER)) is None


def test_targets_follow_the_given_order_and_the_chosen_representative(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user, representative_ocid=f"low{user}")
        add_characters(user_db, user, f"low{user}", f"high{user}")
    join(user_db, (GUILD, ME), (GUILD, FRIEND))
    targets = bot(user_db, lambda sf: service.get_targets(sf, GUILD, [FRIEND, ME]))
    assert [t.ocid for t in targets] == [f"low{FRIEND}", f"low{ME}"]


# ── 캐릭터 ──────────────────────────────────────────────────────────────────


def shown(url: str) -> list[tuple[str, bool]]:
    characters = bot(url, lambda sf: service.get_characters(sf, ME))
    return [(c.ocid, c.is_representative) for c in characters]


def test_removed_characters_come_back_only_when_added_again(user_db):
    add_profile(user_db, ME, representative_ocid="a")
    add_characters(user_db, ME, "a", "b", "c", pinned=True)
    bot(user_db, lambda sf: scheduler.set_subscription(sf, discord_user_id=ME, hour=8))

    removed = bot(user_db, lambda sf: service.exclude_characters(sf, ME, ["a", "x"]))
    assert removed == (["닉a"], False)
    assert shown(user_db) == [("c", True), ("b", False)]  # 대표는 자동으로 돌아간다
    assert bot(user_db, lambda sf: service.set_representative(sf, ME, "a")) is None

    removed = bot(user_db, lambda sf: service.exclude_characters(sf, ME, ["b", "c"]))
    assert removed == (["닉b", "닉c"], True) or removed == (["닉c", "닉b"], True)
    alert = bot(user_db, lambda sf: scheduler.get_subscription(sf, ME))
    assert (alert.enabled, alert.hour) == (False, 8)

    async def show(sf):  # 내 설정의 `보여 줄 캐릭터`
        return await service.show_characters(sf, ME, ["a", "b", "c"], ["a", "b"])

    assert bot(user_db, show)
    assert fetch(
        user_db,
        "SELECT ocid, pinned, excluded FROM user_character ORDER BY 1",
    ) == [
        ("a", True, False),
        ("b", True, False),
        ("c", True, True),
    ]


class Mine(Nexon):
    """이름 → 지금 그 이름을 쓰는 캐릭터. mine 이면 내 계정의 목록에도 있다."""

    def __init__(self, name: str, ocid: str, *, mine: bool = True, **basic) -> None:
        super().__init__(**{name: ocid})
        self.basic = {"world_name": "스카니아", "character_level": 280} | basic
        self.listed = [{"ocid": ocid, "character_name": name}] if mine else []
        self.before_answer = None

    async def character_list(self, key):
        if self.before_answer:
            await self.before_answer()
        return self.listed

    async def character_basic(self, ocid, date_iso=None):
        return self.basic


def _look_again(url: str, nexon: Nexon) -> str | None:
    target = Target(guild_id=None, discord_user_id=ME, nickname="닉old", ocid="old")
    return bot(url, lambda sf: service.refresh_ocid(sf, nexon, CIPHER, target))


def _mine_is_untouched(url: str) -> bool:
    rows = fetch(url, "SELECT ocid FROM user_character")
    return rows == [("old",)] and fetch(
        url, "SELECT representative_ocid FROM user_profile"
    ) == [("old",)]


def test_someone_else_with_the_same_name_does_not_become_mine(user_db):
    """키가 있으면 본인 계정의 목록에서만 찾는다."""
    add_profile(user_db, ME, representative_ocid="old")
    add_characters(user_db, ME, "old", world="스카니아")
    assert _look_again(user_db, Mine("닉old", "theirs", mine=False)) is None
    assert _mine_is_untouched(user_db)


@pytest.mark.parametrize(
    ("saved", "basic", "same"),
    [
        ({"world": "스카니아"}, {}, True),
        ({"world": "루나"}, {}, False),
        ({"world": None}, {}, False),
        ({"world": "스카니아"}, {"character_level": 30}, False),
        ({"world": "스카니아"}, {"character_level": None}, False),
    ],
)
def test_without_a_key_only_the_same_looking_character_is_taken(
    user_db, saved, basic, same
):
    add_profile(user_db, ME, key=None, representative_ocid="old")
    add_characters(user_db, ME, "old", pinned=True, **saved)
    found = _look_again(user_db, Mine("닉old", "new", **basic))
    assert found == ("new" if same else None)
    assert _mine_is_untouched(user_db) is not same


def test_a_key_replaced_meanwhile_does_not_move_the_character(user_db):
    add_profile(user_db, ME, representative_ocid="old")
    add_characters(user_db, ME, "old")
    nexon = Mine("닉old", "new")

    async def go(sf):
        async def replace_key():
            async with sf() as session:
                changed = sa.text("UPDATE user_profile SET api_key_encrypted = :key")
                await session.execute(changed, {"key": CIPHER.encrypt("다른 키")})
                await session.commit()

        nexon.before_answer = replace_key
        target = Target(guild_id=None, discord_user_id=ME, nickname="-", ocid="old")
        return await service.refresh_ocid(sf, nexon, CIPHER, target)

    assert bot(user_db, go) is None
    assert _mine_is_untouched(user_db)


@pytest.mark.parametrize("both", [True, False], ids=["두 행", "한 행"])
def test_a_changed_ocid_moves_the_character(user_db, both):
    """서버마다 옛 ocid 와 새 ocid 로 등록했으면 이관 뒤 두 행이다. 하나로 합친다."""
    add_profile(user_db, ME, representative_ocid="old")
    add_characters(user_db, ME, "old", pinned=True)
    if both:
        add_characters(user_db, ME, "new")
    assert _look_again(user_db, Mine("닉old", "new")) == "new"
    assert fetch(user_db, "SELECT ocid, pinned FROM user_character") == [("new", True)]
    assert shown(user_db) == [("new", True)]
    assert fetch(user_db, "SELECT representative_ocid FROM user_profile") == [("new",)]


def test_season_end_refresh_moves_the_exp_history_too(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "old", world="챌린저스5")
    insert(
        user_db,
        "user_exp_snapshot",
        [
            {
                "discord_user_id": ME,
                "ocid": ocid,
                "snapshot_date": date(2026, 12, day),
                "realm": "본서버",
                "character_level": level,
            }
            for ocid, day, level in [("old", 1, 1), ("old", 2, 2), ("new", 2, 3)]
        ],
    )

    async def work(sf):
        row = SimpleNamespace(discord_user_id=ME, ocid="old")
        async with sf() as session:
            await _apply(session, row, Refreshed("new", "스카니아", 281))
            await session.commit()

    bot(user_db, work)
    assert fetch(user_db, "SELECT ocid, world, level FROM user_character") == [
        ("new", "스카니아", 281)
    ]
    assert fetch(
        user_db, "SELECT ocid, character_level FROM user_exp_snapshot ORDER BY 2"
    ) == [("new", 1), ("new", 3)]


# ── 알림, 경험치, 참여 ──────────────────────────────────────────────────────


def test_dm_alerts_are_one_per_user(user_db):
    async def work(sf):
        for user in (ME, ME, FRIEND):
            await notification.subscribe_dm(sf, user, "notice")
        everyone = await notification.dm_subscriber_users(sf, "notice")
        off = [await notification.unsubscribe_dm(sf, ME, "notice") for _ in range(2)]
        return (
            sorted(everyone),
            off,
            await notification.dm_subscriber_users(sf, "notice"),
        )

    assert bot(user_db, work) == ([ME, FRIEND], [True, False], [FRIEND])


def test_turning_the_scheduler_alert_off_keeps_its_settings(user_db):
    add_profile(user_db, ME)

    async def work(sf):
        await scheduler.set_subscription(
            sf, discord_user_id=ME, hour=8, excluded=frozenset({"보스"})
        )
        on = await scheduler.subscriptions_at_hour(sf, 8)
        off = [
            await scheduler.clear_subscription(sf, discord_user_id=ME) for _ in range(2)
        ]
        due = await scheduler.subscriptions_at_hour(sf, 8)
        saved = await scheduler.get_subscription(sf, ME)
        await scheduler.set_subscription(sf, discord_user_id=ME, hour=8)
        return on, off, due, saved, await scheduler.subscriptions_at_hour(sf, 8)

    on, off, due, saved, again = bot(user_db, work)
    assert [s.discord_user_id for s in on] == [ME]
    assert off == [True, False] and due == []
    assert (saved.hour, saved.excluded, saved.enabled) == (8, {"보스"}, False)
    assert len(again) == 1 and again[0].enabled


def test_exp_history_is_shared_by_every_guild(user_db):
    day = date(2026, 12, 2)
    targets = [Target(None, ME, "나", "mine"), Target(None, FRIEND, "친구", "theirs")]

    async def work(sf):
        deps = SimpleNamespace(session_factory=sf, nexon=Nexon())
        for _ in range(2):  # 같은 날을 다시 받아도 한 행이다
            assert await exp.fetch_and_store(deps, targets, day.isoformat()) == 0
        return (
            await exp.latest_snapshot_date(sf, ["mine"], day),
            await exp.latest_snapshot_date(sf, ["nobody"], day),
            await exp.snapshots_on(sf, ["mine"], day),
            await exp.history_progress(sf, {"mine": "나"}, [day]),
        )

    latest, nobody, snaps, series = bot(user_db, work)
    assert (latest, nobody) == (day, None)
    assert [s.ocid for s in snaps] == ["mine"]
    assert series == {"나": [(day, 280.125)]}
    assert fetch(user_db, "SELECT count(*) FROM user_exp_snapshot") == [(2,)]


def test_days_led_reads_the_user_history(user_db):
    insert(
        user_db,
        "user_exp_snapshot",
        [
            {
                "discord_user_id": user,
                "ocid": f"o{user}",
                "snapshot_date": date(2026, 12, day),
                "realm": "본서버",
                "character_level": level,
            }
            for user, day, level in [
                (ME, 1, 281),
                (FRIEND, 1, 280),
                (ME, 2, 281),
                (FRIEND, 2, 282),
            ]
        ],
    )
    led = bot(
        user_db,
        lambda sf: news.days_led(sf, f"o{FRIEND}", f"o{ME}", date(2026, 12, 11)),
    )
    assert led == 10


def test_joining_again_turns_the_news_settings_back_on(user_db):
    settings = "SELECT enhance_news, destroy_news FROM news_member"
    insert(user_db, "guild_welcome", [{"guild_id": GUILD, "discord_user_id": ME}])
    bot(user_db, lambda sf: news.join(sf, GUILD, ME, achievements=True))
    assert fetch(user_db, settings) == [(True, True)]
    fetch(user_db, "UPDATE news_member SET enhance_news = false RETURNING 1")
    bot(
        user_db, lambda sf: news.join(sf, GUILD, ME, achievements=True)
    )  # 이미 참여 중이면 그대로
    assert fetch(user_db, settings) == [(False, True)]
    bot(user_db, lambda sf: news.leave(sf, GUILD, ME))
    assert owners(user_db, "guild_welcome") == {ME}  # 다시 환영하지 않는다
    bot(user_db, lambda sf: news.join(sf, GUILD, ME, achievements=True))
    assert fetch(user_db, settings) == [(True, True)]


# ── 이관 → 봇 사용 → 되돌리기 → 다시 이관 ───────────────────────────────────


def migrate(url: str, *args: str) -> None:
    run = alembic(url, *args, FERNET_MASTER_KEY=MASTER)
    assert run.returncode == 0, run.stderr


REPLACED, DELETED, UNTOUCHED, NEWCOMER, DM_ONLY = range(301, 306)


def test_changes_made_after_the_switch_survive_a_rollback(legacy_db):
    add_legacy_keys(
        legacy_db,
        (1, REPLACED, "r-one"),
        (2, REPLACED, "r-two"),
        (1, DELETED, "d-one"),
        (1, UNTOUCHED, "u-one"),
        (2, UNTOUCHED, "u-two"),
    )
    insert(
        legacy_db,
        "character",
        [
            {
                "guild_id": guild,
                "discord_user_id": user,
                "ocid": f"main{user}",
                "maple_nickname": "닉",
            }
            for guild, user in [(1, REPLACED), (1, DELETED), (1, UNTOUCHED)]
        ],
    )
    join(legacy_db, (1, REPLACED), (1, DELETED), (1, UNTOUCHED))
    migrate(legacy_db, "upgrade", "head")

    register_key(legacy_db, REPLACED, "r-new")
    bot(legacy_db, lambda sf: service.delete_user(sf, CIPHER, DELETED))
    for user in (NEWCOMER, DM_ONLY):
        register_key(legacy_db, user, f"key-{user}")
        add_characters(legacy_db, user, f"main{user}")
    bot(legacy_db, lambda sf: news.join(sf, 2, NEWCOMER, achievements=True))
    bot(legacy_db, lambda sf: news.join(sf, 5, UNTOUCHED, achievements=True))
    bot(legacy_db, lambda sf: news.leave(sf, 1, REPLACED))
    migrate(legacy_db, "downgrade", LEGACY_REVISION)

    registered = {
        (guild, user): CIPHER.decrypt(key)
        for guild, user, key in fetch(
            legacy_db,
            "SELECT guild_id, discord_user_id, api_key_encrypted FROM registration",
        )
    }
    assert registered == {
        (1, REPLACED): "r-new",
        (2, REPLACED): "r-new",
        (1, UNTOUCHED): "u-one",  # 바꾸지 않은 유저는 서버별 키가 그대로
        (2, UNTOUCHED): "u-two",
        (5, UNTOUCHED): "u-two",  # 새로 참여한 서버
        (2, NEWCOMER): f"key-{NEWCOMER}",
        (0, DM_ONLY): f"key-{DM_ONLY}",  # 참여한 서버가 없으면 DM 등록
    }
    characters = 'SELECT guild_id, discord_user_id FROM "character" ORDER BY 2, 1'
    assert fetch(legacy_db, characters) == [
        (1, REPLACED),
        (1, UNTOUCHED),
        (5, UNTOUCHED),
        (2, NEWCOMER),
        (0, DM_ONLY),
    ]
    members = "SELECT guild_id, discord_user_id FROM news_member ORDER BY 1"
    assert fetch(legacy_db, members) == [(1, UNTOUCHED), (2, NEWCOMER), (5, UNTOUCHED)]

    migrate(legacy_db, "upgrade", "head")
    keys = {
        user: CIPHER.decrypt(key)
        for user, key in fetch(
            legacy_db, "SELECT discord_user_id, api_key_encrypted FROM user_profile"
        )
    }
    assert keys[REPLACED] == "r-new" and DELETED not in keys
    assert keys.keys() == {REPLACED, UNTOUCHED, NEWCOMER, DM_ONLY}


def test_the_bot_works_without_the_old_tables(user_db):
    """읽는 곳이 옛 테이블에 남아 있으면 여기서 드러난다. 키를 바꾸고 지울 때만 옛 테이블을 쓴다."""
    seed_everything(user_db, ME)

    def drop(conn):
        for table in LEGACY:
            conn.exec_driver_sql(f"DROP TABLE {table}")

    on_db(user_db, drop)
    today = datetime(2027, 6, 1, tzinfo=UTC)

    async def work(sf):
        deps = SimpleNamespace(session_factory=sf, nexon=Nexon())
        assert await service.get_targets(sf, GUILD)
        assert await service.get_all_character_targets(sf)
        assert await service.get_characters(sf, ME)
        assert await get_history_targets(sf, GUILD)
        assert await participant_ids(sf, GUILD) == [ME]
        assert (await scheduler.resolve_self_characters(sf, ME))[2] is None
        assert await notification.dm_stopped(sf, ME)
        await notification.unblock_dm(sf, ME)
        assert await scheduler.subscriptions_at_hour(sf, 21)
        assert await notification.dm_subscriber_users(sf, "notice") == [ME]
        targets = await service.get_my_character_targets(sf, ME)
        await exp.backfill(deps, targets)
        assert await exp.prune_old_snapshots(sf, today)
        assert await service.has_personal_key(sf, ME)

    bot(user_db, work)
