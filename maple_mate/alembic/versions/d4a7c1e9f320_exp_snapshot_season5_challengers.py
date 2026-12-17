"""exp_snapshot: 시즌 5 챌린저스 캐릭터의 본서버 적재분을 챌린저스로 보정

챌린저스 판정 스위치(realm.CHALLENGERS_ENABLED)가 꺼진 채로 시즌 5(2026-12-17 개방)가 열려,
스위치를 다시 켜기 전에 수집된 챌린저스 캐릭터 스냅샷이 realm '본서버' 로 쌓였다. 백필은 이미
있는 (ocid, 날짜)를 건너뛰므로 그대로 두면 챌린저스 리더보드·그래프에서 그 날짜가 빠진다.

시즌 개방일 이후 행만 바꾼다 — character.world 에 옛 시즌 `챌린저스N` 스냅샷이 남아 있어도 그
캐릭터의 12/17 이전 이력(본서버로 편입된 것, 0b6e2f4c8d19)은 건드리지 않는다. realm 은 PK 밖
일반 컬럼이라 충돌 없음.

⚠️ 다운그레이드는 no-op — 보정된 행과 스위치를 켠 뒤 정상 적재된 챌린저스 행을 구분할 수 없다.

Revision ID: d4a7c1e9f320
Revises: c8e2a4f6b1d9
Create Date: 2026-12-17 15:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d4a7c1e9f320"
down_revision: str | None = "c8e2a4f6b1d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        UPDATE exp_snapshot SET realm = '챌린저스'
        WHERE realm = '본서버'
          AND snapshot_date >= '2026-12-17'
          AND ocid IN (SELECT ocid FROM character WHERE world LIKE '챌린저스%')
        """
    )


def downgrade() -> None:
    pass
