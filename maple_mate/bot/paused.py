"""꺼진 기능(`switches.py`)을 부르면 본인에게만 안내한다 (#156). 명령과 버튼이 처리되기 전에 지난다."""

from __future__ import annotations

import logging

import discord

from .. import switches
from ..compare import ids
from ..cs import intake
from ..news.commands import CHEER_ID
from ..onboarding import start
from ..plan import card as plan_card
from ..plan.commands import COMMAND as PLAN_COMMAND
from ..scheduler.commands import OPEN_COMMAND, OPEN_ID, TABS
from . import status, texts

log = logging.getLogger(__name__)

_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다
_SETTINGS = {f"{OPEN_ID}:{tab}" for tab in TABS}  # 스케줄러의 버튼이지만 설정을 연다


async def stop(interaction: discord.Interaction) -> bool:
    """꺼진 기능이면 True. 누른 메시지는 그대로 두고 본인만 보는 안내를 새로 보낸다."""
    if not switches.is_off(_switch(interaction.data)):
        return False
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    blue = discord.ButtonStyle.primary
    if again := _again(interaction):
        view.add_item(discord.ui.Button(label=texts.RETRY, custom_id=again, style=blue))
    shown = {"view": view} if again else {}
    try:
        await interaction.response.send_message(
            embed=status.notice(texts.PAUSED), ephemeral=True, **shown
        )
    except discord.HTTPException:  # 그 사이 답할 시간이 지났다
        log.warning("꺼진 기능의 안내를 보내지 못함", exc_info=True)
    return True


def _switch(data: dict) -> str | None:
    custom_id = data.get("custom_id")
    if custom_id is None:
        return switches.COMMANDS.get(data.get("name"))
    if custom_id in _SETTINGS or custom_id.startswith(plan_card.LEAVE_ID):
        return None
    screen, _ = ids.split(custom_id) or ("", [])
    return switches.SCREENS.get(screen)


def _again(interaction: discord.Interaction) -> str | None:
    """`다시 시도` 가 누르는 버튼. 부른 것과 같은 화면을 연다. 누른 소식에서만 되는 것이면 None."""
    data = interaction.data
    custom_id = data.get("custom_id")
    if custom_id is None:
        if data["name"] == OPEN_COMMAND:
            return OPEN_ID
        if data["name"] == PLAN_COMMAND:
            return plan_card.NEW_ID
        if target := data.get("target_id"):  # 우클릭 `나와 비교`
            users = interaction.user.id, int(target)
            return ids.retry_id(ids.pair_id("power", None, users))
        return ids.retry_id(ids.compare_id("power", None))
    if custom_id == start.SUBMIT_ID:  # 입력창 제출은 버튼으로 다시 누를 수 없다
        return start.KEY_ID
    if custom_id == intake.SUBMIT_ID:
        return intake.OPEN_ID
    if custom_id == CHEER_ID:  # 누른 소식을 고친다. 안내에서는 고칠 소식이 없다
        return None
    screen, values = ids.split(custom_id)
    if screen == "plan":  # 고르던 것과 채널의 카드는 그 메시지에 남아 있다
        return custom_id if custom_id == plan_card.NEW_ID else None
    if screen == "sch":  # 누른 메시지를 바꾸는 버튼이라 새로 연다
        return OPEN_ID
    if screen == "gear":  # 소식의 시각을 담는다. 안내가 올라온 시각으로 읽지 않게 한다
        values = ids.stamp(values, interaction.message.created_at)
        custom_id = ":".join(["mm", screen, *values])
    return ids.retry_id(custom_id)
