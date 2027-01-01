"""사이트의 명령 안내(`site/data/commands.json`)가 봇과 맞는지 본다.

`groups` 와 `menus` 는 지금 쓰는 명령과 우클릭 메뉴, `moved` 는 예전 명령이 간 곳이다.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import discord
import pytest

from maple_mate.bot.core import MapleMateBot

_ROOT = Path(__file__).resolve().parents[1]
_DATA = json.loads((_ROOT / "site/data/commands.json").read_text(encoding="utf-8"))

COMMANDS = [cmd["name"] for group in _DATA["groups"] for cmd in group["commands"]]
MENUS = [menu["name"] for menu in _DATA["menus"]]
OLD_COMMANDS = [name for row in _DATA["moved"] for name in row["commands"]]
OLD_MENUS = [name for row in _DATA["moved"] for name in row.get("menus", [])]


@pytest.fixture(scope="module")
def tree() -> discord.app_commands.CommandTree:
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    return bot.tree


def _names(tree, kind: discord.AppCommandType) -> set[str]:
    return {command.name for command in tree.get_commands(type=kind)}


def test_commands_match_the_bot(tree):
    assert set(COMMANDS) == _names(tree, discord.AppCommandType.chat_input)


def test_menus_match_the_bot(tree):
    assert set(MENUS) == _names(tree, discord.AppCommandType.user)


def test_no_name_is_listed_twice():
    for names in (COMMANDS + OLD_COMMANDS, MENUS + OLD_MENUS):
        assert [name for name, count in Counter(names).items() if count > 1] == []


def test_moved_is_the_table_in_the_product_doc():
    product = (_ROOT / "PRODUCT.md").read_text(encoding="utf-8")
    table = product.split("\n## 기존 명령의 행방\n")[1].split("\n## ")[0]
    old = "\n".join(line.split("|")[1] for line in table.strip().splitlines())
    assert set(OLD_COMMANDS) == set(re.findall(r"/([가-힣]+)", old)) - set(COMMANDS)
    menus = set(re.findall(r"우클릭 ([가-힣 ]+?) *(?:,|$)", old, re.M))
    assert set(OLD_MENUS) == menus - set(MENUS)
