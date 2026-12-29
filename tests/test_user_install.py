"""유저 설치와 봇 DM 단위테스트 — 봇이 없는 서버 판별 + 데코레이터 배선 + DM 동작 (ADR-0019·0035).

봇 트리 전 명령의 allowed_installs·allowed_contexts 분류(개방/미개방 — G0 게이트로 알림 3종은
미개방 유지, §7)와, DM 이 서버와 같은 유저 데이터를 쓰는 배선을 검증한다. DB·넥슨은 monkeypatch.
가짜 Interaction 은 test_mychar_commands 의 _Response/_Followup 패턴 + 통합 판별 스텁.
"""

from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.scope import in_uninvited_guild
from maple_mate.notification import toggle
from maple_mate.notification.target import TARGET_CHANNEL
from maple_mate.notification.toggle import AlertSpec, handle_toggle
from maple_mate.registration import commands as reg_commands
from maple_mate.registration import service as reg_service
from maple_mate.scheduler import commands as sched_commands
from maple_mate.scheduler import service as sched_service

# ── 가짜 상호작용 (test_mychar_commands 패턴 + 통합 판별 스텁) ────────────────


class _Response:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.deferred = False
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)
        self._done = True

    async def defer(self, *, ephemeral: bool = False, thinking: bool = False) -> None:
        self.deferred = True
        self._done = True


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _interaction(
    guild_id: int | None = 1,
    user_id: int = 10,
    *,
    user_install: bool = False,
    guild_install: bool | None = None,
) -> SimpleNamespace:
    """guild_install 미지정 시 길드 컨텍스트면 길드 설치로 간주(실디스코드 기본 상황)."""
    if guild_install is None:
        guild_install = guild_id is not None
    return SimpleNamespace(
        guild_id=guild_id,
        channel_id=99,
        user=SimpleNamespace(id=user_id),
        response=_Response(),
        followup=_Followup(),
        is_user_integration=lambda: user_install,
        is_guild_integration=lambda: guild_install,
    )


def _deps() -> SimpleNamespace:
    async def character_basic(ocid):
        return {"character_level": 280, "world_name": "스카니아"}

    nexon = SimpleNamespace(character_basic=character_basic)
    return SimpleNamespace(session_factory=object(), nexon=nexon, cipher=object())


# ── 봇이 없는 서버 판별 ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("where", "uninvited"),
    [
        ({"guild_id": 1}, False),
        ({"guild_id": 1, "user_install": True, "guild_install": True}, False),
        ({"guild_id": 1, "user_install": True, "guild_install": False}, True),
        ({"guild_id": None, "user_install": True}, False),
        ({"guild_id": None, "user_install": False}, False),  # 서버만 공유한 사람의 DM
    ],
)
def test_uninvited_guild(where, uninvited):
    assert in_uninvited_guild(_interaction(**where)) is uninvited


def test_fake_without_integration_methods_is_a_guild_install():
    assert in_uninvited_guild(SimpleNamespace(guild_id=1)) is False


# ── 데코레이터 배선 분류 (§3-2 — 기본값 드리프트 방지) ───────────────────────

# G0 통과 시 GATED → OPEN 으로 플립(allowed_installs users=False→True 한 줄씩, §7).
OPEN_COMMANDS = {
    "가이드",
    "캐릭터등록",
    "키등록",
    "대표지정",
    "캐릭터목록",
    "내캐릭터",
    "스케줄러",
}
GATED_COMMANDS = {"스케줄러알림", "공지알림", "썬데이알림"}
CLOSED_COMMANDS = {
    "스펙",
    "아이템",
    "유니온",
    "스타포스",
    "잠재",
    "경험치",
    "소식알림",
    "소식설정",
    "비교",
    "패널",
}


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    return bot


def test_all_tree_commands_classified(bot):
    names = {
        cmd.name
        for cmd in bot.tree.get_commands(type=discord.AppCommandType.chat_input)
    }
    assert names == OPEN_COMMANDS | GATED_COMMANDS | CLOSED_COMMANDS


