"""봇이 없는 서버(유저 설치) 판별 (ADR-0019, ADR-0035). 명령이 보이는 곳은 test_command_tree 가 본다."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maple_mate.bot.scope import in_uninvited_guild


@pytest.mark.parametrize(
    ("guild_id", "user_install", "guild_install", "uninvited"),
    [
        (1, False, True, False),
        (1, True, True, False),
        (1, True, False, True),
        (None, True, False, False),
        (None, False, False, False),  # 서버만 공유한 사람의 DM
    ],
)
def test_uninvited_guild(guild_id, user_install, guild_install, uninvited):
    interaction = SimpleNamespace(
        guild_id=guild_id,
        is_user_integration=lambda: user_install,
        is_guild_integration=lambda: guild_install,
    )
    assert in_uninvited_guild(interaction) is uninvited


def test_fake_without_integration_methods_is_a_guild_install():
    assert in_uninvited_guild(SimpleNamespace(guild_id=1)) is False
