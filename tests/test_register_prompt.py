"""등록 버튼과 입력창 단위테스트 (ADR-0026).

게이트웨이 없이: 버튼 콜백·입력창 제출을 가짜 Interaction 으로 직접 호출한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import httpx
import pytest
from cryptography.fernet import Fernet

from maple_mate.bot import cooldowns
from maple_mate.bot.core import MapleMateBot
from maple_mate.database.core import make_engine, make_session_factory
from maple_mate.nexon.client import NexonClient
from maple_mate.registration import commands as reg_commands
from maple_mate.registration import prompt
from maple_mate.security.crypto import KeyCipher

_BASE = 1_000_000.0  # 0 epoch 은 Cooldown 의 time.time() 폴백에 걸린다(test_cooldowns 와 동일)


class _Response:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.modals: list = []

    def is_done(self) -> bool:
        return False

    async def defer(self, **kwargs) -> None:
        self.sent.append(kwargs)

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)

    async def send_modal(self, modal) -> None:
        self.modals.append(modal)


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _interaction(user_id: int = 10, at: float = 0.0):
    return SimpleNamespace(
        created_at=datetime.fromtimestamp(_BASE + at, tz=timezone.utc),
        guild_id=1,
        user=SimpleNamespace(id=user_id),
        client=SimpleNamespace(deps="DEPS"),
        response=_Response(),
        followup=_Followup(),
    )


def _labels(view) -> list[str]:
    return [child.label for child in view.children]


@pytest.fixture(autouse=True)
def fresh_cooldown(monkeypatch):
    monkeypatch.setattr(
        prompt, "_SUBMIT_COOLDOWN", cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)
    )


# ── 문구 → 버튼 ───────────────────────────────────────────────────────────


def test_nickname_guidance_gets_both_buttons():
    kwargs = prompt.with_register_prompt("`/캐릭터등록` 먼저 해주세요.")
    assert _labels(kwargs["view"]) == ["닉네임으로 등록", "API 키로 한 번에"]
    assert [c.custom_id for c in kwargs["view"].children] == [
        prompt.NICKNAME_BUTTON_ID,
        prompt.KEY_BUTTON_ID,
    ]


def test_prompt_view_expires_so_it_does_not_pile_up_in_the_bot():
    """timeout 없는 뷰는 메시지마다 봇에 영구히 남는다 — 클릭은 on_interaction 이 받으니 만료해도 된다."""
    view = prompt.with_register_prompt("`/캐릭터등록` 먼저 해주세요.")["view"]
    assert view.timeout is not None and view.timeout <= 900


def test_key_guidance_gets_key_button_only():
    kwargs = prompt.with_register_prompt("`/키등록`으로 키를 추가해 주세요.")
    assert _labels(kwargs["view"]) == ["API 키 등록"]


def test_other_text_gets_nothing():
    assert prompt.with_register_prompt("잠시 후 다시 시도해 주세요.") == {}
    assert prompt.with_register_prompt("`/대표지정`으로 바꿀 수 있어요.") == {}


async def test_send_register_prompt_is_ephemeral_and_skips_other_text():
    interaction = _interaction()
    await prompt.send_register_prompt(interaction, "등록자 12명 중 랜덤 10명")
    assert not interaction.followup.sent
    await prompt.send_register_prompt(interaction, "`/키등록` 부터 해주세요!")
    [sent] = interaction.followup.sent
    assert sent["ephemeral"] is True
    assert _labels(sent["view"]) == ["API 키 등록"]


# ── 버튼 → 입력창 → 기존 핸들러 ──────────────────────────────────────────


async def test_button_clicks_open_matching_modal():
    interaction = _interaction()
    for custom_id in (prompt.NICKNAME_BUTTON_ID, prompt.KEY_BUTTON_ID, "other:button"):
        interaction.data = {"custom_id": custom_id, "component_type": 2}
        await prompt.handle_component(interaction)
    nickname_modal, key_modal = interaction.response.modals  # 남의 버튼은 무시
    assert isinstance(nickname_modal, prompt.NicknameModal)
    assert isinstance(key_modal, prompt.KeyModal)


async def test_bot_routes_component_clicks_without_any_view():
    """뷰가 없어도 클릭이 입력창으로 이어진다. 봇이 있는 곳에서는 새 화면이 받는다(test_old_buttons)."""
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    interaction = _interaction()
    interaction.is_user_integration = lambda: True
    interaction.is_guild_integration = lambda: False
    interaction.type = discord.InteractionType.component
    interaction.data = {"custom_id": prompt.KEY_BUTTON_ID, "component_type": 2}
    await bot.on_interaction(interaction)
    [modal] = interaction.response.modals
    assert isinstance(modal, prompt.KeyModal)

    command = _interaction()
    command.type = discord.InteractionType.application_command
    command.data = {"custom_id": prompt.KEY_BUTTON_ID}
    await bot.on_interaction(command)
    assert not command.response.modals


async def test_nickname_submit_calls_register_handler(monkeypatch):
    calls: list[tuple] = []

    async def fake_register(deps, interaction, nickname):
        calls.append((deps, nickname))

    monkeypatch.setattr(reg_commands, "handle_character_register", fake_register)
    modal = prompt.NicknameModal()
    modal.nickname._value = "도적동민"
    await modal.on_submit(_interaction())
    assert calls == [("DEPS", "도적동민")]


async def test_key_submit_calls_key_handler(monkeypatch):
    calls: list[tuple] = []

    async def fake_register(deps, interaction, api_key):
        calls.append((deps, api_key))

    monkeypatch.setattr(reg_commands, "handle_key_register", fake_register)
    modal = prompt.KeyModal()
    modal.api_key._value = "test_key"
    await modal.on_submit(_interaction())
    assert calls == [("DEPS", "test_key")]


async def test_key_command_takes_no_option_and_opens_the_modal():
    """슬래시 옵션에 넣은 값은 입력하는 동안 화면에 그대로 남는다 — 키는 입력창으로만 받는다."""
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    command = bot.tree.get_command("키등록")
    assert command.parameters == []
    interaction = _interaction()
    await command.callback(interaction)
    [modal] = interaction.response.modals
    assert isinstance(modal, prompt.KeyModal)
    assert modal.timeout is not None


_FAKE_KEY = "live_fake0key0for0tests"


def _nexon_down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(f"boom {_FAKE_KEY}")


def _nexon_answers(status: int, code: str):
    def handler(request: httpx.Request) -> httpx.Response:
        error = {"name": code, "message": f"bad key {_FAKE_KEY}"}
        return httpx.Response(status, json={"error": error})

    return handler


@pytest.mark.parametrize(
    ("key", "nexon", "answer"),
    [
        (f"{_FAKE_KEY} x", _nexon_down, "무효"),  # 모양이 틀린 키
        (_FAKE_KEY, _nexon_answers(400, "OPENAPI00005"), "무효"),
        (_FAKE_KEY, _nexon_answers(500, "OPENAPI00001"), "잠시 후"),
        (_FAKE_KEY, _nexon_down, "잠시 후"),
        (_FAKE_KEY, lambda request: httpx.Response(200, json={}), None),  # DB 오류
    ],
)
async def test_failed_key_registration_never_shows_the_key(caplog, key, nexon, answer):
    caplog.set_level(logging.DEBUG)
    engine = make_engine("postgresql://u:fake0db0password@127.0.0.1:1/db")
    client = NexonClient(
        "app", personal_throttle=0, retry_wait=0, transport=httpx.MockTransport(nexon)
    )
    interaction = _interaction()
    interaction.client.deps = SimpleNamespace(
        nexon=client,
        cipher=KeyCipher(Fernet.generate_key()),
        session_factory=make_session_factory(engine),
    )
    modal = prompt.KeyModal()
    modal.api_key._value = key
    try:
        await modal.on_submit(interaction)
    except OSError as exc:
        assert answer is None
        await modal.on_error(interaction, exc)  # discord.py 가 하는 대로 로그에 남긴다
    finally:
        await client.aclose()

    replies = interaction.response.sent + interaction.followup.sent
    assert replies and all(reply["ephemeral"] is True for reply in replies)
    if answer is not None:
        assert answer in interaction.followup.sent[-1]["embed"].description
    shown = "".join(str(r["embed"].to_dict()) for r in replies if "embed" in r)
    for secret in (_FAKE_KEY, "fake0db0password"):
        assert secret not in shown
        assert secret not in caplog.text


async def test_repeated_submit_is_rejected_by_cooldown(monkeypatch):
    calls: list[str] = []

    async def fake_register(deps, interaction, nickname):
        calls.append(nickname)

    monkeypatch.setattr(reg_commands, "handle_character_register", fake_register)
    modal = prompt.NicknameModal()
    modal.nickname._value = "도적동민"

    await modal.on_submit(_interaction(at=0.0))
    blocked = _interaction(at=1.0)
    await modal.on_submit(blocked)
    assert calls == ["도적동민"]  # 두 번째는 넥슨 콜 없이 거부
    [sent] = blocked.response.sent
    assert sent["ephemeral"] is True
    assert "<t:" in sent["embed"].description

    await modal.on_submit(_interaction(at=cooldowns.SETTINGS_PER + 0.1))  # 경과 후 정상
    await modal.on_submit(_interaction(user_id=11, at=cooldowns.SETTINGS_PER + 0.2))
    assert len(calls) == 3  # 다른 유저는 독립 버킷


async def test_self_missing_among_specified_targets_gets_private_prompt():
    """본인을 대상으로 넣었는데 미등록이면(내 스펙 버튼·나와 비교) 본인에게만 등록 버튼(ADR-0028)."""

    def outcome(uid: int, error: str | None):
        return SimpleNamespace(target=SimpleNamespace(discord_user_id=uid), error=error)

    unregistered = "이 서버에 등록되지 않았어요. `/캐릭터등록` 먼저 해주세요."
    interaction = _interaction(user_id=10)
    await prompt.prompt_self_if_missing(interaction, [outcome(20, unregistered)])
    assert not interaction.followup.sent  # 남의 미등록은 안내하지 않는다

    await prompt.prompt_self_if_missing(
        interaction, [outcome(20, unregistered), outcome(10, unregistered)]
    )
    [sent] = interaction.followup.sent
    assert sent["ephemeral"] is True
    assert _labels(sent["view"]) == ["닉네임으로 등록", "API 키로 한 번에"]