def test_user_menus_are_guild_only(bot):
    """유저 우클릭 메뉴(ADR-0028)는 서버 등록자 비교라 길드 설치·길드 컨텍스트 전용."""
    menus = bot.tree.get_commands(type=discord.AppCommandType.user)
    assert {m.name for m in menus} == {"스펙 보기", "나와 비교", "아이템 보기"}
    for menu in menus:
        assert menu.allowed_installs.user is False, menu.name
        assert menu.allowed_installs.guild is True, menu.name
        assert menu.allowed_contexts.dm_channel is False, menu.name
        assert menu.allowed_contexts.private_channel is False, menu.name


def test_open_commands_allow_user_install_and_bot_dm(bot):
    for name in OPEN_COMMANDS:
        cmd = bot.tree.get_command(name)
        assert cmd.allowed_installs.user is True, name
        assert cmd.allowed_installs.guild is True, name
        assert cmd.allowed_contexts.dm_channel is True, name
        assert cmd.allowed_contexts.private_channel is False, name  # 그룹 DM 차단


def test_gated_alerts_hidden_from_user_install_but_dm_ready(bot):
    # G0 미판정(§7): 유저 설치 목록에서 숨기되, DM 컨텍스트는 열어 둬 플립 한 줄만 남긴다.
    for name in GATED_COMMANDS:
        cmd = bot.tree.get_command(name)
        assert cmd.allowed_installs.user is False, name
        assert cmd.allowed_installs.guild is True, name
        assert cmd.allowed_contexts.dm_channel is True, name
        assert cmd.allowed_contexts.private_channel is False, name


def test_closed_commands_guild_only(bot):
    for name in CLOSED_COMMANDS:
        cmd = bot.tree.get_command(name)
        assert cmd.allowed_installs.user is False, name
        assert cmd.allowed_installs.guild is True, name
        assert cmd.allowed_contexts.dm_channel is False, name
        assert cmd.allowed_contexts.private_channel is False, name


# ── 봇 DM 은 서버와 같은 유저 데이터를 쓴다 ─────────────────────────────────

# 유저 설치를 한 사람과 서버만 공유한 사람(ADR-0036 결정 3)
_DMS = [
    pytest.param({"guild_id": None, "user_install": True}, id="유저 설치"),
    pytest.param({"guild_id": None, "user_install": False}, id="서버만 공유"),
]


@pytest.mark.parametrize("where", _DMS)
async def test_register_in_dm_is_for_the_user(monkeypatch, where):
    captured: dict = {}

    async def fake_register(*, nexon, session_factory, discord_user_id, nickname):
        captured["register"] = discord_user_id
        return SimpleNamespace(ok=True, nickname=nickname, level=280, ocid="o1")

    async def fake_has_key(session_factory, discord_user_id):
        captured["key"] = discord_user_id
        return True

    monkeypatch.setattr(reg_service, "register_character", fake_register)
    monkeypatch.setattr(reg_service, "has_personal_key", fake_has_key)
    interaction = _interaction(**where)

    await reg_commands.handle_character_register(_deps(), interaction, "닉네임")

    assert captured == {"register": 10, "key": 10}
    [sent] = interaction.followup.sent
    assert sent["file"].filename == "registered.png" and sent["ephemeral"]


@pytest.mark.parametrize("where", _DMS)
async def test_scheduler_in_dm_is_for_the_user(monkeypatch, where):
    captured: list = []

    async def fake_build(deps, user_id):
        captured.append(user_id)
        return [], "개인 키 미등록이라 스케줄러를 볼 수 없어요."

    monkeypatch.setattr(sched_commands, "build_homeworks", fake_build)
    await sched_commands.handle_scheduler(_deps(), _interaction(**where))
    assert captured == [10]


