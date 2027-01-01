"""user account model: 서버별 등록을 유저 단위로 옮긴다 (ADR-0035)

docs/account-model-migration-plan.md 의 순서대로 한 트랜잭션에서 한다.

1. 기존 테이블의 쓰기를 막고 새 테이블 6개를 만든다.
2. 기존 테이블을 읽어 합치고 넣는다. 병합 규칙은 dry-run 과 같은 함수다(`registration/account_merge.py`).
3. news_member 에 강화·파괴 소식 열을 더한다.
4. 건수를 대조한다. 하나라도 다르거나 허용한 수보다 많은 키를 읽지 못하면 예외를 내고 전부 취소된다.
5. 기존 테이블에 트리거를 걸어, 아직 켜져 있는 이전 봇의 쓰기를 오류로 막는다.

기존 테이블은 지우지 않는다. 키가 저장돼 있으면 `FERNET_MASTER_KEY` 가 필요하다.
내릴 때는 키를 복호화하지 않고, 전환 뒤에 생긴 등록을 기존 테이블에 채운 다음 새 테이블을 지운다.

Revision ID: b4d9e2c7a615
Revises: a3f8c6d1e520
Create Date: 2026-12-29 10:00:00.000000

"""

from __future__ import annotations

import os
from collections.abc import Iterator, Sequence
from contextlib import contextmanager

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import DBAPIError

from maple_mate.registration.account_merge import (
    AccountMergeError,
    expected_counts,
    merge_accounts,
    read_legacy,
)

# revision identifiers, used by Alembic.
revision: str = "b4d9e2c7a615"
down_revision: str | None = "a3f8c6d1e520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# 지금 참여 중인 사람의 강화·파괴 소식. 동의 화면에서 본 적이 없어 끈 채로 옮긴다. 새로 참여하면 켜진다.
EXISTING_MEMBER_NEWS = False

_USER_TABLES = (
    "user_profile",
    "user_character",
    "user_notification",
    "user_scheduler_subscription",
    "user_exp_snapshot",
    "guild_welcome",
)

_LEGACY_TABLES = (
    "registration",
    '"character"',
    "scheduler_subscription",
    "notification_subscription",
    "exp_snapshot",
)


@contextmanager
def _without_row_values(step: str) -> Iterator[None]:
    """DB 오류를 행의 값이 없는 문구로 바꾼다.

    Postgres 의 DETAIL 에는 실패한 행이 통째로 들어 있어, 그대로 두면 암호문과 닉네임이 컨테이너 로그에 남는다.
    """
    try:
        yield
    except DBAPIError as exc:
        code = getattr(exc.orig, "sqlstate", None)
        raise AccountMergeError(f"{step} 실패 (SQLSTATE {code})") from None


def upgrade() -> None:
    conn = op.get_bind()
    with _without_row_values("기존 테이블 잠그기"):
        _lock_writes(conn)
    _create_tables()
    with _without_row_values("기존 테이블 읽기"):
        merged = merge_accounts(read_legacy(conn), os.environ.get("FERNET_MASTER_KEY"))
        expected = expected_counts(conn)

    allowed = int(os.environ.get("ACCOUNT_MERGE_ALLOWED_FAILURES") or 0)
    if len(merged.failures) > allowed:
        raise AccountMergeError(
            f"복호화하지 못한 키가 {len(merged.failures)}개다(허용 {allowed}개)."
            " dry-run 으로 원인을 확인한다"
        )

    for table in _USER_TABLES:
        with _without_row_values(f"{table} 옮기기"):
            if table == "user_exp_snapshot":
                conn.execute(sa.text(_COPY_EXP_SNAPSHOTS))
            elif rows := getattr(merged, table):
                conn.execute(sa.table(table, *map(sa.column, rows[0])).insert(), rows)
    # 여기부터 커밋까지 news_member 는 읽기도 기다린다. 그래서 오래 걸리는 복사 뒤에 한다
    for name in ("enhance_news", "destroy_news"):
        op.add_column("news_member", _flag(name, default=True))
    if not EXISTING_MEMBER_NEWS:
        op.execute("UPDATE news_member SET enhance_news = false, destroy_news = false")

    _check_counts(conn, expected, users_with_key=len(merged.users_with_key))
    _reject_old_bot()


def _lock_writes(conn: sa.Connection) -> None:
    """배포하는 동안 이전 봇이 켜져 있다. 복사하는 사이의 쓰기는 커밋까지 기다리게 하고, 읽기는 막지 않는다.

    10초 안에 잡지 못하거나 이전 봇의 쓰기와 서로 기다리면 오류로 전부 취소되고, 컨테이너가 다시 시도한다.
    """
    conn.execute(sa.text("SET LOCAL lock_timeout = '10s'"))  # 뒤의 리비전까지 간다
    tables = ", ".join((*_LEGACY_TABLES, "news_member"))
    conn.execute(sa.text(f"LOCK TABLE {tables} IN SHARE ROW EXCLUSIVE MODE"))


def _reject_old_bot() -> None:
    """이전 봇이 옛 테이블에만 써서 조용히 사라지는 변경을 오류로 바꾼다.

    새 봇은 연결 이름으로 알아본다(`database/core.py` 의 `make_engine`). 키를 바꾸고 지울 때 옛 테이블도 고친다.
    문장마다 한 번 걸려, 맞는 행이 없는 쓰기도 성공으로 보이지 않는다.
    """
    op.execute("""
        CREATE FUNCTION reject_old_bot() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION '옮긴 테이블이라 새 봇만 쓸 수 있다' USING ERRCODE = '55000';
        END $$
    """)
    for table in _LEGACY_TABLES:
        op.execute(f"""
            CREATE TRIGGER reject_old_bot BEFORE INSERT OR UPDATE OR DELETE ON {table}
            FOR EACH STATEMENT WHEN (current_setting('application_name') <> 'maple-mate')
            EXECUTE FUNCTION reject_old_bot()
        """)


