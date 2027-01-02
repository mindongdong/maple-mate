"""registration ORM — 유저에 하나인 키·대표와 캐릭터 N개 (ADR-0035).

- `UserProfile`: 유저 1레코드. 개인 키와 그 상태, 대표 캐릭터 포인터.
- `UserCharacter`: (유저, ocid) N레코드. 저장된 메이플 캐릭터(닉·레벨 스냅샷).
  부모 행(`UserProfile`)은 캐릭터/키 등록 시 자동 upsert. DB 제약(FK)은 두지 않는다.
- `Registration`·`Character`: 서버별이던 옛 테이블. 되돌리기용으로 보관만 한다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class UserProfile(Base):
    __tablename__ = "user_profile"

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )

    # 개인 키(Fernet 암호문). NULL = 미등록.
    api_key_encrypted: Mapped[str | None] = mapped_column(String, nullable=True)
    # 이 키를 등록하거나 교체한 시각. 서버별 등록에서 옮긴 키는 시각을 몰라 NULL.
    key_registered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # 넥슨이 무효라고 답한 시각. 값이 있으면 비교와 소식에서 빠진다.
    key_invalid_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # 서버마다 키가 달라 하나만 남긴 유저. 본인에게 아직 알리지 않았다는 표시다.
    key_merge_notice: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 대표 캐릭터 ocid. NULL=자동(최고 레벨) / 값=수동 지정(/대표지정, 그릴링 5·6).
    representative_ocid: Mapped[str | None] = mapped_column(String(128), nullable=True)


class UserCharacter(Base):
    __tablename__ = "user_character"

    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ocid: Mapped[str] = mapped_column(String(128), primary_key=True)

    maple_nickname: Mapped[str] = mapped_column(String(64), nullable=False)
    # 레벨 스냅샷. 자동 대표 = 저장 레벨 최고값. 미상 시 NULL(타이브레이크로 처리).
    level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # world_name 스냅샷(realm 신호, ADR-0009). `챌린저스N`=챌린저스, NULL 과 그 외=본서버.
    world: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # 서버별 등록 때 직접 고른 캐릭터. 자동 갱신이 순위나 계정과 상관없이 남긴다. 새로 만드는 길은 없다.
    pinned: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 본인이 뺀 캐릭터. 목록·비교·수집에서 빠지고, 다시 등록하거나 가져오면 돌아온다.
    excluded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 스케줄러와 정시 알림에서만 뺀 캐릭터. 비교와 소식은 보지 않는다 (#190).
    scheduler_hidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 매일 갱신에서 저장할 순위에 한 번 들지 못한 날(KST). 다른 날에 이어서 또 들지 못하면 행을 지운다 (#108).
    missed_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    # 자동 대표의 동률과 이력의 기준 캐릭터를 정한다.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Registration(Base):
    """서버별 등록. 보관용이다 — 봇은 `legacy.py`에서만 다룬다."""

    __tablename__ = "registration"

    # PK = (guild_id, discord_user_id). Discord snowflake = 64bit → BigInteger.
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    # 개인 키(Fernet 암호문). 키 미등록이면 NULL → 스펙류만 가능. 유저당 1개(계정 공유, 그릴링 1).
    api_key_encrypted: Mapped[str | None] = mapped_column(String, nullable=True)
    # 대표 캐릭터 ocid. NULL=자동(최고 레벨) / 값=수동 지정(/대표지정, 그릴링 5·6).
    representative_ocid: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Character(Base):
    """서버별 캐릭터. 보관용이다 — 봇은 `legacy.py`에서만 다룬다."""

    __tablename__ = "character"

    # PK = (guild_id, discord_user_id, ocid). 같은 유저가 같은 캐릭(ocid) 재등록 시 upsert.
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    ocid: Mapped[str] = mapped_column(String(128), primary_key=True)

    maple_nickname: Mapped[str] = mapped_column(String(64), nullable=False)
    # 등록 시 레벨 스냅샷(그릴링 5). 자동 대표 = 저장 레벨 최고값. 미상 시 NULL(타이브레이크로 처리).
    level: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 등록 시 world_name 스냅샷(realm 신호, ADR-0009). NULL=본서버(레거시). `챌린저스N`=챌린저스.
    # realm 판정은 registration.realm.is_challengers(world). 미상 시 NULL → 본서버로 해석.
    world: Mapped[str | None] = mapped_column(String(64), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
    # 서버 내 닉네임 중복 허용(MVP) → maple_nickname 에 unique 제약 없음.
