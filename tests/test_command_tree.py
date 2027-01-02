"""디스코드에 올라가는 명령 (#124) — 서버는 `/비교` 와 `/일정`(#413), 봇 DM 은 `/스케줄러` 하나, 우클릭 메뉴는 둘."""

from __future__ import annotations

import re
from pathlib import Path

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot

from .test_texts import _strings
from .test_website_command_drift import OLD_COMMANDS

_PACKAGE = Path(__file__).resolve().parents[1] / "maple_mate"
_SERVER, _BOT_DM, _GROUP_DM = 0, 1, 2  # 디스코드가 쓰는 번호


@pytest.fixture(scope="module")
def uploaded() -> dict[tuple[str, str], dict]:
    """동기화가 디스코드에 올리는 값 그대로. (종류, 이름) → 값."""
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    assert bot.tree._guild_commands == {}  # 한 서버에만 올리는 명령은 없다
    commands = bot.tree.get_commands()
    return {
        (c.to_dict(bot.tree)["type"], c.name): c.to_dict(bot.tree) for c in commands
    }


def test_nothing_else_is_uploaded(uploaded):
    slash = discord.AppCommandType.chat_input.value
    user = discord.AppCommandType.user.value
    assert set(uploaded) == {
        (slash, "비교"),
        (slash, "일정"),
        (slash, "스케줄러"),
        (user, "나와 비교"),
        (user, "메이트 설정"),
    }


def test_each_command_shows_only_in_its_place(uploaded):
    places = {name: command["contexts"] for (_, name), command in uploaded.items()}
    assert places == {
        "비교": [_SERVER],
        "일정": [_SERVER],
        "나와 비교": [_SERVER],
        "메이트 설정": [_SERVER],
        "스케줄러": [_BOT_DM],
    }
    installs = {
        name: command["integration_types"] for (_, name), command in uploaded.items()
    }
    assert installs.pop("스케줄러") == [0, 1]  # 유저 설치로도 쓴다
    assert set(map(tuple, installs.values())) == {(0,)}


def test_no_command_has_an_option(uploaded):
    """닉네임이나 유저를 골라 조회하는 길이 없다."""
    assert [name for (_, name), c in uploaded.items() if c.get("options")] == []


def test_no_text_points_to_a_removed_command():
    gone = re.compile(rf"/(?:{'|'.join([*OLD_COMMANDS, '비틱'])})(?![가-힣])")
    assert gone.search("`/스펙`") and not gone.search(texts.OLD_COMMAND)
    found = {}
    for path in _PACKAGE.rglob("*.py"):
        if "alembic" not in path.parts:
            strings = _strings(path.read_text(encoding="utf-8"))
            if hits := [text for text in strings if gone.search(text)]:
                found[path.name] = hits
    assert found == {}
