"""시작하기 화면과 버튼 `mm:start:*` (ADR-0034 결정 8, #106).

본인만 보는 메시지 한 장이 단계마다 바뀐다: 키 안내 → 캐릭터와 참여 동의 → 비교. 단계는 저장하지 않고
키와 참여에서 읽으므로(`stage_of`) 그만뒀다 와도, 봇이 재시작해도 이어진다. 누른 사람만 다루고,
채널에 공개된 메시지에서 누르면 본인만 보는 새 메시지로 답한다.
"""

from __future__ import annotations

import io
import logging
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress

import discord

from ..bot import cooldowns, status, texts
from ..bot.embeds import make_embed
from ..bot.scope import in_uninvited_guild
from ..compare import people
from ..compare.people import Standing
from ..dependencies import Deps
from ..news.service import join
from ..registration import service
from ..registration.auto_sync import sync_characters
from ..registration.commands import render_list

log = logging.getLogger(__name__)

OPEN_ID, KEY_ID = "mm:start:open", "mm:start:key"
JOIN_ID, LATER_ID = "mm:start:join", "mm:start:later"
_KEY_SITE = "https://openapi.nexon.com"
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다
_MODAL_TIMEOUT = 600.0

_SUBMIT_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)
_OPEN_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)

Step = Callable[[Deps, discord.Interaction], Awaitable[None]]


# ── 화면 ────────────────────────────────────────────────────────────────────


def _button(label: str, custom_id: str, *, primary: bool = True) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def start_button(label: str = texts.START) -> discord.ui.Button:
    """시작하기를 여는 버튼. 어느 메시지에 붙여도 된다."""
    return _button(label, OPEN_ID)


def _screen(
    embed: discord.Embed,
    buttons: Sequence[discord.ui.Button] = (),
    picture: bytes | None = None,
) -> dict:
    """메시지를 바꾸는 인자. 앞 화면의 그림과 버튼은 남기지 않는다."""
    view = None
    if buttons:
        view = discord.ui.View(timeout=_VIEW_TIMEOUT)
        for button in buttons:
            view.add_item(button)
    files = [discord.File(io.BytesIO(picture), "characters.png")] if picture else []
    return {"embed": embed, "attachments": files, "view": view}


def key_guide() -> dict:
    return _screen(
        make_embed(texts.START_KEY_TITLE, texts.START_KEY_GUIDE),
        [
            _button(texts.START_KEY_INPUT, KEY_ID),
            discord.ui.Button(label=texts.START_KEY_SITE, url=_KEY_SITE),
        ],
    )


def _rejected() -> dict:
    return _screen(
        status.error(texts.START_KEY_REJECTED), [_button(texts.START_KEY_AGAIN, KEY_ID)]
    )


async def consent(deps: Deps, characters: list[service.CharacterInfo]) -> dict:
    return _screen(
        make_embed(texts.START_CONSENT_TITLE, texts.START_CONSENT),
        [
            _button(texts.START_JOIN, JOIN_ID),
            _button(texts.START_LATER, LATER_ID, primary=False),
        ],
        await render_list(deps, characters, {}),
    )


# ── 답하기 ──────────────────────────────────────────────────────────────────


async def _show(interaction: discord.Interaction, screen: dict) -> None:
    """이미 답했으면 그 자리를, 본인만 보는 메시지면 그 메시지를 바꾼다. 아니면 본인에게 새로 보낸다."""
    if interaction.response.is_done():
        await interaction.edit_original_response(**screen)
    elif interaction.message is not None and interaction.message.flags.ephemeral:
        await interaction.response.edit_message(**screen)
    else:
        view = {"view": screen["view"]} if screen["view"] else {}
        await interaction.response.send_message(
            embed=screen["embed"], ephemeral=True, **view
        )


async def _safely(interaction: discord.Interaction, step: Step) -> None:
    """어디서 실패해도 다시 누를 수 있는 안내로 끝낸다."""
    try:
        await step(interaction.client.deps, interaction)  # type: ignore[attr-defined]
    except discord.NotFound:  # 그 사이 본인이 메시지를 닫았다
        log.debug("시작하기 화면이 닫혔음", exc_info=True)
    except Exception:
        log.exception("시작하기를 잇지 못함")
        screen = _screen(status.error(texts.BROKEN), [start_button(texts.RETRY)])
        with suppress(discord.HTTPException):
            await _show(interaction, screen)


async def _too_soon(
    interaction: discord.Interaction, cooldown: cooldowns.ComponentCooldown, again: str
) -> bool:
    """넥슨을 부르기 전의 간격. 아직이면 안내하고 True."""
    retry_after = cooldown.retry_after(interaction)
    if retry_after is None:
        return False
    embed = cooldowns.cooldown_embed(retry_after)
    await _show(interaction, _screen(embed, [_button(texts.RETRY, again)]))
    return True


# ── 단계 ────────────────────────────────────────────────────────────────────


