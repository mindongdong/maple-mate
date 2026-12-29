"""스케줄러 명령과 버튼 `mm:sch:*` (ADR-0036), 옛 알림 명령(ADR-0017).

- `/스케줄러`: 봇 DM 에서만 보인다. 화면은 `home.py` 가 만들고 일반 메시지로 보낸다.
- `mm:sch:open[:<칸>]`: 새 메시지로 홈이나 설정을 연다. 서버에서 누르면 그 사람의 DM 으로 보낸다.
- `mm:sch:home`·`refresh`·`char`·`alert`: 봇 DM 에서 누른 메시지를 바꾼다. 간격은 새로고침(`refresh`,
  `char:<ocid>`)에만 있고 함께 센다.
- `/스케줄러알림 켜기 [시각] [카테고리]` / `끄기`: per-user DM 구독 토글(결정 2·4).
  켜기는 키·캐릭터 없으면 구독 거부(fail fast, 결정 7a). 발송은 매시 정각 cron(broadcast).
  realm 모드 인자 없음 — 한 구독이 등록 캐릭터 전부(본+챌)를 받는다(ADR-0017).
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress

import discord
from discord import app_commands

from ..bot import cooldowns, status, texts
from ..bot.embeds import make_embed
from ..bot.scope import GUILD_INSTALLS, OPEN_CONTEXTS
from ..dependencies import Deps
from ..registration.prompt import with_register_prompt
from . import detail, home, service
from .category_filter import (
    CATEGORY_ON_OFF,
    is_all_excluded,
    merge_excluded,
    summarize,
)
from .home import ALERT_ID, CHARACTER_ID, HOME_ID, REFRESH_ID, Screen, button
from .service import DEFAULT_HOUR

log = logging.getLogger(__name__)

Draw = Callable[[Deps], Awaitable[Screen]]

OPEN_COMMAND = "스케줄러"
OPEN_ID = "mm:sch:open"
SETTINGS_PREFIX = "mm:me:"
TABS = ("alert", "character", "key")  # 설정의 칸: 알림, 캐릭터, API 키

_REFRESH_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)

_TITLE_REMINDER = "스케줄러 알림"

_MSG_BAD_HOUR = "시각은 **0~23** 사이 정수로 입력해 주세요."
# 4묶음 전부 끄기 가드(ADR-0014 결정 5): 저장 없이 거부.
_MSG_ALL_OFF_REMINDER = (
    "표시할 카테고리를 최소 하나는 남겨야 알림을 켤 수 있어요. (저장하지 않았어요)"
)

# 카테고리 파라미터 rename/choices. 키 = 파라미터명.
_CATEGORY_RENAME = {"daily": "일일", "weekly": "주간", "boss": "보스", "guild": "길드"}
_CATEGORY_CHOICES = {name: CATEGORY_ON_OFF for name in _CATEGORY_RENAME}
_REMINDER_DESCRIBE = {
    "daily": "일일 숙제 표시 — 미지정 시 기존 설정 유지",
    "weekly": "주간 숙제 표시 — 미지정 시 기존 설정 유지",
    "boss": "보스 숙제 표시 — 미지정 시 기존 설정 유지",
    "guild": "길드 콘텐츠 표시 — 미지정 시 기존 설정 유지",
}


# ── 스케줄러 열기 ───────────────────────────────────────────────────────────


def open_button(label: str = texts.SCHEDULER_OPEN) -> discord.ui.Button:
    """스케줄러를 여는 버튼. 봇 DM 에서는 새 메시지로, 서버에서는 누른 사람의 DM 으로 연다."""
    return button(label, OPEN_ID)


def settings_button(tab: str, label: str) -> discord.ui.Button:
    """설정의 한 칸(`TABS`)을 여는 버튼. 봇이 보내는 DM 에 단다."""
    return button(label, f"{OPEN_ID}:{tab}")


def _in_bot_dm(interaction: discord.Interaction) -> bool:
    """둘만 보는 봇 DM 인지. 그룹 DM 도 `guild_id` 가 없지만 다른 사람이 함께 본다."""
    return interaction.guild_id is None and not interaction.context.private_channel


async def handle_open(interaction: discord.Interaction, tab: str | None = None) -> None:
    """새 메시지로 홈이나 설정의 한 칸을 연다. 누른 메시지는 그대로 둔다."""
    in_dm = _in_bot_dm(interaction)
    await interaction.response.send_message(
        embed=status.loading(texts.SCHEDULER_LOADING), ephemeral=not in_dm
    )

    async def draw(deps: Deps) -> Screen:
        screen = home.settings() if tab else await home.home(deps, interaction.user.id)
        return screen if in_dm else await _send_to_dm(interaction, screen)

    # DM 에서 다시 시도하면 방금 만든 메시지를 고친다
    await _fill(interaction, draw, HOME_ID if in_dm else OPEN_ID)


async def _change(interaction: discord.Interaction, draw: Draw) -> None:
    """누른 메시지를 다른 화면으로 바꾼다."""
    await interaction.response.defer()
    await _fill(interaction, draw, HOME_ID)


async def _handle_refresh(
    interaction: discord.Interaction, custom_id: str, draw: Draw
) -> None:
    """넥슨에서 다시 받는다. 너무 자주 누르면 본인에게만 알리고 화면은 그대로 둔다."""
    retry_after = _REFRESH_COOLDOWN.retry_after(interaction)
    if retry_after is not None:
        wait = Screen(cooldowns.cooldown_embed(retry_after), [_retry(custom_id)])
        await interaction.response.send_message(**wait.send(), ephemeral=True)
        return
    await _change(interaction, draw)


async def _temporary_settings(deps: Deps) -> Screen:
    return home.settings()


async def _send_to_dm(interaction: discord.Interaction, screen: Screen) -> Screen:
    """누른 사람의 DM 으로 보내고, 서버에서 본인에게 답할 화면을 돌려준다."""
    try:
        message = await interaction.user.send(**screen.send())
    except discord.Forbidden:
        return Screen(status.error(texts.SCHEDULER_DM_FAILED), [_retry(OPEN_ID)])
    url = f"https://discord.com/channels/@me/{message.channel.id}"
    link = discord.ui.Button(label=texts.SCHEDULER_GO_TO_DM, url=url)
    return Screen(status.empty(texts.SCHEDULER_SENT), [link])


async def _fill(
    interaction: discord.Interaction,
    draw: Draw,
    retry_id: str,
) -> None:
    """첫 답의 자리를 화면으로 채운다. 실패하면 다시 누를 수 있는 안내로 끝낸다."""
    try:
        screen = await draw(interaction.client.deps)  # type: ignore[attr-defined]
        await interaction.edit_original_response(**screen.edit())
    except discord.NotFound:  # 그 사이 본인이 메시지를 지웠다
        log.debug("스케줄러 화면이 지워졌음", exc_info=True)
    except Exception:
        log.exception("스케줄러를 열지 못함")
        screen = Screen(status.error(texts.BROKEN), [_retry(retry_id)])
        with suppress(discord.HTTPException):
            await interaction.edit_original_response(**screen.edit())


def _retry(custom_id: str) -> discord.ui.Button:
    return button(texts.RETRY, custom_id, primary=True)


async def handle_component(interaction: discord.Interaction) -> None:
    """스케줄러 버튼이면 처리한다(그 외 컴포넌트는 무시)."""
    data = interaction.data or {}
    custom_id = data.get("custom_id", "")
    me = interaction.user.id
    if custom_id == OPEN_ID:
        await handle_open(interaction)
    elif custom_id.startswith(f"{OPEN_ID}:"):
        tab = custom_id.removeprefix(f"{OPEN_ID}:")
        await handle_open(interaction, tab if tab in TABS else None)
    elif not _in_bot_dm(interaction):
        return
    elif custom_id == HOME_ID:
        await _change(interaction, lambda deps: home.home(deps, me))
    elif custom_id == REFRESH_ID:
        await _handle_refresh(
            interaction, custom_id, lambda deps: home.home(deps, me, fresh=True)
        )
    elif custom_id == CHARACTER_ID:
        [ocid] = data["values"]
        await _change(interaction, lambda deps: detail.detail(deps, me, ocid))
    elif custom_id.startswith(f"{CHARACTER_ID}:"):
        ocid = custom_id.removeprefix(f"{CHARACTER_ID}:")
        await _handle_refresh(
            interaction,
            custom_id,
            lambda deps: detail.detail(deps, me, ocid, fresh=True),
        )
    elif custom_id == ALERT_ID:
        await _change(interaction, lambda deps: home.turn_on_alert(deps, me))
    elif custom_id.startswith(SETTINGS_PREFIX) and not interaction.response.is_done():
        # 봇 DM 의 설정은 #184 가 만든다. 그때까지 아무도 답하지 않은 클릭에 임시 화면을 보여 준다.
        await _change(interaction, _temporary_settings)


# ── /스케줄러알림 ───────────────────────────────────────────────────────────


async def handle_reminder_on(
    deps: Deps,
    interaction: discord.Interaction,
    hour: int,
    daily: app_commands.Choice[str] | None = None,
    weekly: app_commands.Choice[str] | None = None,
    boss: app_commands.Choice[str] | None = None,
    guild: app_commands.Choice[str] | None = None,
) -> None:
    """`/스케줄러알림 켜기` 본체: 시각 검증 → fail-fast 가드 → 제외집합 tri-state 병합 → upsert.

    카테고리 파라미터는 미지정=기존 유지(병합), 켜기/끄기=델타(ADR-0014 결정 2). 시각만 바꿔도
    꺼둔 묶음이 유지된다. 병합 결과가 4묶음 전부 끄기면 저장하지 않고 거부한다(결정 5).
    """
    if not 0 <= hour <= 23:
        await interaction.response.send_message(
            embed=make_embed(_TITLE_REMINDER, _MSG_BAD_HOUR), ephemeral=True
        )
        return

    # fail fast: 키·캐릭터가 없으면 구독 자체를 거부한다(결정 7a — 죽은 구독 예방).
    _key, _chars, error = await service.resolve_self_characters(
        deps.session_factory, interaction.user.id
    )
    if error is not None:
        await interaction.response.send_message(
            embed=make_embed(_TITLE_REMINDER, error),
            ephemeral=True,
            **with_register_prompt(error),
        )
        return

    # 기존 제외집합 로드 → tri-state 병합 → all-off 거부(저장 안 함) → upsert.
    existing = await service.get_subscription(deps.session_factory, interaction.user.id)
    base = existing.excluded if existing is not None else frozenset()
    excluded = merge_excluded(base, daily=daily, weekly=weekly, boss=boss, guild=guild)
    if is_all_excluded(excluded):
        await interaction.response.send_message(
            embed=make_embed(_TITLE_REMINDER, _MSG_ALL_OFF_REMINDER), ephemeral=True
        )
        return

    await service.set_subscription(
        deps.session_factory,
        discord_user_id=interaction.user.id,
        hour=hour,
        excluded=excluded,
    )
    await interaction.response.send_message(
        embed=make_embed(
            "스케줄러 알림 켜짐 🔔",
            f"매일 **{hour:02d}:00**(KST)에 등록 캐릭터별 스케줄러 숙제를 DM으로 보낼게요."
            f"\n{summarize(excluded)}",
        ),
        ephemeral=True,
    )


async def handle_reminder_off(deps: Deps, interaction: discord.Interaction) -> None:
    """`/스케줄러알림 끄기` 본체: 구독 끄기. 켜져 있지 않으면 안내 분기."""

    existed = await service.clear_subscription(
        deps.session_factory,
        discord_user_id=interaction.user.id,
    )
    if existed:
        await interaction.response.send_message(
            embed=make_embed(
                "스케줄러 알림 꺼짐 🔕",
                "스케줄러 숙제 DM 알림을 껐어요.",
            ),
            ephemeral=True,
        )
    else:
        await interaction.response.send_message(
            embed=make_embed(_TITLE_REMINDER, "켜져 있던 스케줄러 알림이 없어요."),
            ephemeral=True,
        )


# ── 트리 등록 ───────────────────────────────────────────────────────────────


def setup(bot: discord.Client) -> None:
    """봇 트리에 `/스케줄러`·`/스케줄러알림`(켜기·끄기) 등록. bot.deps(Deps) 사용."""
    deps: Deps = bot.deps  # type: ignore[attr-defined]

    @bot.tree.command(  # type: ignore[attr-defined]
        name=OPEN_COMMAND,
        description="오늘 남은 것을 한 화면으로 봅니다",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
    async def scheduler_command(interaction: discord.Interaction) -> None:
        await handle_open(interaction)

    # G0 미판정(작업지시서 §7): 유저 설치엔 숨김(users=False). 크론 DM 실검증 통과 시
    # allowed_installs 를 OPEN_INSTALLS 로 플립 한 줄이 후속이다.
    group = app_commands.Group(
        name="스케줄러알림",
        description="매일 정해진 시각에 스케줄러 숙제를 DM으로 받는 구독을 켜거나 끕니다.",
        allowed_installs=GUILD_INSTALLS,
        allowed_contexts=OPEN_CONTEXTS,
    )

    @group.command(
        name="켜기",
        description="스케줄러 숙제 DM 구독을 켭니다 (개인 키 필요).",
    )
    @app_commands.rename(hour="시각", **_CATEGORY_RENAME)
    @app_commands.describe(
        hour=f"받을 시각 (KST 0~23시, 기본 {DEFAULT_HOUR}시)",
        **_REMINDER_DESCRIBE,
    )
    @app_commands.choices(**_CATEGORY_CHOICES)
    @cooldowns.settings_cooldown()
    async def reminder_on(
        interaction: discord.Interaction,
        hour: app_commands.Range[int, 0, 23] = DEFAULT_HOUR,
        daily: app_commands.Choice[str] | None = None,
        weekly: app_commands.Choice[str] | None = None,
        boss: app_commands.Choice[str] | None = None,
        guild: app_commands.Choice[str] | None = None,
    ) -> None:
        await handle_reminder_on(
            deps,
            interaction,
            hour,
            daily=daily,
            weekly=weekly,
            boss=boss,
            guild=guild,
        )

    @group.command(name="끄기", description="스케줄러 숙제 DM 구독을 끕니다.")
    @cooldowns.settings_cooldown()
    async def reminder_off(interaction: discord.Interaction) -> None:
        await handle_reminder_off(deps, interaction)

    bot.tree.add_command(group)  # type: ignore[attr-defined]
