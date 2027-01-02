"""새 친구 환영의 기록을 실제 Postgres 에서 (#175) — 함께 눌러도, 돌아와도, 키를 지워도 그날은 한 번이다."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from maple_mate.compare import commands as compare
from maple_mate.news import service
from maple_mate.onboarding import start
from maple_mate.registration import service as registration

from ..news_helpers import news_in
from .helpers import bot, fetch, insert
from .test_accounts import (
    CIPHER,
    add_characters,
    add_profile,
    join,
    owners,
    register_key,
)

pytestmark = pytest.mark.db

GUILD, OTHER_GUILD = 1, 2
ME, FRIEND = 101, 102
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def test_only_the_first_of_many_is_new(user_db):
    async def go(sf):
        calls = [service.welcome(sf, GUILD, ME) for _ in range(5)]
        pairs = [service.mark_first_pair(sf, 2**64 - 1) for _ in range(5)]
        return await asyncio.gather(*calls), await asyncio.gather(*pairs)

    welcomed, marked = bot(user_db, go)
    assert sum(welcomed) == sum(marked) == 1
    assert bot(user_db, lambda sf: service.welcome(sf, OTHER_GUILD, ME))
    assert bot(user_db, lambda sf: service.welcome(sf, GUILD, FRIEND))
    [(name,)] = fetch(user_db, "SELECT category FROM notice_state")
    assert name == f"first-pair:{2**64 - 1}"


class Discord:
    def __init__(self) -> None:
        self.sent: list[str] = []

    def get_channel(self, channel_id):
        async def send(**message):
            self.sent += [title for title, _ in news_in(message)]

        return SimpleNamespace(id=channel_id, send=send)


class Click:
    """본인만 보는 동의 화면의 `참여하기`."""

    def __init__(self, sf, discord, user_id, at) -> None:
        self.answered = False
        self.created_at = at
        self.data = {"custom_id": start.JOIN_ID}
        self.extras: dict = {}
        self.guild_id = GUILD
        name = f"별명{user_id}"
        self.guild = SimpleNamespace(
            id=GUILD,
            chunked=True,
            get_member=lambda uid: SimpleNamespace(display_name=f"별명{uid}"),
        )
        self.user = SimpleNamespace(id=user_id, display_name=name)
        self.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=True))
        discord.deps = SimpleNamespace(
            session_factory=sf,
            nexon=None,
            cipher=CIPHER,
            config=SimpleNamespace(
                card_motion=True,
                game_achievements=True,
                share_links="0",
                share_notice=False,
                luck_backfill=False,
            ),
        )
        self.client = discord
        self.response = SimpleNamespace(
            is_done=lambda: self.answered, edit_message=self.edit_original_response
        )

    async def edit_original_response(self, **kwargs) -> None:
        self.answered = True


@pytest.fixture
def press(user_db, monkeypatch):
    """유저마다 한 번씩 함께 누르고 채널에 온 제목을 준다."""

    async def fill_compare(deps, interaction):
        """비교 화면은 다른 테스트가 본다."""

    monkeypatch.setattr(compare, "fill_compare", fill_compare)
    channel = {"guild_id": GUILD, "channel_id": GUILD, "news_alert": True}
    insert(user_db, "channel_settings", [channel])

    def go(*users, at=NOW) -> list[str]:
        discord = Discord()

        async def work(sf):
            clicks = [Click(sf, discord, user, at) for user in users]
            await asyncio.gather(*map(start.handle_component, clicks))

        bot(user_db, work)
        return discord.sent

    return go


def test_a_person_is_welcomed_once_a_day_even_if_the_key_is_deleted(user_db, press):
    hello = [f"별명{ME} 님이 참여했어요"]
    register_key(user_db, ME, "key")
    assert press(ME, ME, ME) == hello  # 두 번 눌러도, 봇이 둘이어도
    assert press(ME) == []
    bot(user_db, lambda sf: service.leave(sf, GUILD, ME))
    assert press(ME) == []
    fetch(user_db, "UPDATE user_profile SET key_invalid_at = now() RETURNING 1")
    register_key(user_db, ME, "key")  # 무효가 된 키를 다시 넣었다
    assert press(ME) == []

    def start_over():
        bot(user_db, lambda sf: registration.delete_user(sf, CIPHER, ME))
        assert ME not in owners(user_db, "guild_welcome")
        register_key(user_db, ME, "key")

    for hours in (0, 1, 23):  # 키를 지우고 다시 참여해도 그날은 다시 환영하지 않는다
        start_over()
        assert press(ME, at=NOW + timedelta(hours=hours)) == []
    register_key(user_db, FRIEND, "other")
    assert press(FRIEND) == [f"별명{FRIEND} 님이 참여했어요"]  # 간격은 사람마다
    start_over()
    assert press(ME, at=NOW + timedelta(hours=25)) == hello


def test_a_member_from_before_is_not_new(user_db, press):
    """이관이 참여자를 환영한 사람으로 넣는 것은 `test_account_migration.py` 가 본다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"o{user}")
    join(user_db, (GUILD, ME))
    insert(user_db, "guild_welcome", [{"guild_id": GUILD, "discord_user_id": ME}])
    assert press(ME) == []
    bot(user_db, lambda sf: service.leave(sf, GUILD, ME))
    assert press(ME) == []
