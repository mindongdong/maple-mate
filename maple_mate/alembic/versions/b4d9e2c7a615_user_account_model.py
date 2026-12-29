"""user account model: 서버별 등록을 유저 단위로 옮긴다 (ADR-0035)

docs/account-model-migration-plan.md 의 순서대로 한 트랜잭션에서 한다.

1. 새 테이블 6개를 만들고 news_member 에 강화·파괴 소식 열을 더한다.
2. 기존 테이블을 읽어 합치고 넣는다. 병합 규칙은 dry-run 과 같은 함수다(`registration/account_merge.py`).
3. 건수를 대조한다. 하나라도 다르거나 허용한 수보다 많은 키를 읽지 못하면 예외를 내고 전부 취소된다.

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
    _create_tables()
    conn = op.get_bind()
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
    if not EXISTING_MEMBER_NEWS:
        op.execute("UPDATE news_member SET enhance_news = false, destroy_news = false")

    _check_counts(conn, expected, users_with_key=len(merged.users_with_key))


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
    for name in ("enhance_news", "destroy_news"):
        op.add_column("news_member", _flag(name, default=True))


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
    with _without_row_values("기존 테이블로 되돌리기"):
        op.get_bind().execute(sa.text(_RESTORE_REGISTRATIONS))
    for name in ("destroy_news", "enhance_news"):
        op.drop_column("news_member", name)
    for table in reversed(_USER_TABLES):
        op.drop_table(table)