# 같은 캐릭터·날짜는 가장 늦게 받은 행. 행이 많아 SQL 로 옮긴다
_COPY_EXP_SNAPSHOTS = """
    INSERT INTO user_exp_snapshot (
        discord_user_id, ocid, snapshot_date, realm, character_level, exp_rate, fetched_at
    )
    SELECT DISTINCT ON (discord_user_id, ocid, snapshot_date)
        discord_user_id, ocid, snapshot_date, realm, character_level, exp_rate, fetched_at
    FROM exp_snapshot
    ORDER BY discord_user_id, ocid, snapshot_date, fetched_at DESC, guild_id DESC
"""


def _check_counts(
    conn: sa.Connection, expected: dict[str, int], *, users_with_key: int
) -> None:
    def count(source: str) -> int:
        return conn.execute(sa.text(f"SELECT count(*) FROM {source}")).scalar_one()

    wanted = {**expected, "user_profile 중 키 있음": users_with_key}
    actual = {table: count(table) for table in expected}
    actual["user_profile 중 키 있음"] = count(
        "user_profile WHERE api_key_encrypted IS NOT NULL"
    )
    wrong = [
        f"{name}: 기대 {n}, 실제 {actual[name]}"
        for name, n in wanted.items()
        if actual[name] != n
    ]
    if wrong:
        raise AccountMergeError("옮긴 건수가 다르다 — " + " / ".join(wrong))


def _create_tables() -> None:
    op.create_table(
        "user_profile",
        sa.Column(
            "discord_user_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("api_key_encrypted", sa.String(), nullable=True),
        sa.Column("key_registered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("key_invalid_at", sa.DateTime(timezone=True), nullable=True),
        _flag("key_merge_notice", default=False),
        sa.Column("representative_ocid", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("discord_user_id"),
    )
    op.create_table(
        "user_character",
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("ocid", sa.String(length=128), nullable=False),
        sa.Column("maple_nickname", sa.String(length=64), nullable=False),
        sa.Column("level", sa.Integer(), nullable=True),
        sa.Column("world", sa.String(length=64), nullable=True),
        _flag("pinned", default=False),
        _flag("excluded", default=False),
        _now("created_at"),
        sa.PrimaryKeyConstraint("discord_user_id", "ocid"),
    )
    op.create_table(
        "user_notification",
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.PrimaryKeyConstraint("discord_user_id", "kind"),
    )
    op.create_table(
        "user_scheduler_subscription",
        sa.Column(
            "discord_user_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("hour", sa.Integer(), nullable=False),
        sa.Column("excluded_categories", sa.String(length=64), nullable=True),
        _flag("enabled", default=True),
        sa.PrimaryKeyConstraint("discord_user_id"),
    )
    op.create_table(
        "user_exp_snapshot",
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("ocid", sa.String(length=128), nullable=False),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("realm", sa.String(length=16), nullable=False),
        sa.Column("character_level", sa.Integer(), nullable=False),
        sa.Column("exp_rate", sa.Float(), nullable=True),
        _now("fetched_at"),
        sa.PrimaryKeyConstraint("discord_user_id", "ocid", "snapshot_date"),
    )
    op.create_table(
        "guild_welcome",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        _now("welcomed_at"),
        sa.PrimaryKeyConstraint("guild_id", "discord_user_id"),
    )


def _flag(name: str, *, default: bool) -> sa.Column:
    value = sa.text("true" if default else "false")
    return sa.Column(name, sa.Boolean(), server_default=value, nullable=False)


def _now(name: str) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("now()"),
        nullable=False,
    )


# 이전 버전이 볼 수 있게 채울 등록: 참여한 서버 중 등록이 없는 곳. 참여도 등록도 없으면 DM 등록(0).
# 새로 만든 등록에만 캐릭터를 넣어, 원래 있던 등록은 그대로 둔다.
_RESTORE_REGISTRATIONS = """
    WITH place AS (
        SELECT m.guild_id, m.discord_user_id
        FROM news_member m
        UNION ALL
        SELECT 0, p.discord_user_id
        FROM user_profile p
        WHERE NOT EXISTS (
            SELECT FROM news_member m WHERE m.discord_user_id = p.discord_user_id
        ) AND NOT EXISTS (
            SELECT FROM registration r WHERE r.discord_user_id = p.discord_user_id
        )
    ), added AS (
        INSERT INTO registration (
            guild_id, discord_user_id, api_key_encrypted, representative_ocid
        )
        SELECT place.guild_id, p.discord_user_id, p.api_key_encrypted, p.representative_ocid
        FROM place JOIN user_profile p USING (discord_user_id)
        ON CONFLICT (guild_id, discord_user_id) DO NOTHING
        RETURNING guild_id, discord_user_id
    )
    INSERT INTO "character" (
        guild_id, discord_user_id, ocid, maple_nickname, level, world, created_at
    )
    SELECT added.guild_id, c.discord_user_id, c.ocid, c.maple_nickname, c.level, c.world,
           c.created_at
    FROM added JOIN user_character c USING (discord_user_id)
    WHERE NOT c.excluded
    ON CONFLICT DO NOTHING
"""


def downgrade() -> None:
    op.execute("DROP FUNCTION reject_old_bot() CASCADE")  # 트리거도 함께
    with _without_row_values("기존 테이블로 되돌리기"):
        op.get_bind().execute(sa.text(_RESTORE_REGISTRATIONS))
    for name in ("destroy_news", "enhance_news"):
        op.drop_column("news_member", name)
    for table in reversed(_USER_TABLES):
        op.drop_table(table)
