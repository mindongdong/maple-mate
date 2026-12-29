"""metrics ORM — 하루에 항목마다 한 행 (#133).

열은 이 셋뿐이다. 유저, 서버, 채널, 메시지를 알 수 있는 값은 넣지 않는다(`PRODUCT.md` 사용 지표).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import Date, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from ..database.core import Base


class UsageMetric(Base):
    __tablename__ = "usage_metric"

    day: Mapped[date] = mapped_column(Date, primary_key=True)  # KST
    item: Mapped[str] = mapped_column(String(32), primary_key=True)  # service.Item
    count: Mapped[int] = mapped_column(Integer, nullable=False)
