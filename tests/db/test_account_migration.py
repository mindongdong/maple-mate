"""이관 리비전을 실제 Postgres에서 — 올리기, 멈추기, 내리기 (#105)."""

from __future__ import annotations

import asyncio
import shutil
from datetime import UTC, date, datetime, timedelta

import asyncpg
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory

from maple_mate.security.crypto import KeyCipher
from scripts.account_merge_dry_run import LEGACY_REVISION

from .helpers import ROOT, alembic, fetch, insert, on_db
from .test_account_merge import (
    BROKEN,
    EXPECTED,
    MASTER,
    NICKNAME,
    NO_KEY,
    NOT_REGISTERED,
    ONE_KEY,
    T0,
    TWO_KEYS,
    seed,
)

pytestmark = pytest.mark.db

USER_MODEL = "b4d9e2c7a615"
LEGACY_TABLES = (
    "registration",
    '"character"',
    "scheduler_subscription",
    "notification_subscription",
    "exp_snapshot",
)
CIPHER = KeyCipher(MASTER)


def upgrade(url: str, *, allowed: int = 1, **env: str):
    """`seed`에는 복호화하지 못하는 키가 하나 있다."""
    return alembic(
        url,
        "upgrade",
        "head",
        **{
            "FERNET_MASTER_KEY": MASTER,
            "ACCOUNT_MERGE_ALLOWED_FAILURES": str(allowed),
        }
        | env,
    )


def downgrade(url: str):
    return alembic(url, "downgrade", LEGACY_REVISION)


def ok(run) -> None:
    assert run.returncode == 0, run.stderr


def dump(url: str, *tables: str) -> dict[str, list[tuple]]:
    return {t: fetch(url, f"SELECT t::text FROM {t} t ORDER BY 1") for t in tables}


def counts(url: str) -> dict[str, int]:
    return {t: fetch(url, f"SELECT count(*) FROM {t}")[0][0] for t in EXPECTED}


def assert_untouched(url: str) -> None:
    """리비전도 테이블도 그대로다."""
    assert fetch(url, "SELECT version_num FROM alembic_version") == [(LEGACY_REVISION,)]
    assert fetch(url, "SELECT to_regclass('user_profile')::text") == [(None,)]
    columns = fetch(
        url,
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_name = 'news_member' AND column_name LIKE '%_news'",
    )
    assert columns == []


def structure(url: str) -> list[tuple]:
    """테이블의 열과 인덱스, 트리거, 함수."""
    return fetch(
        url,
        "SELECT concat_ws(' ', table_name, column_name, data_type, is_nullable,"
        " column_default) FROM information_schema.columns WHERE table_schema = 'public'"
        " UNION ALL SELECT indexdef FROM pg_indexes WHERE schemaname = 'public'"
        " UNION ALL SELECT tgname FROM pg_trigger"
        " UNION ALL SELECT proname FROM pg_proc"
        " WHERE pronamespace = 'public'::regnamespace ORDER BY 1",
    )


def test_dry_run_checks_the_revision_right_before_this_one():
    scripts = ScriptDirectory.from_config(Config(ROOT / "alembic.ini"))
    assert scripts.get_revision(USER_MODEL).down_revision == LEGACY_REVISION


# ── 올리기 ──────────────────────────────────────────────────────────────────


def test_upgrade_moves_every_row_and_keeps_the_old_tables(legacy_db):
    seed(legacy_db)
    before = dump(legacy_db, *LEGACY_TABLES)
    ok(upgrade(legacy_db))

    assert counts(legacy_db) == EXPECTED
    assert dump(legacy_db, *LEGACY_TABLES) == before
    profiles = {
        user: (key and CIPHER.decrypt(key), notice, registered)
        for user, key, notice, registered in fetch(
            legacy_db,
            "SELECT discord_user_id, api_key_encrypted, key_merge_notice,"
            " key_registered_at FROM user_profile",
        )
    }
    assert profiles == {
        TWO_KEYS: ("plain-key-two", True, None),
        ONE_KEY: ("plain-key-three", False, None),
        NO_KEY: (None, False, None),
        BROKEN: (None, False, None),
    }
    # 참여자는 환영한 것으로 옮긴다
    joined = "SELECT guild_id, discord_user_id FROM {} ORDER BY 1, 2"
    assert fetch(legacy_db, joined.format("guild_welcome")) == fetch(
        legacy_db, joined.format("news_member")
    )


