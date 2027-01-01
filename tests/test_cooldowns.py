"""버튼의 쿨다운 + 트리 에러 핸들러 단위테스트 (스케일 튜닝 3-3, D3).

시간은 interaction.created_at 으로 주입(쿨다운이 created_at.timestamp() 를 현재 시각으로 쓴다).
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from maple_mate.bot import cooldowns, texts
from maple_mate.bot.core import MapleMateBot, on_app_command_error
from maple_mate.bot.tokens import COLOR

# 0 epoch 은 discord.py Cooldown 의 `current or time.time()` 폴백에 걸린다 → 0 아닌 기준점.
_BASE = 1_000_000.0


def _interaction(guild_id: int = 1, user_id: int = 10, at: float = 0.0):
    return SimpleNamespace(
        created_at=datetime.fromtimestamp(_BASE + at, tz=timezone.utc),
        guild_id=guild_id,
        user=SimpleNamespace(id=user_id),
    )


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    # deps 는 setup 클로저에 잡히기만 하므로 더미면 충분. 게이트웨이 미접속.
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    return bot


# ── 버튼의 쿨다운 ────────────────────────────────────────────────────


def test_component_cooldown_is_once_per_user_by_default():
    cooldown = cooldowns.ComponentCooldown(5.0)
    assert cooldown.retry_after(_interaction()) is None
    assert cooldown.retry_after(_interaction(at=2)) == pytest.approx(3)
    assert cooldown.retry_after(_interaction(user_id=11, at=2)) is None
    assert cooldown.retry_after(_interaction(guild_id=2, at=2)) is None
    assert cooldown.retry_after(_interaction(at=5.1)) is None
    cooldown.reset(_interaction(at=5.2))
    assert cooldown.retry_after(_interaction(at=5.2)) is None


def test_component_cooldown_counts_a_whole_server():
    cooldown = cooldowns.ComponentCooldown(60.0, 3, cooldowns.per_guild)
    for user_id in (1, 2, 3):
        assert cooldown.retry_after(_interaction(user_id=user_id)) is None
    assert cooldown.retry_after(_interaction(user_id=4, at=1)) == pytest.approx(59)
    assert cooldown.retry_after(_interaction(guild_id=2, user_id=4, at=1)) is None


def test_component_cooldown_counts_one_person_across_servers():
    cooldown = cooldowns.ComponentCooldown(20.0, 2, cooldowns.per_person)
    for guild_id in (1, None):
        assert cooldown.retry_after(_interaction(guild_id=guild_id)) is None
    assert cooldown.retry_after(_interaction(guild_id=3, at=1)) == pytest.approx(19)
    assert cooldown.retry_after(_interaction(guild_id=3, user_id=11, at=1)) is None


def test_finished_waits_do_not_pile_up(monkeypatch):
    monkeypatch.setattr(cooldowns, "BUCKETS_KEPT", 3)
    cooldown = cooldowns.ComponentCooldown(5.0)
    for user_id in range(3):
        cooldown.retry_after(_interaction(user_id=user_id, at=user_id * 2))
    assert cooldown.retry_after(_interaction(user_id=9, at=6)) is None
    assert {user_id for _, user_id in cooldown._buckets} == {1, 2, 9}  # 0 은 지났다
    assert cooldown.retry_after(_interaction(user_id=1, at=6)) == pytest.approx(1)


def test_people_in_the_bot_dm_do_not_share_a_limit():
    """봇 DM 에는 서버가 없다. 한 칸에 모으면 서로 모르는 사람끼리 막는다."""
    cooldown = cooldowns.ComponentCooldown(60.0, 1, cooldowns.per_guild)
    for user_id in (1, 2):
        dm = _interaction(guild_id=None, user_id=user_id)
        assert cooldown.retry_after(dm) is None


def test_a_held_press_does_not_use_the_share_of_the_server():
    mine = cooldowns.ComponentCooldown(5.0)
    server = cooldowns.ComponentCooldown(60.0, 2, cooldowns.per_guild)
    waits = [cooldowns.first_wait(_interaction(), mine, server) for _ in range(9)]
    assert waits[0] is None and None not in waits[1:]
    assert cooldowns.first_wait(_interaction(user_id=11), mine, server) is None


def test_wait_message_counts_down_by_itself():
    """남은 시간은 디스코드 상대 시각(<t:…:R>) — 화면에서 저절로 줄어든다(ADR-0026)."""
    before = time.time()
    embed = cooldowns.cooldown_embed(11.2)
    [ready_at] = re.findall(r"<t:(\d+):R>", embed.description)
    # 불러오는 중 화면(PRODUCT.md) — 메이트 이모지와 회색 줄, 제목 없이 한 줄
    assert embed.description == f"⏳ 잠시 뒤에 다시 눌러 주세요 (<t:{ready_at}:R>)"
    assert embed.title is None and embed.color.to_rgb() == COLOR["neutral"]
    assert before + 11.2 <= int(ready_at) <= time.time() + 11.2 + 1


# ── 트리 에러 핸들러 ─────────────────────────────────────────────────


class _Response:
    def __init__(self):
        self.sent: list[dict] = []

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _error_interaction():
    return SimpleNamespace(response=_Response(), command=None)


async def test_other_errors_do_not_message_user(caplog):
    interaction = _error_interaction()
    error = app_commands.AppCommandError("boom")
    with caplog.at_level("ERROR"):
        await on_app_command_error(interaction, error)
    assert not interaction.response.sent
    assert any("슬래시 커맨드 오류" in r.message for r in caplog.records)


@pytest.mark.parametrize(
    "data",
    [
        {"name": "스펙", "options": []},
        {"name": "경험치알림", "options": [{"type": 1, "name": "켜기", "options": []}]},
    ],
)
async def test_removed_command_is_answered_privately(bot, data):
    """디스코드에 남은 옛 명령을 실행해도 '응답하지 않음'으로 끝나지 않는다(#129, #124)."""
    interaction = _error_interaction()
    interaction.data = data
    with pytest.raises(app_commands.CommandNotFound) as exc:
        await bot.tree._call(interaction)
    interaction.type = discord.InteractionType.application_command
    await on_app_command_error(interaction, exc.value)
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True
    assert sent["embed"].description == texts.OLD_COMMAND
