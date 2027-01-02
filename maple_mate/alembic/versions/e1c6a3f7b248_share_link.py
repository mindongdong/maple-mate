"""share_link: 결과 공유 링크, news_member.share_shown: 친구의 공유 링크에 나오기 (#367)

빈 표 하나와 칸 하나를 더한다. 지금 참여 중인 사람의 칸은 모두 거짓이라, 스스로 켜기 전에는 친구의 링크에 이름이
나오지 않는다. 있던 값은 바꾸지 않는다. 내리면 표와 칸만 없어진다. 저장소의 파일은 남으므로 내리기 전에
`SHARE_LINKS=close` 로 모두 닫는다.

Revision ID: e1c6a3f7b248
Revises: d9b5f2c8e1a4
Create Date: 2027-01-02 23:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e1c6a3f7b248"
down_revision: str | None = "d9b5f2c8e1a4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "share_link",
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=True),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=True),
        sa.Column("field", sa.String(length=16), nullable=True),
        sa.Column("realm", sa.String(length=16), nullable=True),
        sa.Column("slot", sa.String(length=16), nullable=True),
        sa.Column("friend_ids", postgresql.ARRAY(sa.BigInteger()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("code"),
    )
    op.add_column(
        "news_member",
        sa.Column(
            "share_shown",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("news_member", "share_shown")
    op.drop_table("share_link")