def test_existing_members_start_with_enhance_news_off_and_new_ones_on(legacy_db):
    seed(legacy_db)
    ok(upgrade(legacy_db))
    settings = "SELECT DISTINCT enhance_news, destroy_news FROM news_member"
    assert fetch(legacy_db, settings) == [(False, False)]
    insert(legacy_db, "news_member", [{"guild_id": 9, "discord_user_id": 9}])
    assert fetch(legacy_db, f"{settings} WHERE guild_id = 9") == [(True, True)]


def test_exp_history_keeps_the_row_received_last(legacy_db):
    rows = [(1, 280, 3), (2, 281, 1), (3, 282, 3), (4, 283, 2)]
    insert(
        legacy_db,
        "exp_snapshot",
        [
            {
                "guild_id": guild,
                "discord_user_id": 1,
                "ocid": "o1",
                "snapshot_date": date(2026, 12, 1),
                "realm": "본서버",
                "character_level": level,
                "fetched_at": T0 + timedelta(hours=hour),
            }
            for guild, level, hour in rows
        ],
    )
    ok(upgrade(legacy_db))
    # 같은 시각이면 서버 id 가 큰 쪽
    assert fetch(
        legacy_db, "SELECT character_level, fetched_at FROM user_exp_snapshot"
    ) == [(282, T0 + timedelta(hours=3))]


def test_empty_database_upgrades_without_a_master_key(legacy_db):
    ok(alembic(legacy_db, "upgrade", "head"))
    assert set(counts(legacy_db).values()) == {0}


# ── 멈추기: 전부 취소되고, 출력에 키와 닉네임이 없다 ────────────────────────


def assert_stopped(url: str, run, hidden: list[str], reason: str) -> None:
    assert run.returncode != 0
    assert reason in run.stderr
    for secret in hidden:  # Postgres는 DETAIL의 긴 값을 64자에서 자른다
        assert secret[:40] not in run.stdout + run.stderr
    assert_untouched(url)


def test_unreadable_keys_stop_the_upgrade(legacy_db):
    hidden = seed(legacy_db)
    run = upgrade(legacy_db, allowed=0)
    assert_stopped(legacy_db, run, hidden, "복호화하지 못한 키가 1개다")


def test_wrong_master_key_stops_the_upgrade(legacy_db):
    hidden = seed(legacy_db)
    run = upgrade(legacy_db, FERNET_MASTER_KEY=KeyCipher.__name__.ljust(43, "A") + "=")
    assert_stopped(legacy_db, run, hidden, "복호화하지 못한 키가")


def test_missing_master_key_stops_the_upgrade(legacy_db):
    hidden = seed(legacy_db)
    run = alembic(legacy_db, "upgrade", "head")
    assert_stopped(legacy_db, run, hidden, "FERNET_MASTER_KEY")


def on_create_table(url: str, table: str, ddl: str) -> None:
    """리비전이 `table`을 만드는 순간 `ddl`도 실행되게 한다. 이관 도중의 사고를 만든다."""

    def work(conn):
        conn.exec_driver_sql(
            "CREATE FUNCTION skip_row() RETURNS trigger LANGUAGE plpgsql"
            " AS $$ BEGIN RETURN NULL; END $$"
        )
        conn.exec_driver_sql(
            f"""
            CREATE FUNCTION sabotage() RETURNS event_trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF EXISTS (
                    SELECT FROM pg_event_trigger_ddl_commands()
                    WHERE command_tag = 'CREATE TABLE'
                      AND object_identity = 'public.{table}'
                ) THEN
                    {ddl};
                END IF;
            END $$
            """
        )
        conn.exec_driver_sql(
            "CREATE EVENT TRIGGER sabotage ON ddl_command_end"
            " EXECUTE FUNCTION sabotage()"
        )

    on_db(url, work)