async def test_reminder_on_in_dm_subscribes_the_user(monkeypatch):
    captured: dict = {}

    async def fake_resolve(session_factory, user_id):
        return "key", [("o1", "닉")], None

    async def fake_get(session_factory, user_id):
        return None

    async def fake_set(session_factory, **kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(sched_service, "resolve_self_characters", fake_resolve)
    monkeypatch.setattr(sched_service, "get_subscription", fake_get)
    monkeypatch.setattr(sched_service, "set_subscription", fake_set)
    interaction = _interaction(guild_id=None, user_install=True)

    await sched_commands.handle_reminder_on(_deps(), interaction, 21)

    assert captured == {"discord_user_id": 10, "hour": 21, "excluded": frozenset()}


# ── 알림 토글의 DM 배선 (§3-2 — 채널 대상 거부, 기본값은 개인으로) ───────────


def _alert_spec(set_channel) -> AlertSpec:
    return AlertSpec(
        kind="notice",
        title="공지 알림",
        set_channel=set_channel,
        channel_on="채널 켬",
        channel_off="채널 끔",
        personal_on="개인 켬",
        personal_off="개인 끔",
    )


def _channel_choice() -> SimpleNamespace:
    return SimpleNamespace(value=TARGET_CHANNEL)


def _patch_dm_subs(monkeypatch) -> dict:
    captured: dict = {"sub": [], "unsub": []}

    async def fake_sub(session_factory, user_id, kind):
        captured["sub"].append(user_id)

    async def fake_unsub(session_factory, user_id, kind):
        captured["unsub"].append(user_id)
        return True

    monkeypatch.setattr(toggle.service, "subscribe_dm", fake_sub)
    monkeypatch.setattr(toggle.service, "unsubscribe_dm", fake_unsub)
    return captured


async def test_toggle_dm_explicit_channel_target_rejected(monkeypatch):
    set_calls: list = []

    async def set_channel(sf, **kwargs):
        set_calls.append(kwargs)

    subs = _patch_dm_subs(monkeypatch)
    interaction = _interaction(guild_id=None, user_install=True)

    await handle_toggle(
        _deps(),
        interaction,
        _alert_spec(set_channel),
        enabled=True,
        target=_channel_choice(),
    )

    assert set_calls == [] and subs["sub"] == []
    [sent] = interaction.response.sent
    assert "개인 알림만" in sent["embed"].description


async def test_toggle_dm_default_on_routes_to_personal(monkeypatch):
    # DM 엔 공용 채널이 없다 — 대상 미지정 켜기는 개인 구독으로 라우팅(채널행 생성 금지).
    set_calls: list = []

    async def set_channel(sf, **kwargs):
        set_calls.append(kwargs)

    subs = _patch_dm_subs(monkeypatch)
    interaction = _interaction(guild_id=None, user_install=True)

    await handle_toggle(
        _deps(), interaction, _alert_spec(set_channel), enabled=True, target=None
    )

    assert set_calls == []
    assert subs["sub"] == [10]
    [sent] = interaction.response.sent
    assert "개인 켬" in sent["embed"].description


async def test_toggle_dm_default_off_clears_personal_only(monkeypatch):
    set_calls: list = []

    async def set_channel(sf, **kwargs):
        set_calls.append(kwargs)

    subs = _patch_dm_subs(monkeypatch)
    interaction = _interaction(guild_id=None, user_install=True)

    await handle_toggle(
        _deps(), interaction, _alert_spec(set_channel), enabled=False, target=None
    )

    assert set_calls == []
    assert subs["unsub"] == [10]


async def test_toggle_guild_path_unchanged(monkeypatch):
    # 길드 경로 회귀 0 — 채널 토글이 기존처럼 guild_id 로 저장된다.
    set_calls: list = []

    async def set_channel(sf, **kwargs):
        set_calls.append(kwargs)

    _patch_dm_subs(monkeypatch)
    interaction = _interaction(guild_id=42)

    await handle_toggle(
        _deps(), interaction, _alert_spec(set_channel), enabled=True, target=None
    )

    assert [c["guild_id"] for c in set_calls] == [42]
