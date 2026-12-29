"""usage metric: 날짜, 항목, 횟수만 세는 사용 지표 (#133)

새 표 하나만 만든다. 있던 표와 행은 건드리지 않는다.

Revision ID: f7c2a5d9e483
Revises: e6b1f4d8c729
Create Date: 2026-12-29 22:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "f7c2a5d9e483"
down_revision: str | None = "e6b1f4d8c729"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "usage_metric",
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("item", sa.String(length=32), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("day", "item"),
    )


def downgrade() -> None:
    op.drop_table("usage_metric")