def test_a_row_lost_on_the_way_stops_the_upgrade(legacy_db):
    hidden = seed(legacy_db)
    lose_a_row(legacy_db)
    run = upgrade(legacy_db)
    assert_stopped(legacy_db, run, hidden, "user_character: 기대 3, 실제 2")


def lose_a_row(url: str) -> None:
    on_create_table(
        url,
        "user_character",
        "CREATE TRIGGER lose BEFORE INSERT ON user_character"
        " FOR EACH ROW WHEN (NEW.ocid = 'o2') EXECUTE FUNCTION skip_row()",
    )


def break_the_last_revision(url: str) -> None:
    sql = "ALTER TABLE news_member ADD COLUMN luck_shown boolean"
    on_db(url, lambda conn: conn.exec_driver_sql(sql))


@pytest.mark.parametrize(
    ("prepare", "allowed", "reason"),
    [
        (None, 0, "복호화하지 못한 키가 1개다"),
        (lose_a_row, 1, "user_character: 기대 3, 실제 2"),
        (break_the_last_revision, 1, "DuplicateColumnError"),
    ],
    ids=["unreadable-key", "wrong-count", "last-revision"],
)
def test_a_failure_anywhere_undoes_every_revision(legacy_db, prepare, allowed, reason):
    hidden = seed(legacy_db)
    if prepare:
        prepare(legacy_db)
    everything = (*LEGACY_TABLES, "news_member")
    before = structure(legacy_db), dump(legacy_db, *everything)
    run = upgrade(legacy_db, allowed=allowed)
    assert run.returncode != 0 and reason in run.stderr
    assert not [secret for secret in hidden if secret[:40] in run.stdout + run.stderr]
    assert fetch(legacy_db, "SELECT version_num FROM alembic_version") == [
        (LEGACY_REVISION,)
    ]
    assert (structure(legacy_db), dump(legacy_db, *everything)) == before


@pytest.mark.parametrize(
    ("table", "check"),
    [
        ("user_profile", "api_key_encrypted IS NULL"),
        ("user_character", f"maple_nickname <> '{NICKNAME}'"),
    ],
)
def test_a_failed_insert_does_not_print_the_row(legacy_db, table, check):
    """Postgres는 실패한 행을 통째로 DETAIL에 적는다."""
    hidden = seed(legacy_db)
    on_create_table(
        legacy_db, table, f"ALTER TABLE {table} ADD CONSTRAINT no CHECK ({check})"
    )
    run = upgrade(legacy_db)
    assert_stopped(legacy_db, run, hidden, f"{table} 옮기기 실패 (SQLSTATE 23514)")


def test_alembic_hides_statement_values(legacy_db, tmp_path):
    """앞으로의 리비전이 값을 넣다 실패해도 SQL 오류 문구에 그 값이 없다."""
    (tmp_path / "versions").mkdir()
    shutil.copy(ROOT / "maple_mate/alembic/env.py", tmp_path)
    (tmp_path / "versions/broken.py").write_text(
        "import sqlalchemy as sa\n"
        "from alembic import op\n"
        "revision, down_revision = 'broken', None\n"
        "VALUE = '비밀닉'\n"  # 실패한 줄의 코드는 출력에 나온다
        "def upgrade():\n"
        "    insert = sa.text('INSERT INTO nowhere VALUES (:v)')\n"
        "    op.execute(insert.bindparams(v=VALUE))\n",
        encoding="utf-8",
    )
    ini = tmp_path / "alembic.ini"
    ours = (ROOT / "alembic.ini").read_text(encoding="utf-8")
    ini.write_text(ours.replace("maple_mate/alembic", str(tmp_path)), encoding="utf-8")
    fetch(legacy_db, "DELETE FROM alembic_version RETURNING 1")
    run = alembic(legacy_db, "-c", str(ini), "upgrade", "head")
    assert run.returncode != 0 and "INSERT INTO nowhere" in run.stderr
    assert "비밀닉" not in run.stdout + run.stderr


