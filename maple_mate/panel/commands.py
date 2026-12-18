"""채널 고정 패널 + 유저 우클릭 메뉴 (ADR-0028) — 명령을 입력하지 않고 조회한다.

둘 다 새 로직이 없는 진입점이다. 기존 명령 핸들러(`handle_spec` 등)를 기본값으로 호출하므로
응답·공개 범위·미등록 안내는 슬래시 명령과 같다(비교는 채널 공개, 내 숙제·캐릭터 관리는 본인만).

- `/패널`(서버 관리 권한): 채널에 버튼 메시지를 게시한다. 버튼은 고정 custom_id 이고 클릭은
  봇의 `on_interaction` → `handle_component` 가 받는다(ADR-0026) — 봇이 재시작해도 동작한다.
- 유저 우클릭 메뉴: `스펙 보기`·`나와 비교`·`아이템 보기`. 고른 유저가 곧 대상이다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

import discord
from discord import app_commands

from ..bot import cooldowns, emojis
from ..bot.embeds import make_embed
from ..character.commands import handle_item, handle_spec
from ..dependencies import Deps
from ..history.commands import handle_starforce
from ..history.potential_commands import handle_potential
from ..history.service import DEFAULT_PRESET
from ..leaderboard.commands import handle_leaderboard
from ..registration.commands import handle_character_list
from ..scheduler.commands import handle_scheduler

log = logging.getLogger(__name__)

MENU_ITEM_SLOT = (
    "무기"  # `아이템 보기` 첫 화면 — 다른 부위는 결과의 부위 선택으로 바꾼다
)

_PANEL_TEXT = (
    "버튼을 누르면 바로 조회해요. 명령어를 몰라도 됩니다.\n"
    "비교 결과는 이 채널에 올라오고, 내 숙제와 캐릭터 관리는 나에게만 보여요."
)
_PANEL_POSTED = "패널을 게시했어요. 메시지를 고정해 두면 찾기 쉬워요."
_PANEL_FAILED = "⚠️ 불러오지 못했어요. 잠시 후 다시 시도해 주세요."


@dataclass(frozen=True)
class _Action:
    """패널 버튼 하나 — 모양 + 같은 명령의 슬래시 쿨다운 간격 + 실행할 핸들러."""

    label: str
    style: discord.ButtonStyle
    row: int
    cooldown: cooldowns.ComponentCooldown
    run: Callable[[Deps, discord.Interaction], Awaitable[None]]


def _spec_class() -> cooldowns.ComponentCooldown:
    return cooldowns.ComponentCooldown(cooldowns.SPEC_PER)


def _history_class() -> cooldowns.ComponentCooldown:
    return cooldowns.ComponentCooldown(cooldowns.HISTORY_PER)


_PRIMARY = discord.ButtonStyle.primary
_SECONDARY = discord.ButtonStyle.secondary

# custom_id → 버튼. 순서 = 패널에 놓이는 순서.
_ACTIONS: dict[str, _Action] = {
    "mm:panel:my-spec": _Action(
        "내 스펙", _PRIMARY, 0, _spec_class(), lambda d, i: handle_spec(d, i, [i.user])
    ),
    "mm:panel:random": _Action(
        "랜덤 비교", _PRIMARY, 0, _spec_class(), lambda d, i: handle_spec(d, i, [])
    ),
    "mm:panel:exp": _Action(
        "경험치", _SECONDARY, 0, _spec_class(), lambda d, i: handle_leaderboard(d, i)
    ),
    "mm:panel:starforce": _Action(
        "스타포스",
        _SECONDARY,
        0,
        _history_class(),
        lambda d, i: handle_starforce(d, i, [], DEFAULT_PRESET, None, None),
    ),
    "mm:panel:potential": _Action(
        "잠재",
        _SECONDARY,
        1,
        _history_class(),
        lambda d, i: handle_potential(d, i, [], DEFAULT_PRESET, None, None),
    ),
    "mm:panel:homework": _Action(
        "내 숙제", _SECONDARY, 1, _spec_class(), lambda d, i: handle_scheduler(d, i)
    ),
    "mm:panel:manage": _Action(
        "내 캐릭터 관리",
        _SECONDARY,
        1,
        _spec_class(),
        lambda d, i: handle_character_list(d, i),
    ),
}


def build_panel_embed() -> discord.Embed:
    return make_embed("메이트 패널", f"{emojis.get('hello')} {_PANEL_TEXT}")


def build_panel_view() -> discord.ui.View:
    """패널 버튼 뷰 — 콜백 없는 고정 custom_id 버튼(클릭은 `handle_component` 가 처리)."""
    view = discord.ui.View(timeout=None)
    for custom_id, action in _ACTIONS.items():
        view.add_item(
            discord.ui.Button(
                label=action.label,
                style=action.style,
                row=action.row,
                custom_id=custom_id,
            )
        )
    return view


async def handle_component(interaction: discord.Interaction) -> None:
    """패널 버튼 클릭이면 그 명령을 기본값으로 실행한다(그 외 컴포넌트는 무시)."""
    action = _ACTIONS.get((interaction.data or {}).get("custom_id", ""))
    if action is None:
        return
    retry_after = action.cooldown.retry_after(interaction)
    if retry_after is not None:
        await interaction.response.send_message(
            embed=cooldowns.cooldown_embed(retry_after), ephemeral=True
        )
        return
    # 불러오는 동안 누른 사람에게만 로딩 이모지를 보여 주고, 끝나면 지운다(ADR-0029).
    # 먼저 응답해 두면 핸들러의 defer 는 건너뛰고 결과는 followup 으로 따로 올라온다.
    await interaction.response.send_message(
        f"{emojis.get('loading')} **{action.label}** 불러오는 중…", ephemeral=True
    )
    try:
        await action.run(interaction.client.deps, interaction)  # type: ignore[attr-defined]
    except Exception:
        log.exception("패널 버튼 실행 실패 (%s)", action.label)
        await _close_loading(interaction, error=_PANEL_FAILED)
        return
    await _close_loading(interaction)


async def _close_loading(
    interaction: discord.Interaction, *, error: str | None = None
) -> None:
    """로딩 문구 정리 — 정상이면 지우고, 실패면 그 자리에 실패 안내를 남긴다."""
    try:
        if error is None:
            await interaction.delete_original_response()
        else:
            await interaction.edit_original_response(content=error)
    except discord.HTTPException:
        pass  # 이미 지워졌거나 토큰 만료 — 로딩 문구만 남는다


def setup(bot: discord.Client) -> None:
    """`/패널` 과 유저 우클릭 메뉴 3종을 트리에 등록. bot.deps(Deps) 를 사용한다."""
    deps: Deps = bot.deps  # type: ignore[attr-defined]

    @bot.tree.command(  # type: ignore[attr-defined]
        name="패널",
        description="이 채널에 버튼으로 바로 조회하는 메이트 패널을 게시합니다 (서버 관리 권한).",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @app_commands.default_permissions(manage_guild=True)
    @cooldowns.settings_cooldown()
    async def panel_command(interaction: discord.Interaction) -> None:
        await interaction.response.send_message(
            embed=build_panel_embed(), view=build_panel_view()
        )
        await interaction.followup.send(_PANEL_POSTED, ephemeral=True)

    @bot.tree.context_menu(name="스펙 보기")  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @cooldowns.spec_cooldown()
    async def spec_menu(interaction: discord.Interaction, member: discord.Member):
        await handle_spec(deps, interaction, [member])

    @bot.tree.context_menu(name="나와 비교")  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @cooldowns.spec_cooldown()
    async def versus_menu(interaction: discord.Interaction, member: discord.Member):
        members = [interaction.user]
        if member.id != interaction.user.id:
            members.append(member)
        await handle_spec(deps, interaction, members)

    @bot.tree.context_menu(name="아이템 보기")  # type: ignore[attr-defined]
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @cooldowns.spec_cooldown()
    async def item_menu(interaction: discord.Interaction, member: discord.Member):
        await handle_item(deps, interaction, MENU_ITEM_SLOT, [member])
