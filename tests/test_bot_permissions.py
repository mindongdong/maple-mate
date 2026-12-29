"""봇이 요청하는 인텐트와 초대 링크의 권한 — 쓰는 것만 남긴다."""

from __future__ import annotations

import re
from pathlib import Path

import discord
import pytest

from maple_mate.bot.core import MapleMateBot
from maple_mate.news.commands import _SEND_PERMISSIONS
from maple_mate.settings.server import SEND_PERMISSIONS

ROOT = Path(__file__).resolve().parents[1]


def test_bot_asks_only_for_the_intents_it_uses():
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    assert bot.intents == discord.Intents(guilds=True, members=True)


@pytest.mark.parametrize("path", ["site/lib/site.ts", "docs/website-deploy-runbook.md"])
def test_invite_link_asks_only_for_the_permissions_we_check(path):
    text = (ROOT / path).read_text(encoding="utf-8")
    links = re.findall(r"https://discord\.com/oauth2/authorize\?[^'`]+", text)
    (link,) = (link for link in links if "scope=bot" in link)
    value = re.search(r"&permissions=(\d+)", link)
    assert value, link
    checked = dict.fromkeys(["send_messages", *_SEND_PERMISSIONS], True)
    assert discord.Permissions(int(value[1])) == discord.Permissions(**checked)
    assert set(SEND_PERMISSIONS) == set(checked)