# ── 이전 봇이 켜진 채로 ─────────────────────────────────────────────────────


def old_bot(url: str, sql: str) -> list[asyncpg.Record]:
    """이전 봇처럼 이름이 없는 연결로."""

    async def go():
        conn = await asyncpg.connect(url)
        try:
            return await conn.fetch(sql)
        finally:
            await conn.close()

    return asyncio.run(go())


REJECTED = asyncpg.ObjectNotInPrerequisiteStateError


def test_the_old_bot_reads_but_does_not_write_until_rolled_back(legacy_db):
    seed(legacy_db)
    before = dump(legacy_db, *LEGACY_TABLES)
    ok(upgrade(legacy_db))
    writes = [
        sql.format(table)
        for table in LEGACY_TABLES
        for sql in (
            "INSERT INTO {0} SELECT * FROM {0} WHERE false",
            "UPDATE {} SET guild_id = guild_id",
            "DELETE FROM {}",
        )
    ]
    for sql in writes:
        with pytest.raises(REJECTED, match="^옮긴 테이블이라 새 봇만 쓸 수 있다$"):
            old_bot(legacy_db, sql)
    for table in LEGACY_TABLES:
        assert len(old_bot(legacy_db, f"SELECT * FROM {table}")) == len(before[table])
    assert dump(legacy_db, *LEGACY_TABLES) == before

    ok(downgrade(legacy_db))
    for sql in writes:
        old_bot(legacy_db, sql)
    assert not any(dump(legacy_db, *LEGACY_TABLES).values())


def test_a_write_during_the_upgrade_waits_and_is_rejected(legacy_db):
    seed(legacy_db)
    before = dump(legacy_db, *LEGACY_TABLES)
    # 복사하기 직전에 멈춘다
    on_create_table(legacy_db, "user_character", "PERFORM pg_advisory_xact_lock(1)")

    async def go():
        gate, writer, reader = [await asyncpg.connect(legacy_db) for _ in range(3)]

        async def until_someone_waits_for(kind: str) -> None:
            async with asyncio.timeout(30):
                while not await reader.fetchval(
                    "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype = $1",
                    kind,
                ):
                    await asyncio.sleep(0.05)

        await gate.execute("SELECT pg_advisory_lock(1)")
        moving = asyncio.create_task(asyncio.to_thread(upgrade, legacy_db))
        await until_someone_waits_for("advisory")
        write = asyncio.create_task(
            writer.execute("UPDATE registration SET api_key_encrypted = NULL")
        )
        await until_someone_waits_for("relation")
        for table in (*LEGACY_TABLES, "news_member"):  # 읽기는 기다리지 않는다
            assert await reader.fetch(f"SELECT * FROM {table}", timeout=1)
        await gate.execute("SELECT pg_advisory_unlock(1)")
        ok(await moving)
        with pytest.raises(REJECTED):
            await write
        for conn in (gate, writer, reader):
            await conn.close()

    asyncio.run(go())
    assert counts(legacy_db) == EXPECTED
    assert dump(legacy_db, *LEGACY_TABLES) == before


# ── 내리기 ──────────────────────────────────────────────────────────────────


def test_round_trip_without_changes_restores_the_original(legacy_db):
    seed(legacy_db)
    everything = (*LEGACY_TABLES, "news_member")
    original = dump(legacy_db, *everything)

    ok(upgrade(legacy_db))
    moved = dump(legacy_db, *EXPECTED)
    ok(downgrade(legacy_db))
    # 서버마다 키가 다른 유저의 서버별 키도 그대로다
    assert dump(legacy_db, *everything) == original
    assert_untouched(legacy_db)

    ok(upgrade(legacy_db))
    assert dump(legacy_db, *EXPECTED) == moved


