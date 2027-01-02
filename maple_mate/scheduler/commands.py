"""스케줄러 명령과 버튼 `mm:sch:*` (ADR-0036).

- `/스케줄러`: 봇 DM 에서만 보인다. 화면은 `home.py` 가 만들고 일반 메시지로 보낸다.
- `mm:sch:open[:<칸>]`: 새 메시지로 홈이나 설정을 연다. 서버에서 누르면 그 사람의 DM 으로 보낸다.
  5초에 하나만 연다. 홈은 봇 DM 의 `mm:start:open` 과 함께 센다.
- `mm:me:alert:resume`: DM 이 막혀 멈춘 알림을 다시 켜고 홈으로 바꾼다(#131). 서버에서는 내 설정이 받는다.
- `mm:sch:home`·`refresh`·`char`·`alert`: 봇 DM 에서 누른 메시지를 바꾼다. 간격은 새로고침(`refresh`,
  `char:<ocid>`)에만 있고 함께 센다.
- `mm:sch:last:<ocid>`·`this`·`back`: 그 캐릭터의 지난주와 이번 주, 상세로 돌아가기(#191). 넥슨에 물을 때는 먼저
  `불러오는 중` 으로 바꾼다. 하루 몫은 `fetch.load_past` 가 센다.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import suppress

import discord
from discord import app_commands

from .. import switches
from ..bot import cooldowns, status, texts
from ..bot.scope import in_bot_dm
from ..dependencies import Deps
from ..notification.dm import (
    RESUME_COOLDOWN,
    RESUME_ID,
    Delivery,
    dm_failed,
    resume,
    resume_answer,
)
from ..onboarding.key_notice import show_merge_notice
from . import detail, home, week
from .home import (
    ALERT_ID,
    CHARACTER_ID,
    HOME_ID,
    REFRESH_ID,
    SETTINGS_ID,
    Screen,
    button,
)

log = logging.getLogger(__name__)

Draw = Callable[[Deps], Awaitable[Screen]]

OPEN_COMMAND = "스케줄러"
OPEN_ID = "mm:sch:open"
TABS = ("alert", "character", "key")  # 설정의 칸: 알림, 캐릭터, API 키

_REFRESH_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)
# 여는 버튼은 누를 때마다 DM 이 하나 온다. 연달아 누른 것만 거른다. 홈과 설정의 칸은 따로 센다.
_OPEN_COOLDOWNS = {
    tab: cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER) for tab in (None, *TABS)
}

# ── 스케줄러 열기 ───────────────────────────────────────────────────────────


def open_button(
    label: str = texts.SCHEDULER_OPEN, *, primary: bool = False
) -> discord.ui.Button:
    """스케줄러를 여는 버튼. 봇 DM 에서는 새 메시지로, 서버에서는 누른 사람의 DM 으로 연다."""
    return button(label, OPEN_ID, primary=primary)


def settings_button(tab: str, label: str) -> discord.ui.Button:
    """설정의 한 칸(`TABS`)을 여는 버튼. 봇이 보내는 DM 에 단다."""
    return button(label, f"{OPEN_ID}:{tab}")


async def handle_open(interaction: discord.Interaction, tab: str | None = None) -> None:
    """새 메시지로 홈이나 설정의 한 칸을 연다. 누른 메시지는 그대로 둔다."""
    from ..settings.me import open_tab  # 순환 import 회피

    again = f"{OPEN_ID}:{tab}" if tab else OPEN_ID
    if await _too_soon(interaction, again, _OPEN_COOLDOWNS[tab], cooldowns.DRAWS):
        return
    in_dm = in_bot_dm(interaction)
    await interaction.response.send_message(
        embed=status.loading(texts.SCHEDULER_LOADING), ephemeral=not in_dm
    )

    async def draw(deps: Deps) -> Screen:
        me = interaction.user.id
        bot = interaction.client
        screen = await (
            open_tab(deps, me, tab, bot) if tab else home.home(deps, me, bot=bot)
        )
        return screen if in_dm else await _send_to_dm(interaction, screen, again)

    # DM 에서 다시 시도하면 방금 만든 메시지를 고친다
    here = SETTINGS_ID if tab else HOME_ID
    await _fill(interaction, draw, here if in_dm else again)
    await show_merge_notice(interaction.client.deps, interaction)  # type: ignore[attr-defined]


async def fill_home(interaction: discord.Interaction, content: str | None) -> None:
    """봇 DM 에서 이미 답한 자리를 홈으로 채운다. content = 홈 위의 한 줄 글."""

    async def draw(deps: Deps) -> Screen:
        return (await _home(deps, interaction)).with_line(content)

    await _fill(interaction, draw, HOME_ID)


async def _home(deps: Deps, interaction: discord.Interaction) -> Screen:
    """다른 화면에서 이어지는 홈. 그 버튼은 관문(`bot/paused.py`)이 막지 않아 여기서 본다."""
    if switches.is_off("scheduler"):
        return Screen(status.notice(texts.PAUSED), [_retry(OPEN_ID)])
    return await home.home(deps, interaction.user.id, bot=interaction.client)


async def _change(
    interaction: discord.Interaction,
    draw: Draw,
    *more: cooldowns.ComponentCooldown,
    loading: str | None = None,
) -> None:
    """누른 메시지를 다른 화면으로 바꾼다. 너무 자주 누르면 본인에게만 알리고 화면은 그대로 둔다.

    more = 넥슨이나 DM 을 부르는 버튼의 더 긴 간격. loading = 그리는 동안 대신 보여 줄 글.
    """
    again = interaction.data["custom_id"]
    if await _too_soon(interaction, again, *more, cooldowns.DRAWS):
        return
    if loading:
        screen = Screen(status.loading(loading))
        await interaction.response.edit_message(**screen.edit())
    else:
        await interaction.response.defer()
    await _fill(interaction, draw, HOME_ID)


async def _too_soon(
    interaction: discord.Interaction, again: str, *limits: cooldowns.ComponentCooldown
) -> bool:
    """간격이 지나지 않았으면 본인에게만 알리고 True. again = `다시 시도` 가 누르는 버튼."""
    retry_after = cooldowns.first_wait(interaction, *limits)
    if retry_after is None:
        return False
    wait = Screen(cooldowns.cooldown_embed(retry_after), [_retry(again)])
    await interaction.response.send_message(**wait.send(), ephemeral=True)
    return True


async def _handle_resume(interaction: discord.Interaction) -> None:
    """확인 DM 이 가면 홈으로, 안 가면 까닭과 `다시 시도`."""

    async def draw(deps: Deps) -> Screen:
        me = interaction.user.id
        delivery = await resume(interaction.client, deps.session_factory, me)
        if delivery is Delivery.SENT:
            return await _home(deps, interaction)
        back = button(texts.SCHEDULER_BACK, HOME_ID)
        return Screen(resume_answer(delivery), [_retry(RESUME_ID), back])

    await _change(interaction, draw, RESUME_COOLDOWN)


async def _send_to_dm(
    interaction: discord.Interaction, screen: Screen, again: str
) -> Screen:
    """누른 사람의 DM 으로 보내고, 서버에서 본인에게 답할 화면을 돌려준다. again = `다시 시도` 가 누르는 버튼."""
    try:
        message = await interaction.user.send(**screen.send())
    except discord.Forbidden:
        return Screen(dm_failed(), [_retry(again)])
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
    except cooldowns.TooSoon as exc:  # 그림의 줄이 길다
        wait = Screen(cooldowns.cooldown_embed(exc.retry_after), [_retry(retry_id)])
        with suppress(discord.HTTPException):
            await interaction.edit_original_response(**wait.edit())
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
    me, bot = interaction.user.id, interaction.client
    if custom_id == OPEN_ID:
        await handle_open(interaction)
    elif custom_id.startswith(f"{OPEN_ID}:"):
        tab = custom_id.removeprefix(f"{OPEN_ID}:")
        await handle_open(interaction, tab if tab in TABS else None)
    elif not in_bot_dm(interaction):
        return
    elif custom_id == HOME_ID:
        await _change(interaction, lambda deps: home.home(deps, me, bot=bot))
    elif custom_id == REFRESH_ID:
        await _change(
            interaction,
            lambda deps: home.home(deps, me, fresh=True, bot=bot),
            _REFRESH_COOLDOWN,
        )
    elif custom_id == CHARACTER_ID:
        values = data.get("values") or []
        ocid = values[0] if len(values) == 1 else ""  # 없는 캐릭터는 홈으로 간다
        await _change(interaction, lambda deps: detail.detail(deps, me, ocid, bot))
    elif custom_id.startswith(f"{CHARACTER_ID}:"):
        ocid = custom_id.removeprefix(f"{CHARACTER_ID}:")
        await _change(
            interaction,
            lambda deps: detail.detail(deps, me, ocid, bot, fresh=True),
            _REFRESH_COOLDOWN,
        )
    elif custom_id.startswith(week.BACK_ID):
        ocid = custom_id.removeprefix(week.BACK_ID)
        await _change(interaction, lambda deps: detail.detail(deps, me, ocid, bot))
    elif custom_id.startswith((week.LAST_ID, week.THIS_ID)):
        await _change(
            interaction,
            lambda deps: week.week(deps, me, custom_id, bot),
            loading=week.loading(me, custom_id),
        )
    elif custom_id == ALERT_ID:
        await _change(interaction, lambda deps: home.turn_on_alert(deps, me, bot))
    elif custom_id == RESUME_ID:
        await _handle_resume(interaction)


# ── 트리 등록 ───────────────────────────────────────────────────────────────


def setup(bot: discord.Client) -> None:
    """봇 트리에 `/스케줄러` 등록."""

    @bot.tree.command(  # type: ignore[attr-defined]
        name=OPEN_COMMAND,
        description="오늘 남은 것을 한 화면으로 보기",
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=False, dms=True, private_channels=False)
    async def scheduler_command(interaction: discord.Interaction) -> None:
        await handle_open(interaction)
