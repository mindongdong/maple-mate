"""꺼진 기능(`switches.py`)을 부르면 본인에게만 안내한다 (#156). 명령과 버튼이 처리되기 전에 지난다."""

from __future__ import annotations

import logging

import discord

from .. import switches
from ..compare import ids
from ..cs import intake
from ..onboarding import start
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
    again = _again(interaction)
    view.add_item(discord.ui.Button(label=texts.RETRY, custom_id=again, style=blue))
    try:
        await interaction.response.send_message(
            embed=status.notice(texts.PAUSED), view=view, ephemeral=True
        )
    except discord.HTTPException:  # 그 사이 답할 시간이 지났다
        log.warning("꺼진 기능의 안내를 보내지 못함", exc_info=True)
    return True


def _switch(data: dict) -> str | None:
    custom_id = data.get("custom_id")
    if custom_id is None:
        return switches.COMMANDS.get(data.get("name"))
    if custom_id in _SETTINGS:
        return None
    screen, _ = ids.split(custom_id) or ("", [])
    return switches.SCREENS.get(screen)


def _again(interaction: discord.Interaction) -> str:
    """`다시 시도` 가 누르는 버튼. 부른 것과 같은 화면을 연다."""
    data = interaction.data
    custom_id = data.get("custom_id")
    if custom_id is None:
        if data["name"] == OPEN_COMMAND:
            return OPEN_ID
        if target := data.get("target_id"):  # 우클릭 `나와 비교`
            users = interaction.user.id, int(target)
            return ids.retry_id(ids.pair_id("power", None, users))
        return ids.retry_id(ids.compare_id("power", None))
    if custom_id == start.SUBMIT_ID:  # 입력창 제출은 버튼으로 다시 누를 수 없다
        return start.KEY_ID
    if custom_id == intake.SUBMIT_ID:
        return intake.OPEN_ID
    if ids.split(custom_id)[0] == "sch":  # 누른 메시지를 바꾸는 버튼이라 새로 연다
        return OPEN_ID
    return ids.retry_id(custom_id)
