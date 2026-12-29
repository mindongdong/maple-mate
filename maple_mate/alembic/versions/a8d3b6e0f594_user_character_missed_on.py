"""user_character.missed_on: 순위에서 한 번 빠진 캐릭터를 본 날 (#108)

비어 있을 수 있는 열 하나를 더한다. 있던 행의 값은 건드리지 않는다. 내리면 세던 것만 사라진다.

Revision ID: a8d3b6e0f594
Revises: f7c2a5d9e483
Create Date: 2026-12-29 23:30:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8d3b6e0f594"
down_revision: str | None = "f7c2a5d9e483"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("user_character", sa.Column("missed_on", sa.Date(), nullable=True))


def downgrade() -> None:
    op.drop_column("user_character", "missed_on")
