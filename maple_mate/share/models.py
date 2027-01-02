"""공유 링크 ORM (#367, ADR-0038)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, String, func
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class ShareLink(Base):
    """링크 하나. 그림과 글은 저장소의 `s/<코드>/` 에 있다.

    닫으면 코드와 시각만 남기고 비운다. 저장소의 파일을 지운 뒤 행도 지운다(`service.sweep`).
    """

    __tablename__ = "share_link"

    code: Mapped[str] = mapped_column(String(32), primary_key=True)
    guild_id: Mapped[int | None] = mapped_column(BigInteger)
    discord_user_id: Mapped[int | None] = mapped_column(BigInteger)  # 만든 사람
    field: Mapped[str | None] = mapped_column(String(16))  # 비교의 분야나 `BRAG`
    realm: Mapped[str | None] = mapped_column(String(16))
    slot: Mapped[str | None] = mapped_column(String(16))  # 자랑한 부위
    # 이름이 보이는 다른 유저들. 가린 친구는 적지 않는다
    friend_ids: Mapped[list[int] | None] = mapped_column(ARRAY(BigInteger))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # 다 만들 때까지는 `service.SETTLED` 뒤라, 만들다 멈춘 링크는 곧 닫힌다
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
