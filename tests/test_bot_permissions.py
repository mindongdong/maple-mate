"""봇이 요청하는 인텐트와 초대 링크의 권한 — 쓰는 것만 남긴다."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import discord
import pytest

from maple_mate.bot.core import MapleMateBot
from maple_mate.notification.dm import invite_button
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
    checked = dict.fromkeys(SEND_PERMISSIONS, True)
    assert discord.Permissions(int(value[1])) == discord.Permissions(**checked)


def test_the_invite_button_is_the_link_of_the_site():
    """오지 않는 알림 안내의 `서버에 초대하기` (#283)."""
    site = (ROOT / "site/lib/site.ts").read_text(encoding="utf-8")
    [link] = re.findall(r"'(https://discord\.com/oauth2/authorize\?[^']+)'", site)
    button = invite_button(SimpleNamespace(application_id=1234))
    ours, theirs = (parse_qs(urlsplit(url).query) for url in (button.url, link))
    assert ours == {**theirs, "client_id": ["1234"]}
    checked = discord.Permissions(**dict.fromkeys(SEND_PERMISSIONS, True))
    assert int(ours["permissions"][0]) == checked.value
