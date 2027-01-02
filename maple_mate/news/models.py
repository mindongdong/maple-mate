"""서버 소식 ORM — 참여 여부, 환영 기록, 직전 확인 값, 두 사람 사이의 기억, 일일 소식, 강화 소식, 메이플 업적 (ADR-0031·0035)."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class NewsMember(Base):
    """참여자. 행 존재 = 그 서버의 비교와 소식에 나오는 데 동의했다."""

    __tablename__ = "news_member"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    # 강화 성공·파괴 소식에 나올지. 새로 참여하면 둘 다 켜져 있고, 참여를 취소하면 행과 함께 지워진다.
    enhance_news: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    destroy_news: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    # 메이플 업적 소식에 나올지(#309). 동의 화면에서 업적을 본 사람만 켜진 채 시작한다(`service.join`).
    achievement_news: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("false")
    )
    # `/비교` 의 강화 운에 나올지(#287). 소식 스위치와 상관없다.
    luck_shown: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=text("true")
    )
    # 친구의 공유 링크에 이름과 캐릭터로 나올지(#367). 비어 있으면 안내 전이라 가린다. 공유 링크가 적힌 동의 화면을
    # 거쳐 참여했거나 서버에 안내가 올라가면 참이 된다(#369). 본인이 끈 것(거짓)은 안내가 올라가도 그대로다.
    share_shown: Mapped[bool | None] = mapped_column(Boolean)


class GuildWelcome(Base):
    """그 서버에서 환영한 기록. 참여를 취소해도 남아 다시 환영하지 않고, 키를 삭제하면 지워진다."""

    __tablename__ = "guild_welcome"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    discord_user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    welcomed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# `notice_state` 의 이름. 뒤에 서버 ID 가 붙고, 행이 있으면 첫 비교 카드를 올린 서버다(#175)
FIRST_PAIR_KEY = "first-pair:"
# 뒤에 서버 ID 가 붙는다. 값은 주간 경험치 그래프를 마지막으로 끝낸 주의 월요일이고, 껐으면 앞에 `off` (#269)
GRAPH_KEY = "exp-graph:"
# 뒤에 서버 ID 가 붙고, 행이 있으면 관리자가 소식을 껐다. 채널을 고르라고 다시 권하지 않는다(#273)
NEWS_OFF_KEY = "news-off:"
# 뒤에 서버 ID 가 붙고, 행이 있으면 업적 소식을 끈 사람의 업적도 센다는 개편 안내가 올라갔다
COUNTED_KEY = "counted:"
# 뒤에 서버 ID 가 붙는다. 공유 링크의 안내를 올렸거나 올리는 중인 서버이고, updated_at 은 그때다. 올린 것을
# 확인했으면 값이 `sent` 다(#369)
SHARE_TOLD_KEY = "share-told:"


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


class NewsBest(Base):
    """캐릭터의 지금까지 최고값(일일 소식, #126). 행이 없으면 첫 확인이라 알리지 않는다. 서버와 상관없다."""

    __tablename__ = "news_best"

    ocid: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    # `daily.KINDS`, 챌린저스의 전투력은 `daily.WEEKLY_POWER`
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NewsPending(Base):
    """다음 일일 소식에 실을 줄. 보내기 전에 지운다. detail 은 `{"value": 값}` 이고, 전투력 역전(#285)과 상한을 넘친 순위 소식(#128)은 `others` 에 상대가, 메이플 업적(#310)은 `id` 에 업적이 있다."""

    __tablename__ = "news_pending"
    __table_args__ = (Index("ix_news_pending_guild_id_realm", "guild_id", "realm"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    guild_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    realm: Mapped[str] = mapped_column(String(16), nullable=False)
    ocid: Mapped[str] = mapped_column(String(128), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    detail: Mapped[dict] = mapped_column(JSONB, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NewsCardDay(Base):
    """참여 인원이 많은 서버가 그날 받은 즉시 카드 수. 하루 상한(#128)이 쓴다."""

    __tablename__ = "news_card_day"

    guild_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    realm: Mapped[str] = mapped_column(String(16), primary_key=True)
    day: Mapped[date] = mapped_column(Date, nullable=False)  # `rules.news_day`
    cards: Mapped[int] = mapped_column(Integer, nullable=False)


class NewsEnhanceMark(Base):
    """강화 이력을 어디까지 봤는지(#125). 행이 없으면 첫 확인이라 알리지 않는다. 서버와 상관없다."""

    __tablename__ = "news_enhance_mark"

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)  # `enhance.SOURCES`
    seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class NewsGameAchievement(Base):
    """메이플 업적을 이뤘는지(#309). 행이 없으면 첫 확인이라 알리지 않는다. 서버와 상관없다."""

    __tablename__ = "news_game_achievement"

    discord_user_id: Mapped[int] = mapped_column(
        BigInteger, primary_key=True, autoincrement=False
    )
    # 업적이 온 메이플 계정 수. 0 = 아직 기준을 믿지 않는다(`game_achievements.compare`)
    accounts: Mapped[int] = mapped_column(Integer, nullable=False)
    # 목록에 있는 업적의 id → 이뤘는지
    states: Mapped[dict] = mapped_column(JSONB, nullable=False)
    checked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
