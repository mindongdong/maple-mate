"""notification ORM — 채널 알림 토글 + 공지/썬데이 발송 상태 + 개인 DM 구독 (design §5③④, ADR-0017).

- ChannelSettings: 채널별 공지/썬데이/서버 소식 알림 on/off (알림은 채널 단위, design §2).
- NoticeState: 카테고리별 마지막 발송 식별자 + 썬데이 마지막 발송 주차(키-값).
- UserDmBlock: DM 이 막혀 정기 알림을 멈춘 유저(#131).
- UserNotification: 공지·썬데이의 **개인 DM 구독**(행 존재=구독, 시각 없음, ADR-0017·0035).
- NotificationSubscription: 서버별이던 옛 구독. 보관만 한다.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, String, func, text
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base

# notice_state 의 `apart:<유저 ID>` 행 — 함께 있는 서버가 없어 정기 알림을 보내지 못한 사람(#283).
APART_KEY = "apart:"


class ChannelSettings(Base):
    __tablename__ = "channel_settings"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    channel_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)

    notice_alert: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    sunday_alert: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 쓰지 않는다(#129) — 매일의 경험치 발송을 없앴고, 주간 그래프는 소식 채널로 간다(#269). 이전 버전으로 되돌릴 때를 위해 값은 남긴다.
    exp_alert: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # 서버 소식(ADR-0031). private=참여자만 보던 방식 — 없어져 소식이 멈췄고, 관리자가 채널을
    # 다시 골라야 한다(#129). board_message_id 는 옛 현황판을 지울 때만, thread_id 는 쓰지 않는다.
    news_alert: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    news_private: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    news_board_message_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    news_thread_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # 채널이 지워졌거나 권한이 없어 소식을 멈춘 때. 관리자가 채널을 다시 고르면 비운다(#131).
    news_stopped_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class NoticeState(Base):
    __tablename__ = "notice_state"

    # category 예: "notice", "notice-update"(공지 카테고리별 마지막 식별자), "sunday"(마지막 발송 주차),
    # "news:daily"(일일 소식을 마지막으로 판정한 날짜), "job:news"(잡의 마지막 실행 — updated_at, #154),
    # "key_merge_notice"(키 통합 안내 DM 을 한 바퀴 돌렸다, #109)
    # "renewal_notice"(개편 안내 — updated_at 이 0.2.0 베타를 처음 켠 때, 값은 `sent`·`closed`, #275)
    # "guild:<서버 ID>"(봇이 있는 서버 — 값은 봇 ID 목록, 없는 것을 확인했으면 앞에 `-`, #149)
    # "first-pair:<서버 ID>"(첫 비교 카드를 올린 서버, #175)
    # "switch:<이름>"(끈 기능 — 값은 운영자 메모, updated_at 은 끈 시각, #156)
    # "catch_up:<잡>"(놓친 잡을 다시 돌린 예정 시각과 횟수, #157)
    # "cs:panel"(문의 채널에 올린 안내 — 값은 "<채널 ID>:<메시지 ID>", #161)
    # "exp-graph:<서버 ID>"(주간 경험치 그래프를 끝낸 주의 월요일 — `2027-01-11`, 껐으면 `off 2027-01-11`, #269)
    # "news-off:<서버 ID>"(서버 관리 권한자가 소식을 끈 서버. 채널을 다시 고르면 뜻이 없다, #273)
    # "share-told:<서버 ID>"(공유 링크의 안내 — updated_at 이 올린 때, 올라간 것을 확인했으면 값이 `sent`, #369)
    # "scheduler:<유저 ID>"(오늘 정시 스케줄러 알림을 보냈다 — 다음 날 지운다, #183)
    # "apart:<유저 ID>"(정기 알림을 보내지 못했고 함께 있는 서버가 없었다 — updated_at 이 마지막으로 못 보낸 때.
    # 다음 알림이 가면 지운다, #283)
    category: Mapped[str] = mapped_column(String(32), primary_key=True)
    last_identifier: Mapped[str | None] = mapped_column(String(128), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class UserNotification(Base):
    __tablename__ = "user_notification"

    # 행 존재 = 구독. kind 는 service 의 KIND_* 상수("notice", "sunday")다.
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)


class UserDmBlock(Base):
    """행 존재 = DM 이 막혀 정기 알림(스케줄러·공지·썬데이)을 멈췄다. 켜 둔 알림은 그대로 남는다(#131)."""

    __tablename__ = "user_dm_block"

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    blocked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NotificationSubscription(Base):
    """서버별 구독. 보관용이다 — 봇은 `registration/legacy.py`에서만 다룬다."""

    __tablename__ = "notification_subscription"

    # PK = (guild_id, discord_user_id, kind). 행 존재 = 구독(별도 on/off 컬럼 없음, ADR-0017 결정 5).
    # kind ∈ {"notice","sunday"} — service 의 KIND_* 상수로 고정(옛 "exp" 행은 읽지 않는다, #129). 시각·realm 컬럼 없음
    # (고정 주기 콘텐츠라 사용자 시각 불필요; 스케줄러 DM 은 별 테이블 scheduler_subscription).
    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
