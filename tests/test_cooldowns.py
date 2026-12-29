"""명령군별 쿨다운 + 트리 에러 핸들러 단위테스트 (스케일 튜닝 3-3, D3).

discord 게이트웨이 없이: 봇을 오프라인 생성해 트리에 등록된 실제 명령의 체크를
가짜 Interaction 으로 직접 호출한다. 시간은 interaction.created_at 으로 주입
(discord.py 쿨다운이 created_at.timestamp() 를 현재 시각으로 쓴다).
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

from maple_mate.bot import cooldowns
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


def _check(bot: MapleMateBot, name: str):
    command = bot.tree.get_command(name)
    assert command is not None, f"/{name} 미등록"
    # 비교 명령은 대상 상한 체크(ADR-0021)가 쿨다운 앞에 하나 더 붙는다 — 쿨다운만 골라낸다.
    cooldown_checks = [c for c in command.checks if "cooldown" in c.__qualname__]
    assert len(cooldown_checks) == 1, f"/{name} 쿨다운 체크 1개여야 함"
    return cooldown_checks[0]


# ── 명령군별 부착 + 간격 (D3 표) ──────────────────────────────────────


@pytest.mark.parametrize(
    ("name", "per"),
    [
        ("스펙", 10.0),
        ("유니온", 10.0),
        ("캐릭터등록", 5.0),
        ("키등록", 5.0),
        ("대표지정", 5.0),
    ],
)
async def test_command_group_cooldown_attached(bot, name, per):
    check = _check(bot, name)
    assert await check(_interaction(at=0.0)) is True
    with pytest.raises(app_commands.CommandOnCooldown) as exc:
        await check(_interaction(at=0.0))
    assert exc.value.retry_after == pytest.approx(per, abs=0.01)
    # 경과 후 정상 실행.
    assert await check(_interaction(at=per + 0.1)) is True


@pytest.mark.parametrize("group", ["소식알림", "공지알림", "썬데이알림"])
async def test_alert_group_subcommand_cooldowns(bot, group):
    """통일 알림 그룹(ADR-0017)은 켜기·끄기 서브커맨드마다 설정 쿨다운(5초)을 가진다."""
    g = bot.tree.get_command(group)
    assert g is not None, f"/{group} 미등록"
    for sub in ("켜기", "끄기"):
        cmd = g.get_command(sub)
        assert cmd is not None and len(cmd.checks) == 1, f"/{group} {sub} 쿨다운"
        check = cmd.checks[0]
        assert await check(_interaction(at=0.0)) is True
        with pytest.raises(app_commands.CommandOnCooldown) as exc:
            await check(_interaction(at=0.0))
        assert exc.value.retry_after == pytest.approx(5.0, abs=0.01)


async def test_guide_has_no_cooldown(bot):
    guide = bot.tree.get_command("가이드")
    assert guide is not None
    assert not guide.checks


async def test_cooldown_is_per_user_and_per_guild(bot):
    check = _check(bot, "스펙")
    assert await check(_interaction(guild_id=1, user_id=10, at=100.0)) is True
    # 다른 유저·다른 서버는 독립 버킷 — 즉시 통과.
    assert await check(_interaction(guild_id=1, user_id=11, at=100.0)) is True
    assert await check(_interaction(guild_id=2, user_id=10, at=100.0)) is True


def test_factories_create_independent_buckets():
    # 같은 팩토리로 만든 두 데코레이터는 매핑을 공유하지 않는다(명령 간 쿨다운 격리).
    deco_a, deco_b = cooldowns.history_cooldown(), cooldowns.history_cooldown()
    assert deco_a is not deco_b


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


# ── 트리 에러 핸들러: CommandOnCooldown → ephemeral 안내 ─────────────


class _Response:
    def __init__(self, done: bool = False):
        self._done = done
        self.sent: list[dict] = []

    def is_done(self) -> bool:
        return self._done

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)


class _Followup:
    def __init__(self):
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _error_interaction(done: bool = False):
    return SimpleNamespace(response=_Response(done), followup=_Followup(), command=None)


def _cooldown_error(retry_after: float) -> app_commands.CommandOnCooldown:
    return app_commands.CommandOnCooldown(app_commands.Cooldown(1, 30.0), retry_after)


async def test_cooldown_error_sends_ephemeral_with_live_countdown():
    """남은 시간은 디스코드 상대 시각(<t:…:R>) — 화면에서 저절로 줄어든다(ADR-0026)."""
    interaction = _error_interaction()
    before = time.time()
    await on_app_command_error(interaction, _cooldown_error(11.2))
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True
    embed = sent["embed"]
    [ready_at] = re.findall(r"<t:(\d+):R>", embed.description)
    # 불러오는 중 화면(PRODUCT.md) — 메이트 이모지와 회색 줄, 제목 없이 한 줄
    assert embed.description == f"⏳ 잠시 뒤에 다시 눌러 주세요 (<t:{ready_at}:R>)"
    assert embed.title is None and embed.color.to_rgb() == COLOR["neutral"]
    assert before + 11.2 <= int(ready_at) <= time.time() + 11.2 + 1


async def test_cooldown_error_uses_followup_when_already_responded():
    interaction = _error_interaction(done=True)
    await on_app_command_error(interaction, _cooldown_error(3.0))
    assert not interaction.response.sent
    [sent] = interaction.followup.sent
    assert sent["ephemeral"] is True


async def test_other_errors_do_not_message_user(caplog):
    interaction = _error_interaction()
    error = app_commands.AppCommandError("boom")
    with caplog.at_level("ERROR"):
        await on_app_command_error(interaction, error)
    assert not interaction.response.sent
    assert not interaction.followup.sent
    assert any("슬래시 커맨드 오류" in r.message for r in caplog.records)


async def test_removed_command_is_answered_privately(bot):
    """디스코드에 남은 옛 `/경험치알림` 을 실행해도 '응답하지 않음'으로 끝나지 않는다(#129)."""
    interaction = _error_interaction()
    interaction.data = {
        "name": "경험치알림",
        "options": [{"type": 1, "name": "켜기", "options": []}],
    }
    with pytest.raises(app_commands.CommandNotFound) as exc:
        await bot.tree._call(interaction)
    interaction.type = discord.InteractionType.application_command
    await on_app_command_error(interaction, exc.value)
    [sent] = interaction.response.sent
    assert sent["ephemeral"] is True
    assert "없어졌거나 바뀐 명령" in sent["embed"].description