async def stage_of(deps: Deps, interaction: discord.Interaction) -> Standing:
    """누른 사람이 이 서버에서 어디까지 했는지."""
    return await people.standing(
        deps.session_factory, interaction.guild_id, interaction.user.id
    )


async def _sync(deps: Deps, user_id: int) -> None:
    await sync_characters(
        nexon=deps.nexon,
        cipher=deps.cipher,
        session_factory=deps.session_factory,
        discord_user_id=user_id,
    )


async def _open(deps: Deps, interaction: discord.Interaction) -> None:
    if await stage_of(deps, interaction) is Standing.NO_KEY:
        await _show(interaction, key_guide())
        return
    if await _too_soon(interaction, _OPEN_COOLDOWN, OPEN_ID):
        return
    await _show(interaction, _screen(status.loading(texts.START_LOADING)))
    me = interaction.user.id
    if not await service.get_characters(deps.session_factory, me):
        await _sync(deps, me)  # 키만 저장되고 목록을 못 받았던 사람
    await after_key(deps, interaction)


async def _ask_key(deps: Deps, interaction: discord.Interaction) -> None:
    # 입력창은 첫 답으로만 열 수 있다. 여기서 DB 나 넥슨을 기다리지 않는다.
    await interaction.response.send_modal(KeyModal(timeout=_MODAL_TIMEOUT))


async def _submit(deps: Deps, interaction: discord.Interaction, api_key: str) -> None:
    if await _too_soon(interaction, _SUBMIT_COOLDOWN, KEY_ID):
        return
    await _show(interaction, _screen(status.loading(texts.START_LOADING)))
    result = await service.register_key(
        nexon=deps.nexon,
        cipher=deps.cipher,
        session_factory=deps.session_factory,
        discord_user_id=interaction.user.id,
        api_key=api_key.strip(),
    )
    if result.ok:
        await _sync(deps, interaction.user.id)
        await after_key(deps, interaction)
    elif result.error == service.KEY_REJECTED:
        await _show(interaction, _rejected())
    else:  # 넥슨이 답하지 못했다. 키는 저장되지 않았다
        embed = status.error(texts.BROKEN)
        await _show(interaction, _screen(embed, [start_button(texts.RETRY)]))


async def after_key(deps: Deps, interaction: discord.Interaction) -> None:
    """키가 있는 사람의 다음 화면. `불러오는 중` 을 띄운 뒤에 부른다."""
    if await stage_of(deps, interaction) is Standing.READY:
        await after_join(deps, interaction)
        return
    characters = await service.get_characters(deps.session_factory, interaction.user.id)
    await _show(interaction, await consent(deps, characters))


async def _join(deps: Deps, interaction: discord.Interaction) -> None:
    if await stage_of(deps, interaction) is Standing.NO_KEY:  # 그 사이 키를 지웠다
        await _show(interaction, key_guide())
        return
    await _show(interaction, _screen(status.loading(texts.COMPARE_LOADING)))
    await join(deps.session_factory, interaction.guild_id, interaction.user.id)
    await after_join(deps, interaction)


async def after_join(deps: Deps, interaction: discord.Interaction) -> None:
    """참여한 사람의 다음 화면 — 비교 결과. `불러오는 중` 을 띄운 뒤에 부른다."""
    from ..compare.commands import fill_compare  # 비교의 안내도 이 파일을 쓴다

    await fill_compare(deps, interaction)


async def _later(deps: Deps, interaction: discord.Interaction) -> None:
    embed = status.empty(texts.START_LATER_NOTICE)
    await _show(interaction, _screen(embed, [start_button(texts.START_JOIN)]))


# ── 입력창과 버튼 받기 ──────────────────────────────────────────────────────


class KeyModal(discord.ui.Modal, title=texts.START_KEY_MODAL):
    api_key = discord.ui.Label(
        text=texts.START_KEY_LABEL,
        description=texts.START_KEY_SAFE,
        component=discord.ui.TextInput(placeholder=texts.KEY_PLACEHOLDER, min_length=1),
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        key = self.api_key.component.value

        async def step(deps: Deps, interaction: discord.Interaction) -> None:
            await _submit(deps, interaction, key)

        await _safely(interaction, step)


_STEPS: dict[str, Step] = {
    OPEN_ID: _open,
    KEY_ID: _ask_key,
    JOIN_ID: _join,
    LATER_ID: _later,
}


async def handle_open(interaction: discord.Interaction) -> None:
    """다른 화면의 버튼에서 시작하기를 연다."""
    await _safely(interaction, _open)


async def handle_component(interaction: discord.Interaction) -> None:
    """시작하기 버튼이면 처리한다(그 외 컴포넌트는 무시). 봇이 있는 서버에서만 받는다."""
    step = _STEPS.get((interaction.data or {}).get("custom_id", ""))
    if step is None or interaction.guild_id is None or in_uninvited_guild(interaction):
        return
    await _safely(interaction, step)
