"""`/비교` 버튼의 custom_id (#112, ADR-0034)."""

from __future__ import annotations

import pytest

from maple_mate.compare import ids
from maple_mate.registration.realm import Realm


@pytest.mark.parametrize(
    ("custom_id", "field", "world"),
    [
        ("mm:compare:power:main", "power", Realm.MAIN),
        ("mm:compare:level:chal", "level", Realm.CHALLENGERS),
        ("mm:compare:luck:-", "luck", None),
    ],
)
def test_compare_id_round_trip(custom_id, field, world):
    assert ids.compare_id(field, world) == custom_id
    assert ids.split(custom_id) == ("compare", custom_id.split(":")[2:])
    assert ids.read_spot(custom_id.split(":")[2:]) == (field, world)


@pytest.mark.parametrize(
    "values",
    [
        [],
        ["power"],
        ["union", "main"],
        ["power", "스카니아"],
        ["power", "main", "123456789012345678"],
        ["POWER", "main"],
    ],
)
def test_unknown_values_are_refused(values):
    assert ids.read_spot(values) is None


def test_other_buttons_are_not_ours():
    assert ids.split("mm:news:join") == ("news", ["join"])
    assert ids.split("") is None
    assert ids.split("panel") is None


@pytest.mark.parametrize(
    "custom_id",
    [
        "mm:compare:power:main",
        "mm:rank:luck:-:2",
        "mm:graph:main:7:2",
        "mm:pair:level:chal:1.2",
        "mm:item:compare:power:main:1.2.3.4:hat",
        "mm:info:compare:power:main:1.2.3.4:hat",
        "mm:gear:main:2:s22:abcdef:t81oxs",
        "mm:brag:main:hat",
    ],
)
def test_retry_opens_the_same_screen_with_another_id(custom_id):
    retry = ids.retry_id(custom_id)
    assert retry == custom_id.replace("mm:", "mm:retry:", 1)
    assert ids.split(retry) == ids.split(custom_id)
    assert ids.retry_id(retry) == retry


def test_retry_of_a_turned_detail_opens_the_first_friend():
    made = ids.info_id("compare", "power", Realm.MAIN, (1, 2, 3), "hat", 2)
    assert made == "mm:info:compare:power:main:1.2.3:hat:2"
    assert ids.retry_id(made) == "mm:retry:info:compare:power:main:1.2.3:hat"
    assert ids.is_retry(ids.retry_id(made)) and not ids.is_retry(made)


@pytest.mark.parametrize("custom_id", ["mm:start:join", "mm:invite"])
def test_retry_of_other_buttons_is_the_button_itself(custom_id):
    assert ids.retry_id(custom_id) == custom_id


def test_user_ids_are_packed():
    users = [2**64 - 1, 1, 1234567890123456789, 987654321098765432]
    packed = ids.pack_users(users)
    assert len(packed) <= 55
    assert ids.unpack_users(packed) == users


@pytest.mark.parametrize("text", ["", "a b", "1.2.3.4.5", "한글", "-1", "z" * 14, "1."])
def test_broken_user_ids_are_refused(text):
    assert ids.unpack_users(text) is None
