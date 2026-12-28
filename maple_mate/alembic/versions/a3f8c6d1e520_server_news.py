"""server news: 소식 참여자·직전 값·쌍 기억 + 채널 설정 (ADR-0031)

- news_member: 소식 참여자(행 존재 = 참여).
- news_state / news_pair_state: 15분마다 비교할 직전 값과 두 캐릭터 사이의 기준 격차.
- channel_settings: 소식 켜짐·참여자 전용 여부·현황판 메시지·비공개 스레드.

Revision ID: a3f8c6d1e520
Revises: d4a7c1e9f320
Create Date: 2026-12-28 18:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f8c6d1e520"
down_revision: str | None = "d4a7c1e9f320"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_member",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("guild_id", "discord_user_id"),
    )
    op.create_table(
        "news_state",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("realm", sa.String(length=16), nullable=False),
        sa.Column("ocid", sa.String(length=128), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("progress", sa.Float(), nullable=False),
        sa.PrimaryKeyConstraint("guild_id", "realm", "ocid"),
    )
    op.create_table(
        "news_pair_state",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("realm", sa.String(length=16), nullable=False),
        sa.Column("ocid_a", sa.String(length=128), nullable=False),
        sa.Column("ocid_b", sa.String(length=128), nullable=False),
        sa.Column("leader", sa.String(length=128), nullable=False),
        sa.Column("anchor", sa.Float(), nullable=False),
        sa.Column("last_sent", sa.Date(), nullable=True),
        sa.Column("flipped_on", sa.Date(), nullable=True),
        sa.PrimaryKeyConstraint("guild_id", "realm", "ocid_a", "ocid_b"),
    )
    for name in ("news_alert", "news_private"):
        op.add_column(
            "channel_settings",
            sa.Column(
                name, sa.Boolean(), server_default=sa.text("false"), nullable=False
            ),
        )
    for name in ("news_board_message_id", "news_thread_id"):
        op.add_column(
            "channel_settings", sa.Column(name, sa.BigInteger(), nullable=True)
        )


def downgrade() -> None:
    for name in (
        "news_thread_id",
        "news_board_message_id",
        "news_private",
        "news_alert",
    ):
        op.drop_column("channel_settings", name)
    op.drop_table("news_pair_state")
    op.drop_table("news_state")
    op.drop_table("news_member")
