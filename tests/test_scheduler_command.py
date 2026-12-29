"""`/스케줄러알림` 핸들러 단위테스트 — 구독 가드 (작업지시서 #5). `/스케줄러` 는 test_scheduler_open.

가짜 Interaction 으로 핸들러를 직접 호출하고, service DB 함수는 monkeypatch
(test_guide·test_leaderboard_commands 패턴). 실제 발송은 라이브 1회 확인.
"""

from __future__ import annotations

from types import SimpleNamespace

from discord import app_commands

from maple_mate.scheduler import commands
from maple_mate.scheduler.category_filter import (
    BUCKET_BOSS,
    BUCKET_DAILY,
    BUCKET_GUILD,
    BUCKET_WEEKLY,
)
from maple_mate.scheduler.service import Subscription


def _off() -> app_commands.Choice[str]:
    return app_commands.Choice(name="끄기", value="off")


class _Response:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self._done = False

    def is_done(self) -> bool:
        return self._done

    async def defer(self, **kwargs) -> None:
        self._done = True

    async def send_message(self, **kwargs) -> None:
        self.sent.append(kwargs)


class _Followup:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send(self, **kwargs) -> None:
        self.sent.append(kwargs)


def _interaction(guild_id: int | None = 1, user_id: int = 10):
    return SimpleNamespace(
        guild_id=guild_id,
        channel_id=100,
        user=SimpleNamespace(id=user_id),
        response=_Response(),
        followup=_Followup(),
    )


def _deps():
    return SimpleNamespace(
        session_factory=object(), nexon=SimpleNamespace(), cipher=SimpleNamespace()
    )


# ── /스케줄러알림 켜기: fail fast 가드 + 시각 저장 ───────────────────────────


async def test_reminder_on_rejects_without_key_or_character(monkeypatch):
    set_calls: list = []

    async def resolve_self_characters(sf, u):
        return None, [], "개인 키 미등록이라 알림을 켤 수 없어요."

    async def set_subscription(sf, **kwargs):
        set_calls.append(kwargs)

    monkeypatch.setattr(
        commands.service, "resolve_self_characters", resolve_self_characters
    )
    monkeypatch.setattr(commands.service, "set_subscription", set_subscription)
    interaction = _interaction()
    await commands.handle_reminder_on(_deps(), interaction, 21)
    [sent] = interaction.response.sent
    assert "개인 키 미등록" in sent["embed"].description
    assert set_calls == []  # 가드 실패 → 구독 안 함(fail fast)


async def test_reminder_on_stores_hour(monkeypatch):
    set_calls: list = []

    async def resolve_self_characters(sf, u):
        return "enc", [("ocid1", "캐릭A")], None

    async def get_subscription(sf, u):
        return None  # 신규 구독 → baseline 빈 제외

    async def set_subscription(sf, **kwargs):
        set_calls.append(kwargs)

    monkeypatch.setattr(
        commands.service, "resolve_self_characters", resolve_self_characters
    )
    monkeypatch.setattr(commands.service, "get_subscription", get_subscription)
    monkeypatch.setattr(commands.service, "set_subscription", set_subscription)
    interaction = _interaction()
    await commands.handle_reminder_on(_deps(), interaction, 9)
    [kwargs] = set_calls
    assert kwargs["discord_user_id"] == 10  # 서버와 상관없이 유저에 하나
    assert kwargs["hour"] == 9
    assert kwargs["excluded"] == frozenset()  # 카테고리 미지정 → 전부 표시
    [sent] = interaction.response.sent
    assert "09:00" in sent["embed"].description


async def test_reminder_on_rejects_invalid_hour(monkeypatch):
    set_calls: list = []

    async def resolve_self_characters(sf, u):  # 도달하면 안 됨
        set_calls.append("resolve")
        return "enc", [("ocid1", "캐릭A")], None

    async def set_subscription(sf, **kwargs):
        set_calls.append("set")

    monkeypatch.setattr(
        commands.service, "resolve_self_characters", resolve_self_characters
    )
    monkeypatch.setattr(commands.service, "set_subscription", set_subscription)
    interaction = _interaction()
    await commands.handle_reminder_on(_deps(), interaction, 25)
    [sent] = interaction.response.sent
    assert "0" in sent["embed"].description and "23" in sent["embed"].description
    assert set_calls == []  # 범위 밖 → 해석·구독 모두 안 함


# ── /스케줄러알림 끄기 ───────────────────────────────────────────────────────


async def test_reminder_off_existing(monkeypatch):
    async def clear_subscription(sf, **kwargs):
        return True

    monkeypatch.setattr(commands.service, "clear_subscription", clear_subscription)
    interaction = _interaction()
    await commands.handle_reminder_off(_deps(), interaction)
    [sent] = interaction.response.sent
    assert "껐어요" in sent["embed"].description


async def test_reminder_off_when_not_subscribed(monkeypatch):
    async def clear_subscription(sf, **kwargs):
        return False

    monkeypatch.setattr(commands.service, "clear_subscription", clear_subscription)
    interaction = _interaction()
    await commands.handle_reminder_off(_deps(), interaction)
    [sent] = interaction.response.sent
    assert "없어요" in sent["embed"].description


# ── 카테고리 필터(ADR-0014) ──────────────────────────────────────────────────


async def test_reminder_on_merges_with_stored_excluded(monkeypatch):
    set_calls: list = []

    async def resolve_self_characters(sf, u):
        return "enc", [("ocid1", "캐릭A")], None

    async def get_subscription(sf, u):
        return Subscription(10, 21, frozenset({BUCKET_GUILD}))

    async def set_subscription(sf, **kwargs):
        set_calls.append(kwargs)

    monkeypatch.setattr(
        commands.service, "resolve_self_characters", resolve_self_characters
    )
    monkeypatch.setattr(commands.service, "get_subscription", get_subscription)
    monkeypatch.setattr(commands.service, "set_subscription", set_subscription)
    interaction = _interaction()
    # 기존 {길드} + 이번에 보스 끄기 → {길드, 보스}(시각 21 유지, 미지정 묶음 보존)
    await commands.handle_reminder_on(_deps(), interaction, 21, boss=_off())
    [kwargs] = set_calls
    assert kwargs["excluded"] == frozenset({BUCKET_GUILD, BUCKET_BOSS})
    [sent] = interaction.response.sent
    assert "숨김" in sent["embed"].description  # 확인 메시지에 필터 요약


async def test_reminder_on_rejects_merged_all_off(monkeypatch):
    set_calls: list = []

    async def resolve_self_characters(sf, u):
        return "enc", [("ocid1", "캐릭A")], None

    async def get_subscription(sf, u):
        return Subscription(
            10, 21, frozenset({BUCKET_DAILY, BUCKET_WEEKLY, BUCKET_BOSS})
        )

    async def set_subscription(sf, **kwargs):
        set_calls.append(kwargs)

    monkeypatch.setattr(
        commands.service, "resolve_self_characters", resolve_self_characters
    )
    monkeypatch.setattr(commands.service, "get_subscription", get_subscription)
    monkeypatch.setattr(commands.service, "set_subscription", set_subscription)
    interaction = _interaction()
    # 기존 {일일,주간,보스} + 길드 끄기 → 4묶음 전부 → 거부(저장 안 함)
    await commands.handle_reminder_on(_deps(), interaction, 21, guild=_off())
    [sent] = interaction.response.sent
    assert "최소 하나" in sent["embed"].description
    assert set_calls == []
