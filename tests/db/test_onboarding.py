"""시작하기를 실제 Postgres 에서 — 키 등록부터 두 서버의 참여까지 (#106)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet
from discord.app_commands import AppCommandContext

from maple_mate.bot import texts
from maple_mate.compare import commands as compare
from maple_mate.compare.people import Standing
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.onboarding import start
from maple_mate.registration import service
from maple_mate.registration.auto_sync import sync_characters
from maple_mate.scheduler import home as scheduler
from maple_mate.security.crypto import KeyCipher

from .helpers import bot, fetch, insert, on_db

pytestmark = pytest.mark.db

CIPHER = KeyCipher(Fernet.generate_key())
ME, FRIEND = 101, 102
GUILD, OTHER_GUILD = 1, 2


class Nexon:
    """키는 모두 맞다고 하고, 정해 둔 계정 목록을 준다. 그림은 주지 않는다."""

    def __init__(self, count: int = 12) -> None:
        self.verified = self.listed = 0
        self.down = False
        self.on_list = None  # 목록을 주기 직전에 부른다
        self.characters = [
            {
                "ocid": f"o{i:02}",
                "character_name": f"캐릭{i:02}",
                "world_name": "스카니아",
                "character_level": 200 + i,
            }
            for i in range(count)
        ]

    async def verify_personal_key(self, key):
        self.verified += 1
        return True

    async def character_list(self, key):
        self.listed += 1
        if self.on_list:
            await self.on_list()
        if self.down:
            raise NexonAPIError(
                "x", "x", http_status=500, error_class=ErrorClass.NEXON_API
            )
        return self.characters

    async def scheduler_character_state(self, key, ocid):
        flags = {"registration_flag": "true", "type": "contents"}
        item = {"content_name": "몬스터파크", "now_count": 0, "max_count": 1}
        return {"character_name": ocid, "daily_contents": [item | flags]}

    async def character_basic(self, ocid, **kwargs):
        raise NexonAPIError("x", "x", http_status=500, error_class=ErrorClass.NEXON_API)


class Click:
    def __init__(self, sf, nexon, custom_id="", guild_id=GUILD, user_id=ME) -> None:
        self.shown: list[dict] = []
        self.data = {"custom_id": custom_id}
        self.extras: dict = {}
        self.guild_id = guild_id
        self.user = SimpleNamespace(id=user_id)
        self.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=True))
        self.created_at = SimpleNamespace(timestamp=lambda: 1_000_000.0)
        deps = SimpleNamespace(
            session_factory=sf,
            nexon=nexon,
            cipher=CIPHER,
            config=SimpleNamespace(
                card_motion=True,
                game_achievements=True,
                share_links="0",
                share_notice=False,
                luck_backfill=False,
            ),
        )
        friend = SimpleNamespace(mutual_guilds=["서버"])
        self.client = SimpleNamespace(deps=deps, get_user={user_id: friend}.get)
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.shown), edit_message=self.edit_original_response
        )

    async def edit_original_response(self, **kwargs) -> None:
        self.shown.append(kwargs)

    @property
    def buttons(self) -> list[str]:
        return [b.custom_id for b in self.shown[-1]["view"].children if b.custom_id]


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    start._OPEN_COOLDOWN._buckets.clear()
    start._SUBMIT_COOLDOWN._buckets.clear()

    async def fill_compare(deps, interaction):  # 비교 화면은 다른 테스트가 본다
        interaction.shown.append({"embed": "비교"})

    monkeypatch.setattr(compare, "fill_compare", fill_compare)


async def _sync(sf, nexon, user_id=ME) -> bool:
    return await sync_characters(
        nexon=nexon, cipher=CIPHER, session_factory=sf, discord_user_id=user_id
    )


async def _register(sf, nexon, user_id=ME) -> None:
    result = await service.register_key(
        nexon=nexon,
        cipher=CIPHER,
        session_factory=sf,
        discord_user_id=user_id,
        api_key="live_fake",
    )
    assert result.ok


def _dialog(sf, nexon, **kwargs) -> Click:
    click = Click(sf, nexon, start.SUBMIT_ID, **kwargs)
    box = {"type": 4, "value": "live_fake"}
    click.data["components"] = [{"type": 18, "component": box}]
    return click


async def _submit(sf, nexon) -> Click:
    click = _dialog(sf, nexon)
    await start.handle_component(click)
    return click


async def _submit_in_dm(sf, nexon) -> Click:
    click = _dialog(sf, nexon, guild_id=None)
    click.context = AppCommandContext(dm_channel=True, private_channel=False)

    async def send_message(*, ephemeral, **kwargs) -> None:
        assert ephemeral is False
        click.shown.append(kwargs)

    click.response.send_message = send_message
    await start.handle_component(click)
    return click


def _characters(url: str) -> dict[str, tuple]:
    rows = fetch(
        url,
        "SELECT ocid, maple_nickname, level, pinned, excluded FROM user_character",
    )
    return {ocid: tuple(rest) for ocid, *rest in rows}


def test_one_key_then_only_consent_in_the_next_server(user_db):
    nexon = Nexon()

    async def go(sf):
        async def press(custom_id, guild_id):
            click = Click(sf, nexon, custom_id, guild_id)
            await start.handle_component(click)
            return click

        assert (await press(start.OPEN_ID, GUILD)).buttons == [
            start.KEY_ID,
            start.SETTINGS_ID,
        ]
        submitted = await _submit(sf, nexon)
        assert submitted.buttons == [start.JOIN_ID, start.LATER_ID, start.SETTINGS_ID]
        assert (nexon.verified, nexon.listed) == (1, 1)
        await press(start.JOIN_ID, GUILD)

        second = await press(start.OPEN_ID, OTHER_GUILD)
        assert second.buttons == [start.JOIN_ID, start.LATER_ID, start.SETTINGS_ID]
        assert (nexon.verified, nexon.listed) == (1, 1)  # 키도 목록도 다시 묻지 않는다
        await press(start.JOIN_ID, OTHER_GUILD)
        await press(start.JOIN_ID, OTHER_GUILD)  # 두 번 눌러도 같다
        assert await start.stage_of(second.client.deps, second) is Standing.READY

    bot(user_db, go)
    members = fetch(
        user_db,
        "SELECT guild_id, discord_user_id, enhance_news, destroy_news"
        " FROM news_member ORDER BY guild_id",
    )
    assert members == [(GUILD, ME, True, True), (OTHER_GUILD, ME, True, True)]
    assert fetch(user_db, "SELECT count(*) FROM user_profile") == [(1,)]
    assert sorted(_characters(user_db)) == [f"o{i:02}" for i in range(2, 12)]


def test_a_key_in_the_bot_dm_opens_the_scheduler_without_joining(user_db):
    """닉네임만 등록했던 사람. 있던 캐릭터는 남고, 계정의 캐릭터가 더해진다 (#185)."""
    insert(user_db, "user_profile", [{"discord_user_id": ME}])
    saved = [("o00", "캐릭00", 100), ("other", "다른계정", 290)]
    names = ("discord_user_id", "ocid", "maple_nickname", "level", "pinned", "excluded")
    rows = [dict(zip(names, (ME, *row, True, False), strict=True)) for row in saved]
    insert(user_db, "user_character", rows)

    async def go(sf):
        deps = SimpleNamespace(session_factory=sf)
        before = await scheduler.home(deps, ME)
        assert before.embed.title == texts.SCHEDULER_START_TITLE
        return await _submit_in_dm(sf, Nexon(count=3))

    submitted = bot(user_db, go)
    home = submitted.shown[-1]
    assert home["content"] == "캐릭터 4개를 가져왔어요" and home["attachments"]
    assert submitted.buttons == [
        scheduler.CHARACTER_ID,
        scheduler.ALERT_ID,
        scheduler.REFRESH_ID,
        scheduler.SETTINGS_ID,
        "mm:plan:new",
    ]
    assert sorted(_characters(user_db)) == ["o00", "o01", "o02", "other"]
    kept = "SELECT count(*) FROM user_profile WHERE api_key_encrypted IS NOT NULL"
    assert fetch(user_db, kept) == [(1,)]
    assert fetch(user_db, "SELECT count(*) FROM news_member") == [(0,)]


def test_an_account_without_characters_only_keeps_the_key(user_db):
    nexon = Nexon(count=0)
    submitted = bot(user_db, lambda sf: _submit(sf, nexon))
    assert submitted.buttons == [start.OPEN_ID, start.KEY_ID]
    kept = "SELECT count(*) FROM user_profile WHERE api_key_encrypted IS NOT NULL"
    assert fetch(user_db, kept) == [(1,)]
    assert _characters(user_db) == {}
    assert fetch(user_db, "SELECT count(*) FROM news_member") == [(0,)]


def test_saved_characters_keep_their_marks(user_db):
    """직접 고른 캐릭터와 뺀 캐릭터는 값만 바뀐다. 지우거나 되살리지 않는다."""
    nexon = Nexon()
    bot(user_db, lambda sf: _register(sf, nexon))
    on_db(
        user_db,
        lambda conn: conn.exec_driver_sql(
            "INSERT INTO user_character"
            " (discord_user_id, ocid, maple_nickname, level, pinned, excluded) VALUES"
            f" ({ME}, 'o00', '옛이름', 100, true, false),"
            f" ({ME}, 'o11', '뺀캐릭', 100, false, true),"
            f" ({ME}, 'other', '다른계정', 290, true, false),"
            f" ({ME}, 'o10', '캐릭10', 250, false, false)"
        ),
    )
    nexon.characters[10]["character_level"] = None
    assert bot(user_db, lambda sf: _sync(sf, nexon))
    saved = _characters(user_db)
    assert saved["o00"] == ("캐릭00", 200, True, False)
    assert saved["o11"] == ("캐릭11", 211, False, True)
    assert saved["other"] == ("다른계정", 290, True, False)
    assert saved["o10"] == ("캐릭10", 250, False, False)  # 못 읽은 레벨은 그대로
    assert saved["o09"] == ("캐릭09", 209, False, False)


def test_nothing_changes_when_the_list_fails(user_db):
    nexon = Nexon()
    bot(user_db, lambda sf: _register(sf, nexon))
    nexon.down = True
    assert not bot(user_db, lambda sf: _sync(sf, nexon))
    assert _characters(user_db) == {}


def test_a_key_deleted_meanwhile_brings_nothing_back(user_db):
    nexon = Nexon()

    async def go(sf):
        await _register(sf, nexon)
        nexon.on_list = lambda: service.delete_user(sf, CIPHER, ME)
        return await _sync(sf, nexon)

    assert not bot(user_db, go)
    assert _characters(user_db) == {}
    assert fetch(user_db, "SELECT count(*) FROM user_profile") == [(0,)]


def test_another_user_is_not_touched(user_db):
    nexon = Nexon(count=2)

    async def go(sf):
        for user_id in (ME, FRIEND):
            await _register(sf, nexon, user_id)
            assert await _sync(sf, nexon, user_id)
        nexon.characters[0]["character_name"] = "새이름"
        assert await _sync(sf, nexon)

    bot(user_db, go)
    names = fetch(
        user_db,
        "SELECT discord_user_id, maple_nickname FROM user_character"
        " WHERE ocid = 'o00' ORDER BY 1",
    )
    assert names == [(ME, "새이름"), (FRIEND, "캐릭00")]
