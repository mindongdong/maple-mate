"""plan, plan_member: 보스 약속과 그 밖의 일정 (#413)

빈 표 두 개를 더한다. 있던 표와 값은 그대로다. 내리면 잡아 둔 일정이 사라지고, 채널에 올라간 일정 카드의 버튼은
듣지 않는다.

Revision ID: a6f4d2c9e715
Revises: e1c6a3f7b248
Create Date: 2027-01-03 10:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a6f4d2c9e715"
down_revision: str | None = "e1c6a3f7b248"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "plan",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("boss", sa.String(length=32), nullable=True),
        sa.Column("difficulty", sa.String(length=16), nullable=True),
        sa.Column("title", sa.String(length=20), nullable=True),
        sa.Column("start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=True),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("creator_id", sa.BigInteger(), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=True),
        sa.Column(
            "weekly", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column("moves", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_plan_start_at", "plan", ["start_at"])
    op.create_index("ix_plan_guild_id", "plan", ["guild_id"])
    op.create_table(
        "plan_member",
        sa.Column("plan_id", sa.BigInteger(), nullable=False),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column(
            "joined_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["plan_id"], ["plan.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("plan_id", "discord_user_id"),
    )
    op.create_index(
        "ix_plan_member_discord_user_id", "plan_member", ["discord_user_id"]
    )


def downgrade() -> None:
    op.drop_table("plan_member")
    op.drop_table("plan")
