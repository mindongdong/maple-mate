"""서버별 등록을 유저 단위로 합치기 (ADR-0035, docs/account-model-migration-plan.md, #105).

이관 리비전과 dry-run(`scripts/account_merge_dry_run.py`)이 같은 함수를 쓴다.

    legacy = read_legacy(conn)                    # 기존 테이블 읽기
    merged = merge_accounts(legacy, master_key)   # 새 테이블에 넣을 행. DB 를 쓰지 않는다
    expected = expected_counts(conn)              # 병합 결과와 따로 센 건수

- ORM 모델을 쓰지 않는다. 기존 모델은 나중에 지워지지만 리비전은 남는다. 같은 이유로 머지한 뒤에는 고치지 않는다.
- 경험치 기록(`exp_snapshot`)은 행이 많아 합치지 않고 건수만 센다. 리비전이 SQL 로 옮긴다.
- 키와 닉네임을 로그, 예외 문구, repr 에 남기지 않는다.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import Connection, text

from ..security.crypto import InvalidToken, KeyCipher


class AccountMergeError(RuntimeError):
    """이관을 멈춰야 하는 상태."""


# ── 입력: 기존 테이블의 행. 필드 이름이 곧 열 이름이다 ─────────────────────────


class RegistrationRow(NamedTuple):
    guild_id: int  # 0 = DM 등록. 서버 하나로 본다
    discord_user_id: int
    api_key_encrypted: str | None
    representative_ocid: str | None
    updated_at: datetime


class CharacterRow(NamedTuple):
    guild_id: int
    discord_user_id: int
    ocid: str
    maple_nickname: str
    level: int | None
    world: str | None
    created_at: datetime
    updated_at: datetime


class NotificationRow(NamedTuple):
    guild_id: int
    discord_user_id: int
    kind: str


class SchedulerRow(NamedTuple):
    guild_id: int
    discord_user_id: int
    hour: int
    excluded_categories: str | None
    updated_at: datetime


class MemberRow(NamedTuple):
    guild_id: int
    discord_user_id: int
    created_at: datetime


@dataclass(frozen=True, repr=False)
class LegacyAccounts:
    registrations: Sequence[RegistrationRow]
    characters: Sequence[CharacterRow]
    notifications: Sequence[NotificationRow]
    schedulers: Sequence[SchedulerRow]
    members: Sequence[MemberRow]


# ── 출력 ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, repr=False)
class MergedAccounts:
    """새 테이블에 넣을 행(필드 이름 = 테이블 이름, 행의 키 = 열 이름)과 확인할 값."""

    user_profile: list[dict[str, Any]]
    user_character: list[dict[str, Any]]
    user_notification: list[dict[str, Any]]
    user_scheduler_subscription: list[dict[str, Any]]
    guild_welcome: list[dict[str, Any]]

    failures: list[tuple[int, int]]  # 키를 복호화하지 못한 등록 (서버, 유저)
    users_with_key: set[int]  # 새 테이블에서 키가 있어야 하는 유저
    members_without_key: set[int]  # 참여 중이지만 키가 없어 비교와 소식에서 빠질 유저


# ── 읽기 ────────────────────────────────────────────────────────────────────


def read_legacy(conn: Connection) -> LegacyAccounts:
    """기존 테이블을 읽는다. 열마다 타입이 정해져 있는 행으로 돌려준다."""

    def rows(row_type, table):
        columns = ", ".join(row_type._fields)
        return [
            row_type(*r) for r in conn.execute(text(f"SELECT {columns} FROM {table}"))
        ]

    return LegacyAccounts(
        registrations=rows(RegistrationRow, "registration"),
        characters=rows(CharacterRow, '"character"'),  # 예약어라 따옴표가 필요하다
        notifications=rows(NotificationRow, "notification_subscription"),
        schedulers=rows(SchedulerRow, "scheduler_subscription"),
        members=rows(MemberRow, "news_member"),
    )


_EXPECTED_COUNTS = {
    "user_profile": "SELECT count(DISTINCT discord_user_id) FROM registration",
    "user_character": 'SELECT count(DISTINCT (discord_user_id, ocid)) FROM "character"',
    "user_notification": (
        "SELECT count(DISTINCT (discord_user_id, kind))"
        " FROM notification_subscription WHERE kind <> 'exp'"
    ),
    "user_scheduler_subscription": (
        "SELECT count(DISTINCT discord_user_id) FROM scheduler_subscription"
    ),
    "user_exp_snapshot": (
        "SELECT count(DISTINCT (discord_user_id, ocid, snapshot_date)) FROM exp_snapshot"
    ),
    "guild_welcome": "SELECT count(*) FROM news_member",
}


def expected_counts(conn: Connection) -> dict[str, int]:
    """새 테이블 이름 → 있어야 하는 행 수. 병합 함수를 거치지 않고 기존 테이블에서 센다.

    키가 있는 유저 수는 복호화해야 알 수 있어 여기 없다. `MergedAccounts.users_with_key`를 쓴다.
    """
    return {
        table: conn.execute(text(sql)).scalar_one()
        for table, sql in _EXPECTED_COUNTS.items()
    }


# ── 병합 ────────────────────────────────────────────────────────────────────


def merge_accounts(legacy: LegacyAccounts, master_key: str | None) -> MergedAccounts:
    """이관 계획의 '병합 규칙'. 행의 순서와 상관없이 결과가 같다.

    '가장 최근'은 `updated_at`이 가장 늦은 행이고, 같으면 `guild_id`가 큰 쪽이다.
    복호화하지 못한 키는 `failures`에 담고 계속한다. 멈출지는 부르는 쪽이 정한다.
    """
    keys, failures = _decrypted_accounts(legacy.registrations, master_key)

    profiles = []
    for user_id, regs in _by(legacy.registrations, "discord_user_id"):
        regs = _latest_first(regs)
        with_key = [r for r in regs if (r.guild_id, user_id) in keys]
        accounts = {keys[r.guild_id, user_id] for r in with_key}
        profiles.append(
            {
                "discord_user_id": user_id,
                "api_key_encrypted": _first(r.api_key_encrypted for r in with_key),
                "key_registered_at": None,  # 언제 등록한 키인지 모른다
                "key_invalid_at": None,
                "key_merge_notice": len(accounts) > 1,
                "representative_ocid": _first(r.representative_ocid for r in regs),
            }
        )

    characters = []
    for (user_id, ocid), chars in _by(legacy.characters, "discord_user_id", "ocid"):
        chars = _latest_first(chars)
        characters.append(
            {
                "discord_user_id": user_id,
                "ocid": ocid,
                "maple_nickname": chars[0].maple_nickname,
                "level": _first(c.level for c in chars),
                "world": _first(c.world for c in chars),
                "pinned": True,
                "excluded": False,
                "created_at": min(c.created_at for c in chars),
            }
        )

    schedulers = []
    for user_id, subs in _by(legacy.schedulers, "discord_user_id"):
        latest = _latest_first(subs)[0]
        schedulers.append(
            {
                "discord_user_id": user_id,
                "hour": latest.hour,
                "excluded_categories": latest.excluded_categories,
                "enabled": True,  # 기존 테이블은 행이 있으면 켜진 것이다
            }
        )

    users_with_key = {user_id for _, user_id in keys}
    return MergedAccounts(
        user_profile=profiles,
        user_character=characters,
        user_notification=[
            {"discord_user_id": user_id, "kind": kind}
            for user_id, kind in sorted(
                {(n.discord_user_id, n.kind) for n in legacy.notifications}
            )
            if kind != "exp"
        ],
        user_scheduler_subscription=schedulers,
        guild_welcome=[
            {
                "guild_id": m.guild_id,
                "discord_user_id": m.discord_user_id,
                "welcomed_at": m.created_at,
            }
            for m in sorted(legacy.members)
        ],
        failures=failures,
        users_with_key=users_with_key,
        members_without_key={m.discord_user_id for m in legacy.members}
        - users_with_key,
    )


def _decrypted_accounts(
    registrations: Iterable[RegistrationRow], master_key: str | None
) -> tuple[Mapping[tuple[int, int], str], list[tuple[int, int]]]:
    """((서버, 유저) → 계정 식별자, 복호화하지 못한 (서버, 유저) 목록).

    암호문은 같은 키라도 매번 달라, 복호화한 키의 식별자로 비교한다.
    """
    with_key = sorted(
        (r.guild_id, r.discord_user_id, r.api_key_encrypted)
        for r in registrations
        if r.api_key_encrypted is not None
    )
    if not with_key:
        return {}, []
    if not master_key:
        raise AccountMergeError(
            "저장된 키가 있는데 FERNET_MASTER_KEY가 없어 비교할 수 없다"
        )
    cipher = KeyCipher(master_key)
    accounts, failures = {}, []
    for guild_id, user_id, encrypted in with_key:
        try:
            accounts[guild_id, user_id] = cipher.account_key(cipher.decrypt(encrypted))
        except InvalidToken:
            failures.append((guild_id, user_id))
    return accounts, failures


def _by(rows: Iterable[Any], *fields: str) -> list[tuple[Any, list[Any]]]:
    """필드 값이 같은 행끼리 묶어 그 값 순서로. 필드가 여럿이면 값은 튜플이다."""
    groups: dict[Any, list[Any]] = defaultdict(list)
    for row in rows:
        values = tuple(getattr(row, f) for f in fields)
        groups[values if len(fields) > 1 else values[0]].append(row)
    return sorted(groups.items(), key=lambda item: item[0])


def _latest_first(rows: Iterable[Any]) -> list[Any]:
    return sorted(rows, key=lambda r: (r.updated_at, r.guild_id), reverse=True)


def _first(values: Iterable[Any]) -> Any:
    """비어 있지 않은 첫 값. 없으면 None."""
    return next((v for v in values if v not in (None, "")), None)
