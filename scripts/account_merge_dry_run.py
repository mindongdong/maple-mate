"""계정 모델 이관 미리 돌려 보기 — 건수, 키 충돌 수, 복호화 실패 수 (#105).

리비전과 같은 병합 함수를 쓴다. 읽기 전용 트랜잭션이라 DB 는 바뀌지 않고, 봇이 켜져 있어도 된다. 봇 컨테이너 밖에서
실행한다. 키와 닉네임은 출력하지 않는다. 이대로 배포하면 이관이 멈출 상태면 종료 코드가 1이다.
환경변수는 둘만 읽는다(`.env`도 읽지 않는다).

실행:
    DATABASE_URL='<DB 주소>' FERNET_MASTER_KEY='<마스터 키>' uv run python -m scripts.account_merge_dry_run
"""

from __future__ import annotations

import asyncio
import os
import sys
from collections import Counter

from sqlalchemy import Connection, text

from maple_mate.database.core import make_engine
from maple_mate.registration.account_merge import (
    AccountMergeError,
    MergedAccounts,
    expected_counts,
    merge_accounts,
    read_legacy,
)
from maple_mate.security.crypto import KeyCipher

# 이관 직전 리비전. 이관 리비전의 down_revision 과 같아야 한다
LEGACY_REVISION = "a3f8c6d1e520"


def report(conn: Connection, master_key: str | None) -> bool:
    """결과를 출력하고, 이대로 배포해도 이관이 멈추지 않으면 True."""
    revision = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
    if revision != LEGACY_REVISION:
        raise AccountMergeError(
            f"DB의 리비전이 {LEGACY_REVISION}이 아니라 {revision}이다"
        )
    legacy = read_legacy(conn)
    merged = merge_accounts(legacy, master_key)
    counts = expected_counts(conn)

    print("이관 뒤의 건수")
    for table, count in counts.items():
        print(f"{table}: {count}")
        if table == "user_profile":
            print(f"user_profile 중 키 있음: {len(merged.users_with_key)}")
    # 경험치 기록은 리비전이 SQL 로 옮겨서 여기서 대조할 병합 결과가 없다
    mismatched = [
        table
        for table, count in counts.items()
        if table != "user_exp_snapshot" and len(getattr(merged, table)) != count
    ]

    print("\n확인할 것")
    conflicts = sum(row["key_merge_notice"] for row in merged.user_profile)
    print(f"서버마다 키가 다른 유저: {conflicts}")
    print(f"참여 중이지만 키가 없는 유저: {len(merged.members_without_key)}")
    # 키를 지웠거나 넣지 않은 서버에서도 다른 서버에 남은 키가 유저의 키가 된다. 그 서버의 참여가 남아 있으면
    # 키로 보는 강화 운도 그 서버의 비교에 나온다
    regained = {
        (r.guild_id, r.discord_user_id)
        for r in legacy.registrations
        if r.api_key_encrypted is None and r.discord_user_id in merged.users_with_key
    }
    shown = regained & {(m.guild_id, m.discord_user_id) for m in legacy.members}
    print(f"키가 없던 서버에 다른 서버의 키가 쓰이는 유저: {_users(regained)}")
    print(f"그중 그 서버에 참여 중이라 강화 운도 비교에 나오는 유저: {_users(shown)}")
    print(f"같은 키를 등록한 유저: {_sharing(merged, master_key)}")
    print(f"복호화 실패: {len(merged.failures)}")
    for guild_id, user_id in merged.failures:
        print(f"- 서버 {guild_id}, 유저 {user_id}")
    if mismatched:
        print(f"병합 결과와 건수가 다른 테이블: {', '.join(mismatched)}")
    return not merged.failures and not mismatched


def _users(places: set[tuple[int, int]]) -> int:
    return len({user_id for _, user_id in places})


def _sharing(merged: MergedAccounts, master_key: str | None) -> int:
    """이관 뒤의 키가 다른 유저의 키와 같은 유저 수."""
    keys = [p["api_key_encrypted"] for p in merged.user_profile]
    if not any(keys):  # 저장된 키가 없으면 마스터 키도 없을 수 있다
        return 0
    cipher = KeyCipher(master_key)
    users = Counter(cipher.account_key(cipher.decrypt(key)) for key in keys if key)
    return sum(n for n in users.values() if n > 1)


async def main() -> bool:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        raise AccountMergeError("DATABASE_URL이 없다")
    engine = make_engine(database_url)
    try:
        async with engine.connect() as conn:
            # 읽는 동안 봇이 등록을 받아도 모든 조회가 같은 시점을 본다
            await conn.execution_options(
                isolation_level="REPEATABLE READ", postgresql_readonly=True
            )
            return await conn.run_sync(report, os.environ.get("FERNET_MASTER_KEY"))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    try:
        ok = asyncio.run(main())
    except AccountMergeError as exc:
        sys.exit(f"중단: {exc}")
    sys.exit(0 if ok else 1)
