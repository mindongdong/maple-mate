"""채널 고정 패널 + 유저 우클릭 메뉴 단위테스트 (ADR-0028).

게이트웨이 없이: 봇을 오프라인 생성해 트리에 등록된 실제 명령·메뉴 콜백과 버튼 라우팅을
가짜 Interaction 으로 직접 호출한다. 실제 조회 핸들러는 페이크로 바꿔 배선만 검증한다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import cooldowns
from maple_mate.bot.core import MapleMateBot
from maple_mate.history.service import DEFAULT_PRESET
from maple_mate.panel import commands as panel

_BASE = 1_000_000.0  # 0 epoch 은 Cooldown 의 time.time() 폴백에 걸린다(test_cooldowns 와 동일)
_HANDLERS = (
    "handle_spec",
    "handle_leaderboard",
    "handle_starforce",
    "handle_potential",
    "handle_character_list",
)


class _Response:
    def __init__(self) -> None:
        self.sent: list[dict] = []

    async def send_message(self, *args, **kwargs) -> None:
        self.sent.append({"content": args[0] if args else None, **kwargs})


class _Followup:
    def __init__(self) -> None:
        self.sent: list[tuple] = []

    async def send(self, *args, **kwargs) -> None:
        self.sent.append((args, kwargs))


def _interaction(custom_id: str | None = None, user_id: int = 10, at: float = 0.0):
    closed: list = []  # 로딩 문구 정리 기록: "deleted" 또는 교체된 문구

    async def delete_original_response() -> None:
        closed.append("deleted")

    async def edit_original_response(**kwargs) -> None:
        closed.append(kwargs["content"])

    return SimpleNamespace(
        closed=closed,
        delete_original_response=delete_original_response,
        edit_original_response=edit_original_response,
        type=discord.InteractionType.component,
        data={"custom_id": custom_id} if custom_id else {},
        created_at=datetime.fromtimestamp(_BASE + at, tz=timezone.utc),
        guild_id=1,
        user=SimpleNamespace(id=user_id, display_name=f"유저{user_id}"),
        client=SimpleNamespace(deps="DEPS"),
        response=_Response(),
        followup=_Followup(),
    )


@pytest.fixture
def calls(monkeypatch) -> list[tuple]:
    """조회 핸들러들을 기록용 페이크로 바꾼다. 기록 = (핸들러 이름, deps 뒤 인자들)."""
    recorded: list[tuple] = []

    def fake(name):
        async def handler(deps, interaction, *args, **kwargs):
            recorded.append((name, deps, args))

        return handler

    for name in _HANDLERS:
        monkeypatch.setattr(panel, name, fake(name))
    for action in panel._ACTIONS.values():  # 테스트마다 쿨다운 버킷 비우기
        if action.cooldown is not None:
            action.cooldown._buckets.clear()
    return recorded


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    bot = MapleMateBot(deps="DEPS", dev_guild_id=None)
    bot._register_commands()
    return bot


# ── 패널 모양 ────────────────────────────────────────────────────────────────


def test_panel_view_buttons_have_fixed_ids_in_two_rows():
    view = panel.build_panel_view()
    assert view.timeout is None
    assert [(b.label, b.row) for b in view.children] == [
        ("내 스펙", 0),
        ("랜덤 비교", 0),
        ("경험치", 0),
        ("스타포스", 0),
        ("잠재", 1),
        ("내 숙제", 1),
        ("내 캐릭터 관리", 1),
    ]
    assert [b.custom_id for b in view.children] == list(panel._ACTIONS)
    assert all(b.custom_id.startswith("mm:panel:") for b in view.children)


# ── 버튼 → 기존 핸들러(기본값) ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("custom_id", "handler", "args"),
    [
        ("mm:panel:random", "handle_spec", ([],)),
        ("mm:panel:exp", "handle_leaderboard", ()),
        ("mm:panel:starforce", "handle_starforce", ([], DEFAULT_PRESET, None, None)),
        ("mm:panel:potential", "handle_potential", ([], DEFAULT_PRESET, None, None)),
        ("mm:panel:manage", "handle_character_list", ()),
    ],
)
async def test_button_runs_command_with_defaults(calls, custom_id, handler, args):
    await panel.handle_component(_interaction(custom_id))
    assert calls == [(handler, "DEPS", args)]


async def test_my_spec_targets_the_clicker(calls):
    interaction = _interaction("mm:panel:my-spec")
    await panel.handle_component(interaction)
    assert calls == [("handle_spec", "DEPS", ([interaction.user],))]


async def test_homework_button_opens_the_scheduler_in_dm(calls, monkeypatch):
    """없어진 화면은 가장 가까운 새 화면으로 잇는다. 답과 간격은 `mm:sch:open` 과 같은 처리가 맡는다."""
    opened: list = []

    async def handle_open(interaction) -> None:
        opened.append(interaction)

    monkeypatch.setattr(panel, "handle_open", handle_open)
    interaction = _interaction("mm:panel:homework")
    await panel.handle_component(interaction)
    assert opened == [interaction]
    assert not interaction.response.sent and not interaction.closed


async def test_button_shows_private_loading_note_then_removes_it(calls):
    """누른 사람에게만 로딩 이모지 문구를 보여 주고, 조회가 끝나면 지운다(ADR-0029)."""
    interaction = _interaction("mm:panel:random")
    await panel.handle_component(interaction)
    [loading] = interaction.response.sent
    assert loading["ephemeral"] is True
    assert (
        loading["content"] == "⏳ **랜덤 비교** 불러오는 중…"
    )  # 미동기화 = 유니코드 대체
    assert interaction.closed == ["deleted"]


async def test_failed_button_turns_loading_note_into_error(calls, monkeypatch):
    async def boom(deps, interaction, *args, **kwargs):
        raise RuntimeError("넥슨 장애")

    monkeypatch.setattr(panel, "handle_leaderboard", boom)
    interaction = _interaction("mm:panel:exp")
    await panel.handle_component(interaction)
    assert interaction.closed == [panel._PANEL_FAILED]  # 지우지 않고 실패 안내로 교체


async def test_unknown_component_is_ignored(calls):
    interaction = _interaction("mm:register:nickname")
    await panel.handle_component(interaction)
    await panel.handle_component(_interaction(None))
    assert calls == [] and not interaction.response.sent


async def test_button_cooldown_is_per_button_and_per_user(calls):
    await panel.handle_component(_interaction("mm:panel:starforce", at=0.0))
    blocked = _interaction("mm:panel:starforce", at=5.0)
    await panel.handle_component(blocked)
    assert len(calls) == 1  # 이력류 30초 — 두 번째는 조회 없음
    [sent] = blocked.response.sent
    assert sent["ephemeral"] is True and "<t:" in sent["embed"].description

    await panel.handle_component(
        _interaction("mm:panel:potential", at=5.0)
    )  # 다른 버튼
    await panel.handle_component(_interaction("mm:panel:starforce", user_id=11, at=5.0))
    await panel.handle_component(
        _interaction("mm:panel:starforce", at=cooldowns.HISTORY_PER + 0.1)
    )
    assert [name for name, *_ in calls] == [
        "handle_starforce",
        "handle_potential",
        "handle_starforce",
        "handle_starforce",
    ]


async def test_bot_routes_panel_clicks_without_any_view(bot, calls):
    """봇이 재시작해 뷰가 없어도 고정 custom_id 클릭이 명령으로 이어진다."""
    await bot.on_interaction(_interaction("mm:panel:exp"))
    assert calls == [("handle_leaderboard", "DEPS", ())]


# ── /패널 ────────────────────────────────────────────────────────────────────


async def test_panel_command_posts_public_panel_and_private_hint(bot):
    command = bot.tree.get_command("패널")
    assert command.default_permissions.manage_guild is True  # 서버 관리 권한자만
    interaction = _interaction()
    await command.callback(interaction)

    [sent] = interaction.response.sent
    assert "ephemeral" not in sent  # 패널은 채널 공개
    assert sent["embed"].title == "메이트 패널"
    assert sent["embed"].description.startswith("🍄 ")  # 인사 이모지(미동기화 = 대체)
    assert len(sent["view"].children) == 7
    [(args, kwargs)] = interaction.followup.sent
    assert kwargs["ephemeral"] is True and "고정" in args[0]


# ── 유저 우클릭 메뉴 ─────────────────────────────────────────────────────────


def _menu(bot: MapleMateBot, name: str):
    menu = bot.tree.get_command(name, type=discord.AppCommandType.user)
    assert menu is not None, f"{name} 메뉴 미등록"
    return menu


async def test_user_menus_target_the_picked_member(bot, calls, monkeypatch):
    async def versus(deps, interaction, member) -> None:
        calls.append(("handle_versus", deps, (interaction, member)))

    monkeypatch.setattr(panel, "handle_versus", versus)
    picked = SimpleNamespace(id=20, display_name="진혁")
    me = _interaction()

    await _menu(bot, "스펙 보기").callback(me, picked)
    await _menu(bot, "나와 비교").callback(me, picked)

    assert calls == [
        ("handle_spec", "DEPS", ([picked],)),
        ("handle_versus", "DEPS", (me, picked)),
    ]


def test_user_menus_carry_spec_cooldown(bot):
    # `나와 비교` 는 `/비교` 처럼 넥슨을 부를 때만 기다린다(compare/limits.py).
    for name, count in (("스펙 보기", 1), ("나와 비교", 0)):
        checks = [c for c in _menu(bot, name).checks if "cooldown" in c.__qualname__]
        assert len(checks) == count, name
