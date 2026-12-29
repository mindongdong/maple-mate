"""daily news: 업적 판정용 최고값, 보내기 전의 소식, 하루에 보낸 카드 수 (#126)

- news_best: 캐릭터마다 지금까지의 최고 레벨·유니온·전투력. 서버와 상관없다.
- news_pending: 다음 일일 소식에 실을 줄. 서버마다 따로 있다.
- news_card_day: 서버가 그날 받은 즉시 카드 수 (#128 이 쓴다).

새 표만 만든다. 있던 표와 행은 건드리지 않는다.

Revision ID: c5a8f1d3b927
Revises: b4d9e2c7a615
Create Date: 2026-12-29 14:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c5a8f1d3b927"
down_revision: str | None = "b4d9e2c7a615"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "news_best",
        sa.Column("ocid", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("ocid", "kind"),
    )
    op.create_table(
        "news_pending",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("realm", sa.String(length=16), nullable=False),
        sa.Column("ocid", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("detail", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_news_pending_guild_id_realm", "news_pending", ["guild_id", "realm"]
    )
    op.create_table(
        "news_card_day",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("realm", sa.String(length=16), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("cards", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("guild_id", "realm"),
    )


def downgrade() -> None:
    op.drop_table("news_card_day")
    op.drop_index("ix_news_pending_guild_id_realm", table_name="news_pending")
    op.drop_table("news_pending")
    op.drop_table("news_best")
