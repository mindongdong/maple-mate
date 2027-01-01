"""luck shown: 강화 운 순위에 나올지 (#287)

`news_member.luck_shown` 을 더한다. 있던 참여자는 모두 켜진 채라 전과 같이 강화 운에 나온다. 있던 값은 바꾸지
않는다. 내리면 칸만 없어지고, 껐던 사람도 이전 버전의 강화 운에는 나온다.

Revision ID: c7e4a1d9b562
Revises: b3f6d8a2c471
Create Date: 2026-12-30 18:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c7e4a1d9b562"
down_revision: str | None = "b3f6d8a2c471"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "news_member",
        sa.Column(
            "luck_shown",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("news_member", "luck_shown")
