"""서버 소식 ORM — 참여 여부, 직전 확인 값, 두 사람 사이의 기억 (ADR-0031)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import BigInteger, Date, DateTime, Float, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class NewsMember(Base):
    """소식 참여자. 행 존재 = 참여(참여를 누른 사람끼리만 비교한다)."""

    __tablename__ = "news_member"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NewsState(Base):
    """참여 캐릭터의 직전 확인 값. 행이 없으면 첫 확인이라 소식을 만들지 않는다."""

    __tablename__ = "news_state"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    realm: Mapped[str] = mapped_column(String(16), primary_key=True)
    ocid: Mapped[str] = mapped_column(String(128), primary_key=True)
    level: Mapped[int] = mapped_column(Integer, nullable=False)
    progress: Mapped[float] = mapped_column(Float, nullable=False)  # 레벨 + 레벨 내 %


class NewsPairState(Base):
    """두 캐릭터 사이의 기억(선두·기준 격차·마지막 소식 날짜). ocid_a < ocid_b."""

    __tablename__ = "news_pair_state"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    realm: Mapped[str] = mapped_column(String(16), primary_key=True)
    ocid_a: Mapped[str] = mapped_column(String(128), primary_key=True)
    ocid_b: Mapped[str] = mapped_column(String(128), primary_key=True)
    leader: Mapped[str] = mapped_column(String(128), nullable=False)
    anchor: Mapped[float | None] = mapped_column(Float, nullable=True)  # NULL=이웃 아님
    last_sent: Mapped[date | None] = mapped_column(Date, nullable=True)
    flipped_on: Mapped[date | None] = mapped_column(Date, nullable=True)
