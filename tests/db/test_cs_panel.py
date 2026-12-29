"""문의 안내의 자리 (#161) — 재시작해도 같은 메시지를 고치고 새로 올리지 않는지 실제 Postgres 에서."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from maple_mate.cs import intake

from ..cs_helpers import CONFIG, config
from ..test_cs_intake import Channel
from .helpers import bot, fetch

pytestmark = pytest.mark.db


def test_panel_place_survives_a_restart(user_db):
    channel = Channel()
    client = SimpleNamespace(get_partial_messageable=lambda channel_id: channel)

    async def start(sf):
        deps = SimpleNamespace(config=config(), session_factory=sf)
        await intake.post_panel(client, deps)

    bot(user_db, start)
    bot(user_db, start)
    assert len(channel.sent) == 1 and channel.edited == [7001]
    assert fetch(user_db, "SELECT category, last_identifier FROM notice_state") == [
        ("cs:panel", f"{CONFIG.channel_id}:7001")
    ]
