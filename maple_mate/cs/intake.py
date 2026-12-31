"""문의 받기 (#161) — 문의 채널의 `문의하기` 버튼과 입력창. 글은 비공개 레포의 이슈가 된다.

글은 자료일 뿐이라 여기서 뜻을 읽지 않는다. 키 모양을 지우고 그대로 옮긴다. 유저의 글과 디스코드 ID 는
로그에 남기지 않는다. 설정(`Config.cs`)이 없으면 아무것도 하지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from contextlib import suppress
from datetime import date, datetime

import discord

from ..bot import cooldowns, status, texts
from ..config import Cs
from ..dependencies import Deps
from ..nexon.client import KST
from ..notification.models import NoticeState
from . import github, table

log = logging.getLogger(__name__)

OPEN_ID, SUBMIT_ID = "mm:cs:open", "mm:cs:submit"
PANEL_KEY = "cs:panel"  # notice_state 의 행. 값은 "<채널 ID>:<메시지 ID>"
SITE = "https://maplemate.site"
MAX_LENGTH = 1000
MAX_A_DAY, MAX_A_DAY_ALL = 3, 50  # 한 사람, 전체. 하루는 KST 0시에 바뀐다
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다
_MODAL_TIMEOUT = 1800.0

# 여러 서버와 DM 에서 눌러도 한 사람으로 센다
_COOLDOWN = cooldowns.ComponentCooldown(
    cooldowns.SETTINGS_PER, key=cooldowns.per_person
)
_IN_GUILD = cooldowns.ComponentCooldown(60.0, 30, cooldowns.per_guild)
_saving = asyncio.Lock()  # 세고 만드는 사이에 다른 문의가 끼어 한도를 넘지 않게
# 한도에 닿은 날. None 은 전체. 그날은 GitHub 에 다시 묻지 않는다
_full: dict[int | None, date] = {}


class Full(Exception):
    """오늘의 한도를 다 썼다."""


class InquiryModal(discord.ui.Modal, title=texts.CS_OPEN):
    """띄우기만 한다. 제출은 버튼처럼 `handle_component` 가 받는다."""

    text = discord.ui.Label(
        text=texts.CS_INPUT,
        description=texts.CS_INPUT_NOTE,
        component=discord.ui.TextInput(
            style=discord.TextStyle.paragraph, max_length=MAX_LENGTH
        ),
    )


# ── 화면 ────────────────────────────────────────────────────────────────────


def open_button() -> discord.ui.Button:
    style = discord.ButtonStyle.primary
    return discord.ui.Button(label=texts.CS_OPEN, custom_id=OPEN_ID, style=style)


def _screen(embed: discord.Embed, *buttons: discord.ui.Button) -> dict:
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    for button in buttons:
        view.add_item(button)
    return {"embed": embed, "view": view}


def _panel() -> dict:
    return _screen(
        status.empty(texts.CS_PANEL),
        open_button(),
        discord.ui.Button(label=texts.WELCOME_GUIDE, url=f"{SITE}/getting-started"),
        discord.ui.Button(label=texts.CS_PRIVACY, url=f"{SITE}/privacy"),
    )


def _received(*, key_removed: bool) -> dict:
    lines = [texts.CS_RECEIVED]
    if key_removed:
        lines.append(texts.CS_KEY_REMOVED)
    lines.append(texts.CS_RECEIVED_SELF)
    link = discord.ui.Button(label=texts.CS_PRIVACY_GUIDE, url=f"{SITE}/privacy")
    return _screen(status.empty("\n".join(lines)), link)


def _failed() -> dict:
    return _screen(status.error(texts.CS_FAILED), open_button())


# ── 저장 ────────────────────────────────────────────────────────────────────


async def _save(cs: Cs, user_id: int, text: str) -> None:
    """오늘 받은 수를 비공개 레포에서 세고 이슈를 만든다. 재시작해도 한도가 풀리지 않는다."""
    async with _saving:
        today = datetime.now(KST).date()
        if today in (_full.get(user_id), _full.get(None)):
            raise Full
        if not await github.is_private(cs):
            raise github.Refused("비공개 레포가 아님")
        senders = Counter(
            table.owner_of(issue["body"])
            for issue in await github.find(cs, table.CS, state="all")
            if datetime.fromisoformat(issue["created_at"]).astimezone(KST).date()
            == today
        )
        everyone = senders.total() >= MAX_A_DAY_ALL
        if everyone or senders[user_id] >= MAX_A_DAY:
            _full[None if everyone else user_id] = today
            raise Full
        title, body = f"문의 {today}", table.write_body(user_id, text)
        await github.add(cs, title, body, [table.CS, table.NEW])


# ── 버튼과 입력창 ───────────────────────────────────────────────────────────


def _typed(interaction: discord.Interaction) -> str:
    """제출 데이터의 글상자 값. 없거나 글자열이 아니면 빈 글이다."""
    for label in interaction.data.get("components") or ():
        value = (label.get("component") or {}).get("value")
        if isinstance(value, str):
            return table.clean(value[:MAX_LENGTH]).strip()
    return ""


async def _submit(cs: Cs, interaction: discord.Interaction) -> None:
    wait = cooldowns.first_wait(interaction, _COOLDOWN, _IN_GUILD)
    if wait is not None:
        screen = _screen(cooldowns.cooldown_embed(wait), open_button())
        await interaction.response.send_message(**screen, ephemeral=True)
        return
    await interaction.response.defer(ephemeral=True, thinking=True)
    text, keys = table.KEY.subn(table.REMOVED, _typed(interaction))
    if not text:
        screen = _screen(status.empty(texts.CS_EMPTY), open_button())
    else:
        try:
            await _save(cs, interaction.user.id, text)
            screen = _received(key_removed=keys > 0)
        except Full:
            screen = {"embed": status.empty(texts.CS_FULL)}
        except github.Refused as exc:
            log.warning("문의를 저장하지 못함: %s", exc)
            screen = _failed()
    await interaction.edit_original_response(**screen)


async def handle_component(interaction: discord.Interaction) -> None:
    """`문의하기` 버튼과 입력창 제출이면 처리한다(그 외는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    if custom_id not in (OPEN_ID, SUBMIT_ID):
        return
    cs = interaction.client.deps.config.cs  # type: ignore[attr-defined]
    try:
        if cs is None:  # 연결을 끊은 뒤에도 채널의 버튼은 남아 있다
            await interaction.response.send_message(**_failed(), ephemeral=True)
        elif custom_id == OPEN_ID:
            modal = InquiryModal(timeout=_MODAL_TIMEOUT, custom_id=SUBMIT_ID)
            await interaction.response.send_modal(modal)
        else:
            await _submit(cs, interaction)
    except discord.HTTPException as exc:  # 본인이 닫았거나 답할 시간이 지났다
        log.warning("문의 화면을 잇지 못함: %s", type(exc).__name__)


# ── 채널의 안내 ─────────────────────────────────────────────────────────────


async def post_panel(bot: discord.Client, deps: Deps) -> None:
    """문의 채널에 안내가 없으면 올리고, 있으면 지금 문구로 고친다. 실패해도 봇은 그대로 뜬다."""
    cs = deps.config.cs
    if cs is None:
        return
    channel = bot.get_partial_messageable(cs.channel_id)
    try:
        async with deps.session_factory() as session:
            row = await session.get(NoticeState, PANEL_KEY)
            posted, _, message_id = ((row and row.last_identifier) or "").partition(":")
            if posted == str(cs.channel_id):
                with suppress(discord.NotFound):  # 지워졌으면 다시 올린다
                    await channel.get_partial_message(int(message_id)).edit(**_panel())
                    return
            message = await channel.send(**_panel())
            place = f"{cs.channel_id}:{message.id}"
            await session.merge(NoticeState(category=PANEL_KEY, last_identifier=place))
            await session.commit()
    except Exception as exc:
        log.warning("문의 안내를 올리지 못함: %s", type(exc).__name__)
