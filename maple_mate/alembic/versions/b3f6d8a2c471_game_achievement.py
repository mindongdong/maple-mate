"""game achievement: 업적을 이뤘는지와 업적 소식 스위치 (#309)

빈 표 하나와 `news_member.achievement_news` 를 더한다. 있던 참여자는 모두 꺼진 채다. 동의 화면에서 업적을 보지
않았다. 새로 참여하는 사람의 값은 봇이 적는다. 있던 값은 바꾸지 않는다.

Revision ID: b3f6d8a2c471
Revises: a8d3b6e0f594
Create Date: 2026-12-30 14:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "b3f6d8a2c471"
down_revision: str | None = "a8d3b6e0f594"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_game_achievement",
        sa.Column(
            "discord_user_id", sa.BigInteger(), autoincrement=False, nullable=False
        ),
        sa.Column("accounts", sa.Integer(), nullable=False),
        sa.Column("states", postgresql.JSONB(), nullable=False),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("discord_user_id"),
    )
    op.add_column(
        "news_member",
        sa.Column(
            "achievement_news",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("news_member", "achievement_news")
    op.drop_table("news_game_achievement")