def test_downgrade_registers_people_who_came_after_the_switch(legacy_db):
    """등록이 없는 서버에만 채운다. 뺀 캐릭터는 넣지 않는다."""
    seed(legacy_db)
    before = set(fetch(legacy_db, "SELECT r::text FROM registration r"))
    ok(upgrade(legacy_db))

    in_two_guilds, nowhere = 201, 202
    born = datetime(2027, 1, 2, tzinfo=UTC)
    insert(
        legacy_db,
        "user_profile",
        [
            {
                "discord_user_id": user,
                "api_key_encrypted": f"cipher-{user}",
                "representative_ocid": f"main-{user}",
            }
            for user in (in_two_guilds, nowhere)
        ],
    )
    insert(
        legacy_db,
        "user_character",
        [
            {
                "discord_user_id": user,
                "ocid": f"{name}-{user}",
                "maple_nickname": name,
                "excluded": name == "gone",
                "created_at": born,
            }
            for user in (in_two_guilds, nowhere)
            for name in ("main", "gone")
        ],
    )
    insert(
        legacy_db,
        "news_member",
        [
            {"guild_id": guild, "discord_user_id": user}
            for guild, user in [(5, in_two_guilds), (6, in_two_guilds), (7, TWO_KEYS)]
        ],
    )
    # 참여를 취소한 사람
    fetch(
        legacy_db,
        f"DELETE FROM news_member WHERE discord_user_id = {NO_KEY} RETURNING 1",
    )
    ok(downgrade(legacy_db))

    assert before <= set(fetch(legacy_db, "SELECT r::text FROM registration r"))
    added = f"discord_user_id > 200 OR (guild_id, discord_user_id) = (7, {TWO_KEYS})"
    assert fetch(
        legacy_db,
        "SELECT guild_id, discord_user_id, representative_ocid FROM registration"
        f" WHERE {added} ORDER BY 2, 1",
    ) == [
        (7, TWO_KEYS, None),
        (5, in_two_guilds, f"main-{in_two_guilds}"),
        (6, in_two_guilds, f"main-{in_two_guilds}"),
        (0, nowhere, f"main-{nowhere}"),
    ]
    assert fetch(
        legacy_db,
        f'SELECT guild_id, ocid, created_at FROM "character" WHERE {added}'
        " ORDER BY discord_user_id, guild_id, ocid",
    ) == [
        (7, "o1", fetch(legacy_db, _BORN.format("o1"))[0][0]),
        (7, "o2", fetch(legacy_db, _BORN.format("o2"))[0][0]),
        (5, f"main-{in_two_guilds}", born),
        (6, f"main-{in_two_guilds}", born),
        (0, f"main-{nowhere}", born),
    ]
    members = {user for (user,) in fetch(legacy_db, _MEMBERS)}
    assert members == {TWO_KEYS, NOT_REGISTERED, in_two_guilds}


_MEMBERS = "SELECT discord_user_id FROM news_member"
_BORN = "SELECT min(created_at) FROM \"character\" WHERE ocid = '{}' AND guild_id < 5"


def test_a_failed_downgrade_does_not_print_the_row(legacy_db):
    seed(legacy_db)
    ok(upgrade(legacy_db))
    insert(
        legacy_db,
        "user_profile",
        [{"discord_user_id": 201, "api_key_encrypted": "cipher-201"}],
    )
    on_db(
        legacy_db,
        lambda conn: conn.exec_driver_sql(
            "ALTER TABLE registration ADD CONSTRAINT no"
            " CHECK (api_key_encrypted <> 'cipher-201')"
        ),
    )
    run = downgrade(legacy_db)
    assert run.returncode != 0 and "SQLSTATE 23514" in run.stderr
    assert "cipher-201" not in run.stdout + run.stderr
    assert counts(legacy_db)["user_profile"] == EXPECTED["user_profile"] + 1
