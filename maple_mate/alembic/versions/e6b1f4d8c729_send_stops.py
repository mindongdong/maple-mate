"""send stops: 보낼 수 없어 멈춘 소식 채널과 알림 DM (#131)

비어 있을 수 있는 열 하나와 새 표 하나만 더한다. 있던 값은 건드리지 않는다.

Revision ID: e6b1f4d8c729
Revises: d2e7b4a9c613
Create Date: 2026-12-29 21:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e6b1f4d8c729"
down_revision: str | None = "d2e7b4a9c613"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "channel_settings",
        sa.Column("news_stopped_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_table(
        "user_dm_block",
        sa.Column(
            "discord_user_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column(
            "blocked_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("discord_user_id"),
    )


def downgrade() -> None:
    op.drop_table("user_dm_block")
    op.drop_column("channel_settings", "news_stopped_at")
