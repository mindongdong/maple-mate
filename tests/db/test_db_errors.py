"""DB 오류의 글에 저장하려던 값이 남지 않는다. 오류는 로그에 그대로 찍힌다."""

from __future__ import annotations

import logging
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from maple_mate.database.core import _hide_values
from maple_mate.registration.models import UserCharacter, UserProfile

from .helpers import bot

pytestmark = pytest.mark.db

SECRET = "gAAAAAfake0cipher0text"


@pytest.mark.parametrize(
    ("row", "said"),
    [
        (UserProfile(discord_user_id=1, api_key_encrypted=3), "DataError"),
        (UserCharacter(discord_user_id=1, ocid=SECRET), "maple_nickname"),
        (UserCharacter(discord_user_id=SECRET, ocid="a"), "DataError"),
    ],
    ids=["틀린 형", "빈 칸", "틀린 형의 값"],
)
def test_values_stay_out_of_the_log(user_db, caplog, row, said):
    async def go(sf):
        try:
            async with sf() as session:
                session.add(row)
                await session.commit()
        except sa.exc.DBAPIError:
            logging.getLogger("maple_mate").exception("저장 실패")

    bot(user_db, go)
    assert said in caplog.text and SECRET not in caplog.text


def test_an_error_without_words_stays_itself():
    """글이 빈 오류를 고치다가 다른 오류를 내지 않는다."""
    original = RuntimeError("DB")
    original.__cause__ = ValueError()
    context = SimpleNamespace(original_exception=original, sqlalchemy_exception=None)
    _hide_values(context)
    assert original.args == ("ValueError: ",)


def test_a_duplicate_says_only_which_rule(user_db, caplog):
    async def go(sf):
        try:
            for _ in range(2):
                async with sf() as session:
                    row = {"discord_user_id": 987654321}
                    await session.execute(sa.insert(UserProfile).values(row))
                    await session.commit()
        except sa.exc.IntegrityError as exc:
            assert exc.orig.sqlstate == "23505"
            logging.getLogger("maple_mate").exception("저장 실패")

    bot(user_db, go)
    assert "user_profile_pkey" in caplog.text and "987654321" not in caplog.text
