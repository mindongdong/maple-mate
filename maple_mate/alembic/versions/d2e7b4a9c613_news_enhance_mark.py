"""news enhance mark: 강화 이력을 어디까지 확인했는지 (#125)

새 표 하나만 만든다. 있던 표와 행은 건드리지 않는다.

Revision ID: d2e7b4a9c613
Revises: c5a8f1d3b927
Create Date: 2026-12-29 18:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d2e7b4a9c613"
down_revision: str | None = "c5a8f1d3b927"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_enhance_mark",
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("discord_user_id", "kind"),
    )


def downgrade() -> None:
    op.drop_table("news_enhance_mark")
