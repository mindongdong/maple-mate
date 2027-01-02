"""user_character.scheduler_hidden: 스케줄러에서만 뺀 캐릭터 (#190)

칸 하나를 더한다. 있던 캐릭터는 모두 거짓이라 전처럼 스케줄러에 나온다. 있던 값은 바꾸지 않는다. 내리면 칸만
없어지고, 뺐던 캐릭터도 다시 스케줄러에 나온다.

Revision ID: d9b5f2c8e1a4
Revises: c7e4a1d9b562
Create Date: 2027-01-02 21:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d9b5f2c8e1a4"
down_revision: str | None = "c7e4a1d9b562"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "user_character",
        sa.Column(
            "scheduler_hidden",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("user_character", "scheduler_hidden")
