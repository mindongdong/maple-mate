"""서버별 등록을 유저 단위로 합치는 규칙 — 이관 계획의 '병합 규칙' (ADR-0035, #105). DB 없음."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet

from maple_mate.registration.account_merge import (
    AccountMergeError,
    CharacterRow,
    LegacyAccounts,
    MemberRow,
    NotificationRow,
    RegistrationRow,
    SchedulerRow,
    merge_accounts,
)
from maple_mate.security.crypto import KeyCipher

MASTER = Fernet.generate_key().decode()
CIPHER = KeyCipher(MASTER)
T0 = datetime(2026, 12, 1, tzinfo=UTC)
USER = 100


def day(n: int) -> datetime:
    return T0 + timedelta(days=n)


def reg(guild, key=None, *, user=USER, rep=None, at=0):
    """key 는 평문. 암호문은 같은 키라도 매번 다르다."""
    return RegistrationRow(guild, user, key and CIPHER.encrypt(key), rep, day(at))


def unreadable(guild, *, user=USER, at=0):
    other = KeyCipher(Fernet.generate_key())
    return RegistrationRow(guild, user, other.encrypt("key"), None, day(at))


def char(
    guild, ocid, *, user=USER, name="닉", level=200, world="스카니아", at=0, born=0
):
    return CharacterRow(guild, user, ocid, name, level, world, day(born), day(at))


def merge(regs=(), chars=(), kinds=(), hours=(), members=()):
    return merge_accounts(LegacyAccounts(regs, chars, kinds, hours, members), MASTER)


def profile(merged, user=USER):
    (row,) = [r for r in merged.user_profile if r["discord_user_id"] == user]
    return row


def key_of(merged, user=USER):
    encrypted = profile(merged, user)["api_key_encrypted"]
    return encrypted and CIPHER.decrypt(encrypted)


# ── 키 ──────────────────────────────────────────────────────────────────────


def test_same_key_in_two_guilds_is_one_account():
    merged = merge([reg(1, "key-one", at=1), reg(2, "key-one", at=2)])
    assert merged.user_profile == [
        {
            "discord_user_id": USER,
            "api_key_encrypted": profile(merged)["api_key_encrypted"],
            "key_registered_at": None,
            "key_invalid_at": None,
            "key_merge_notice": False,
            "representative_ocid": None,
        }
    ]
    assert key_of(merged) == "key-one"


@pytest.mark.parametrize("newest", [1, 2])
def test_different_keys_keep_the_most_recent_and_ask_for_a_notice(newest):
    merged = merge(
        [
            reg(1, "key-one", at=9 if newest == 1 else 0),
            reg(2, "key-two", at=9 if newest == 2 else 0),
        ]
    )
    assert key_of(merged) == {1: "key-one", 2: "key-two"}[newest]
    assert profile(merged)["key_merge_notice"] is True


def test_newer_row_without_a_key_does_not_drop_the_key():
    merged = merge([reg(1, "key-one", at=1), reg(2, at=9)])
    assert key_of(merged) == "key-one"
    assert profile(merged)["key_merge_notice"] is False


def test_user_without_a_key_is_kept():
    merged = merge([reg(1)], [char(1, "o1")])
    assert key_of(merged) is None
    assert merged.users_with_key == set()
    assert len(merged.user_character) == 1


def test_dm_registration_is_one_more_guild():
    merged = merge([reg(0, "key-dm", at=5)], [char(0, "o1")])
    assert key_of(merged) == "key-dm"
    merged = merge([reg(0, "key-dm", at=5), reg(1, "key-one", at=1)])
    assert key_of(merged) == "key-dm"
    assert profile(merged)["key_merge_notice"] is True


def test_two_users_with_the_same_key_stay_apart():
    merged = merge([reg(1, "key-one", user=100), reg(1, "key-one", user=200)])
    assert merged.users_with_key == {100, 200}
    assert not any(row["key_merge_notice"] for row in merged.user_profile)


def test_same_time_picks_the_larger_guild_in_any_row_order():
    rows = [reg(1, "key-one", rep="o1"), reg(2, "key-two", rep="o2")]
    for order in (rows, rows[::-1]):
        merged = merge(order)
        assert key_of(merged) == "key-two"
        assert profile(merged)["representative_ocid"] == "o2"


# ── 복호화 ──────────────────────────────────────────────────────────────────


def test_unreadable_key_is_reported_and_the_good_key_is_used():
    merged = merge([reg(1, "key-one", at=1), unreadable(2, at=9)])
    assert merged.failures == [(2, USER)]
    assert key_of(merged) == "key-one"
    assert profile(merged)["key_merge_notice"] is False


def test_user_with_only_unreadable_keys_becomes_unregistered():
    merged = merge([unreadable(1), unreadable(2)])
    assert merged.failures == [(1, USER), (2, USER)]
    assert key_of(merged) is None


def test_master_key_is_required_only_when_a_key_is_stored():
    empty = LegacyAccounts([reg(1)], [], [], [], [])
    assert len(merge_accounts(empty, None).user_profile) == 1
    keyed = LegacyAccounts([reg(1, "key-one")], [], [], [], [])
    with pytest.raises(AccountMergeError, match="FERNET_MASTER_KEY"):
        merge_accounts(keyed, None)


def test_repr_has_no_keys_or_nicknames():
    legacy = LegacyAccounts(
        [reg(1, "key-one")], [char(1, "o1", name="비밀닉")], [], [], []
    )
    merged = merge_accounts(legacy, MASTER)
    encrypted = profile(merged)["api_key_encrypted"]
    for value in (legacy, merged):
        assert "비밀닉" not in repr(value)
        assert encrypted not in repr(value)


# ── 대표와 캐릭터 ───────────────────────────────────────────────────────────


def test_representative_is_the_most_recent_chosen_one():
    merged = merge([reg(1, rep="o1", at=1), reg(2, rep="o2", at=2), reg(3, at=9)])
    assert profile(merged)["representative_ocid"] == "o2"


def test_characters_are_a_union_with_the_latest_known_values():
    merged = merge(
        [reg(1), reg(2)],
        [
            char(1, "o1", name="옛닉", level=250, world="루나", at=1, born=3),
            char(2, "o1", name="새닉", level=None, world="", at=5, born=4),
            char(2, "o2", name="다른닉"),
        ],
    )
    assert merged.user_character == [
        {
            "discord_user_id": USER,
            "ocid": "o1",
            "maple_nickname": "새닉",
            "level": 250,
            "world": "루나",
            "pinned": True,
            "excluded": False,
            "created_at": day(3),
        },
        {
            "discord_user_id": USER,
            "ocid": "o2",
            "maple_nickname": "다른닉",
            "level": 200,
            "world": "스카니아",
            "pinned": True,
            "excluded": False,
            "created_at": day(0),
        },
    ]


def test_character_with_nothing_known_stays_empty():
    merged = merge([reg(1)], [char(1, "o1", level=None, world=None)])
    assert merged.user_character[0]["level"] is None
    assert merged.user_character[0]["world"] is None


def test_old_and_new_ocid_of_one_character_are_both_kept():
    merged = merge([reg(1), reg(2)], [char(1, "old"), char(2, "new")])
    assert [row["ocid"] for row in merged.user_character] == ["new", "old"]


# ── 알림과 참여 ─────────────────────────────────────────────────────────────


def test_notifications_are_on_if_any_guild_had_them_on():
    merged = merge(
        kinds=[
            NotificationRow(1, USER, "notice"),
            NotificationRow(2, USER, "notice"),
            NotificationRow(2, USER, "sunday"),
            NotificationRow(2, USER, "exp"),
        ]
    )
    # 등록 없이 알림만 켠 사람이다
    assert merged.user_profile == []
    assert merged.user_notification == [
        {"discord_user_id": USER, "kind": "notice"},
        {"discord_user_id": USER, "kind": "sunday"},
    ]


def test_scheduler_uses_the_most_recent_settings():
    merged = merge(
        hours=[
            SchedulerRow(1, USER, 21, "보스", day(1)),
            SchedulerRow(2, USER, 8, None, day(2)),
        ]
    )
    assert merged.user_scheduler_subscription == [
        {
            "discord_user_id": USER,
            "hour": 8,
            "excluded_categories": None,
            "enabled": True,
        }
    ]


def test_current_members_count_as_welcomed():
    merged = merge(members=[MemberRow(2, USER, day(4)), MemberRow(1, USER, day(3))])
    assert merged.guild_welcome == [
        {"guild_id": 1, "discord_user_id": USER, "welcomed_at": day(3)},
        {"guild_id": 2, "discord_user_id": USER, "welcomed_at": day(4)},
    ]
    assert merged.members_without_key == {USER}


def test_members_with_a_key_are_not_counted_as_missing():
    merged = merge([reg(3, "key-one")], members=[MemberRow(1, USER, day(0))])
    assert merged.members_without_key == set()
