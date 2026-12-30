"""이관 도구를 실제 Postgres에서 — 읽기, 건수, dry-run (#105)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from maple_mate.registration.account_merge import (
    expected_counts,
    merge_accounts,
    read_legacy,
)
from maple_mate.security.crypto import KeyCipher

from .helpers import alembic, fetch, insert, on_db, run_module

pytestmark = pytest.mark.db

MASTER = Fernet.generate_key().decode()
T0 = datetime(2026, 12, 1, tzinfo=UTC)
NICKNAME = "비밀닉"

# 유저마다 겪는 상황이 다르다
TWO_KEYS, ONE_KEY, NO_KEY, BROKEN, ONLY_ALERTS, NOT_REGISTERED = range(101, 107)


def seed(url: str) -> list[str]:
    """기존 테이블을 채우고, 출력에 나오면 안 되는 문자열을 돌려준다."""
    cipher, other = KeyCipher(MASTER), KeyCipher(Fernet.generate_key())
    keys = {
        (1, TWO_KEYS): cipher.encrypt("plain-key-one"),
        (2, TWO_KEYS): cipher.encrypt("plain-key-two"),
        (1, ONE_KEY): cipher.encrypt("plain-key-three"),
        (0, ONE_KEY): cipher.encrypt("plain-key-three"),
        (2, ONE_KEY): None,  # 이 서버에서는 키를 지웠거나 넣지 않았다
        (1, NO_KEY): None,
        (2, BROKEN): other.encrypt("plain-key-four"),
    }
    insert(
        url,
        "registration",
        [
            {
                "guild_id": guild,
                "discord_user_id": user,
                "api_key_encrypted": encrypted,
                "updated_at": T0 + timedelta(days=guild),
            }
            for (guild, user), encrypted in keys.items()
        ],
    )
    insert(
        url,
        "character",
        [
            {
                "guild_id": guild,
                "discord_user_id": user,
                "ocid": ocid,
                "maple_nickname": NICKNAME,
            }
            for guild, user, ocid in [
                (1, TWO_KEYS, "o1"),
                (2, TWO_KEYS, "o1"),
                (2, TWO_KEYS, "o2"),
                (1, NO_KEY, "o3"),
            ]
        ],
    )
    insert(
        url,
        "notification_subscription",
        [
            {"guild_id": guild, "discord_user_id": user, "kind": kind}
            for guild, user, kind in [
                (1, ONLY_ALERTS, "notice"),
                (2, ONLY_ALERTS, "notice"),
                (2, ONLY_ALERTS, "sunday"),
                (2, ONLY_ALERTS, "exp"),
            ]
        ],
    )
    insert(
        url,
        "scheduler_subscription",
        [
            {"guild_id": guild, "discord_user_id": TWO_KEYS, "hour": 21}
            for guild in (1, 2)
        ],
    )
    insert(
        url,
        "exp_snapshot",
        [
            {
                "guild_id": guild,
                "discord_user_id": TWO_KEYS,
                "ocid": "o1",
                "snapshot_date": date(2026, 12, day),
                "realm": "본서버",
                "character_level": 280,
            }
            for guild, day in [(1, 1), (2, 1), (2, 2)]
        ],
    )
    insert(
        url,
        "news_member",
        [
            {"guild_id": guild, "discord_user_id": user}
            for guild, user in [
                (1, TWO_KEYS),
                (2, TWO_KEYS),
                (1, NO_KEY),
                (1, NOT_REGISTERED),
            ]
        ],
    )
    return [
        NICKNAME,
        MASTER,
        "plain-key",
        *(encrypted for encrypted in keys.values() if encrypted),
    ]


EXPECTED = {
    "user_profile": 4,
    "user_character": 3,
    "user_notification": 2,
    "user_scheduler_subscription": 1,
    "user_exp_snapshot": 2,
    "guild_welcome": 4,
}


def test_merged_rows_match_the_counts_from_the_old_tables(legacy_db):
    seed(legacy_db)

    legacy, counts = on_db(
        legacy_db, lambda conn: (read_legacy(conn), expected_counts(conn))
    )
    merged = merge_accounts(legacy, MASTER)

    assert counts == EXPECTED
    for table, count in counts.items():
        if table != "user_exp_snapshot":
            assert len(getattr(merged, table)) == count, table
    assert merged.users_with_key == {TWO_KEYS, ONE_KEY}
    assert merged.failures == [(2, BROKEN)]
    assert merged.members_without_key == {NO_KEY, NOT_REGISTERED}


def test_empty_database_needs_no_master_key(legacy_db):
    legacy, counts = on_db(
        legacy_db, lambda conn: (read_legacy(conn), expected_counts(conn))
    )
    assert merge_accounts(legacy, None).user_profile == []
    assert set(counts.values()) == {0}


# ── dry-run ─────────────────────────────────────────────────────────────────


def dry_run(url: str, **env: str):
    return run_module("scripts.account_merge_dry_run", DATABASE_URL=url, **env)


def test_dry_run_reports_counts_without_keys_or_nicknames(legacy_db):
    hidden = seed(legacy_db)
    run = dry_run(legacy_db, FERNET_MASTER_KEY=MASTER)

    lines = run.stdout.splitlines()
    for table, count in EXPECTED.items():
        assert f"{table}: {count}" in lines
    assert "user_profile 중 키 있음: 2" in lines
    assert "서버마다 키가 다른 유저: 1" in lines
    assert "참여 중이지만 키가 없는 유저: 2" in lines
    # 두 서버에 키가 있는 유저와 키가 아예 없는 유저는 세지 않는다
    assert "키가 없던 서버에 다른 서버의 키가 쓰이는 유저: 1" in lines
    assert "그중 그 서버에 참여 중이라 강화 운도 비교에 나오는 유저: 0" in lines
    assert "같은 키를 등록한 유저: 0" in lines
    assert "복호화 실패: 1" in lines
    assert f"- 서버 2, 유저 {BROKEN}" in lines
    for secret in hidden:
        assert secret not in run.stdout + run.stderr


def test_dry_run_counts_members_who_get_the_key_of_another_server(legacy_db):
    """키를 지워도 그 서버의 참여는 남는다. 유저의 키가 하나가 되면 그 서버에서도 키를 쓴다."""
    seed(legacy_db)
    insert(legacy_db, "news_member", [{"guild_id": 2, "discord_user_id": ONE_KEY}])
    lines = dry_run(legacy_db, FERNET_MASTER_KEY=MASTER).stdout.splitlines()
    assert "그중 그 서버에 참여 중이라 강화 운도 비교에 나오는 유저: 1" in lines


def test_dry_run_counts_users_who_share_a_key(legacy_db):
    """옮긴 뒤에 남는 키로 센다. 한 사람이 여러 서버에 넣은 같은 키와, 밀려난 옛 키는 세지 않는다 (#355)."""
    seed(legacy_db)

    def register(guild, user, key, day):
        return {
            "guild_id": guild,
            "discord_user_id": user,
            "api_key_encrypted": KeyCipher(MASTER).encrypt(key),
            "updated_at": datetime(2026, 12, day, tzinfo=UTC),
        }

    insert(
        legacy_db,
        "registration",
        [
            register(1, 901, "plain-key-shared", 1),
            register(2, 901, "plain-key-shared", 2),
            register(1, 902, "plain-key-shared", 1),
            register(1, 903, "plain-key-shared", 1),
            register(1, 904, "plain-key-shared", 1),
            register(2, 904, "plain-key-other", 2),  # 이 키가 남는다
        ],
    )
    run = dry_run(legacy_db, FERNET_MASTER_KEY=MASTER)
    assert "같은 키를 등록한 유저: 3" in run.stdout.splitlines()
    assert "plain-key" not in run.stdout + run.stderr


def test_dry_run_fails_while_the_migration_would_stop(legacy_db):
    seed(legacy_db)
    assert dry_run(legacy_db, FERNET_MASTER_KEY=MASTER).returncode == 1
    fetch(
        legacy_db,
        f"DELETE FROM registration WHERE discord_user_id = {BROKEN} RETURNING 1",
    )
    assert dry_run(legacy_db, FERNET_MASTER_KEY=MASTER).returncode == 0


def test_dry_run_changes_nothing(legacy_db):
    seed(legacy_db)
    everything = "SELECT xmin::text, r::text FROM registration r ORDER BY 2"
    tables = "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
    before = fetch(legacy_db, everything), fetch(legacy_db, tables)
    dry_run(legacy_db, FERNET_MASTER_KEY=MASTER)
    assert (fetch(legacy_db, everything), fetch(legacy_db, tables)) == before


def test_dry_run_stops_without_the_master_key(legacy_db):
    hidden = seed(legacy_db)
    run = dry_run(legacy_db)
    assert run.returncode == 1
    assert "FERNET_MASTER_KEY" in run.stderr
    assert not any(secret in run.stdout + run.stderr for secret in hidden)


def test_dry_run_stops_on_another_revision(legacy_db):
    assert alembic(legacy_db, "downgrade", "-1").returncode == 0
    run = dry_run(legacy_db)
    assert run.returncode == 1
    assert "d4a7c1e9f320" in run.stderr
    assert "user_profile" not in run.stdout
