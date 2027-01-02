"""일정 ORM (#413, ADR-0039)."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class Plan(Base):
    """일정 하나. 시작하고 24시간이 지나면 지운다(`service.sweep`).

    kind 가 `boss` 면 boss 와 difficulty, `other` 면 유저가 적은 title 이 있다.
    """

    __tablename__ = "plan"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    boss: Mapped[str | None] = mapped_column(String(32))  # `bosses.toml` 의 key
    difficulty: Mapped[str | None] = mapped_column(String(16))
    title: Mapped[str | None] = mapped_column(String(20))  # 로그에 남기지 않는다
    start_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    # 올린 서버. 비면 올리지 않고 나만 보는 일정이다(#414)
    guild_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    channel_id: Mapped[int | None] = mapped_column(BigInteger)
    message_id: Mapped[int | None] = mapped_column(BigInteger)  # 올리는 동안 비어 있다
    creator_id: Mapped[int | None] = mapped_column(BigInteger)  # 떠났으면 비운다
    capacity: Mapped[int | None] = mapped_column(Integer)
    # 매주 같은 때(#415). 시작해서 다음 주의 일정을 만들면 끈다(`service.renew`)
    weekly: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 시각을 바꾼 횟수. 바꿀 때마다 사람을 부르므로 막는다
    moves: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("0")
    )
    # 30분 전 알림을 보낸 때. 곧 시작해 보내지 않기로 했을 때도 적는다
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PlanMember(Base):
    """일정에 들어온 사람. 메이트에 키를 등록하지 않은 사람도 있다."""

    __tablename__ = "plan_member"

    plan_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("plan.id", ondelete="CASCADE"), primary_key=True
    )
    discord_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, index=True
    )
    joined_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
