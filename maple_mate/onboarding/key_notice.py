"""키 안내 — 더는 동작하지 않는 키, 하나로 모은 키 (#109).

DM 은 한 번만 보낸다. 막혀 있으면 다음에 쓸 때 본인만 보이게 알린다. 글에 키와 이름을 넣지 않는다.
"""

from __future__ import annotations

import logging
from datetime import datetime

import discord

from ..bot import status, texts
from ..bot.dm import send_dm
from ..bot.embeds import Mate
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration import key_state

log = logging.getLogger(__name__)

KEY_ID = "mm:start:key"  # 키 입력창을 연다. 봇 DM 에서도 받는다
_HOW_URL = "https://maplemate.site/getting-started#api-key"  # 등록할 때 적을 값의 표
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


# ── 더는 동작하지 않는 키 ───────────────────────────────────────────────────


def dead_key() -> discord.Embed:
    """무효인 키를 가진 사람이 어느 화면을 열든 나오는 안내. `dead_key_buttons` 를 함께 단다."""
    embed = status.error(texts.KEY_DEAD_GUIDE, mate=Mate.STUCK)
    embed.title = texts.KEY_DEAD_TITLE
    return embed


def dead_key_buttons() -> list[discord.ui.Button]:
    return [again_button(), how_button()]


def again_button() -> discord.ui.Button:
    style = discord.ButtonStyle.primary
    return discord.ui.Button(label=texts.KEY_AGAIN, custom_id=KEY_ID, style=style)


def how_button() -> discord.ui.Button:
    """사이트의 키 발급 절. 키를 넣으라는 화면이면 서버와 봇 DM 어디든 이 버튼 하나를 쓴다."""
    return discord.ui.Button(label=texts.KEY_HOW, url=_HOW_URL)


async def send_dead_key(bot: discord.Client, user_id: int) -> bool:
    """키가 새로 무효가 된 순간의 DM. `key_state.on_dead` 가 부른다."""
    embed = dead_key()
    embed.description = texts.KEY_DEAD_DM
    view = _view(*dead_key_buttons())
    return await send_dm(bot, user_id, embed=embed, view=view)


# ── 하나로 모은 키 ──────────────────────────────────────────────────────────


async def send_merge_notices(bot: discord.Client, deps: Deps) -> None:
    """서버마다 키가 달랐던 사람 모두에게 DM. 한 바퀴 돌고 나면 다시 보내지 않는다."""
    for user_id in await key_state.merge_notice_users(deps.session_factory):
        await key_state.tell_merge(
            deps.session_factory,
            user_id,
            lambda user_id=user_id: send_dm(
                bot, user_id, **_merge_notice(texts.SCHEDULER_OPEN)
            ),
        )
    await key_state.finish_merge_notice(deps.session_factory, datetime.now(KST))


async def show_merge_notice(deps: Deps, interaction: discord.Interaction) -> None:
    """DM 으로 알리지 못한 사람이 화면을 열었을 때. 그 화면을 다 보여 준 뒤에 부른다."""
    label = (
        texts.SCHEDULER_OPEN
        if interaction.guild_id is None
        else texts.SCHEDULER_OPEN_IN_DM
    )

    async def send() -> bool:
        await interaction.followup.send(**_merge_notice(label), ephemeral=True)
        return True

    try:
        await key_state.tell_merge(deps.session_factory, interaction.user.id, send)
    except Exception as exc:  # 이미 보여 준 화면은 그대로 둔다
        log.error("키 통합 안내를 보여 주지 못함: %s", type(exc).__name__)


def _merge_notice(open_label: str) -> dict:
    from ..scheduler.commands import open_button, settings_button  # 순환 import 회피

    embed = status.notice(texts.KEY_MERGED)
    embed.title = texts.KEY_MERGED_TITLE
    buttons = open_button(open_label), settings_button("key", texts.KEY_SETTINGS)
    return {"embed": embed, "view": _view(*buttons)}


def _view(*buttons: discord.ui.Button) -> discord.ui.View:
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    for button in buttons:
        view.add_item(button)
    return view
