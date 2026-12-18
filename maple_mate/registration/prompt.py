"""등록 버튼과 입력창 (ADR-0026) — 등록 명령을 직접 입력하지 않고 등록한다.

안내 문구가 `/캐릭터등록`·`/키등록` 을 가리키면 그 명령을 대신하는 버튼을 붙인다
(`with_register_prompt`). 버튼은 입력창(모달)을 띄우고, 제출은 기존 등록 핸들러
(`handle_character_register`·`handle_key_register`)로 그대로 넘긴다 — 검증·응답 문구는 한 곳.

버튼은 고정 custom_id 의 콜백 없는 버튼이고, 클릭은 봇의 `on_interaction` 이
`handle_component` 로 넘긴다. 그래서 어느 뷰·메시지에 붙여도, 뷰가 만료돼도, 봇이 재시작해도
동작한다. discord.py 의 DynamicItem 을 쓰지 않는 이유: 뷰가 만료·중단될 때 같은 뷰에 일반
버튼이 섞여 있으면 DynamicItem 등록이 전역에서 지워져 이후 클릭이 전부 실패한다(ADR-0026).
"""

from __future__ import annotations

import discord

from ..bot import cooldowns
from ..bot.embeds import make_embed

_NICKNAME_COMMAND = "`/캐릭터등록`"
_KEY_COMMAND = "`/키등록`"
NICKNAME_BUTTON_ID = "mm:register:nickname"
KEY_BUTTON_ID = "mm:register:key"
_MODAL_TIMEOUT = 600.0  # 닫고 제출하지 않은 입력창이 봇 메모리에 남지 않게 한다
# 안내 뷰도 같은 이유로 만료시킨다 — timeout 없는 뷰는 메시지마다 봇에 영구히 남는다.
# 버튼 클릭은 뷰가 아니라 `on_interaction` 이 받으므로 만료 뒤에도 그대로 동작한다.
_PROMPT_VIEW_TIMEOUT = 900.0

# 슬래시 `/캐릭터등록`·`/키등록` 과 같은 간격(설정류 5초) — 입력창 제출마다 넥슨 검증 콜이 나간다.
_SUBMIT_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SETTINGS_PER)


async def _on_cooldown(interaction: discord.Interaction) -> bool:
    retry_after = _SUBMIT_COOLDOWN.retry_after(interaction)
    if retry_after is None:
        return False
    await interaction.response.send_message(
        embed=cooldowns.cooldown_embed(retry_after), ephemeral=True
    )
    return True


class NicknameModal(discord.ui.Modal, title="캐릭터 등록"):
    nickname: discord.ui.TextInput = discord.ui.TextInput(
        label="메이플 닉네임", min_length=1, max_length=12
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from .commands import handle_character_register  # 순환 import 회피

        if await _on_cooldown(interaction):
            return
        await handle_character_register(
            interaction.client.deps,  # type: ignore[attr-defined]
            interaction,
            self.nickname.value,
        )


class KeyModal(discord.ui.Modal, title="API 키 등록"):
    api_key: discord.ui.TextInput = discord.ui.TextInput(
        label="넥슨 개인 API 키",
        placeholder="넥슨 Open API에서 발급한 키를 붙여 넣어 주세요",
        min_length=1,
    )

    async def on_submit(self, interaction: discord.Interaction) -> None:
        from .commands import handle_key_register  # 순환 import 회피

        if await _on_cooldown(interaction):
            return
        await handle_key_register(
            interaction.client.deps,  # type: ignore[attr-defined]
            interaction,
            self.api_key.value,
        )


async def handle_component(interaction: discord.Interaction) -> None:
    """등록 버튼 클릭이면 해당 입력창을 띄운다(그 외 컴포넌트는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id")
    if custom_id == NICKNAME_BUTTON_ID:
        await interaction.response.send_modal(NicknameModal(timeout=_MODAL_TIMEOUT))
    elif custom_id == KEY_BUTTON_ID:
        await interaction.response.send_modal(KeyModal(timeout=_MODAL_TIMEOUT))


def _nickname_button() -> discord.ui.Button:
    return discord.ui.Button(
        label="닉네임으로 등록",
        style=discord.ButtonStyle.success,
        custom_id=NICKNAME_BUTTON_ID,
    )


def _key_button(label: str = "API 키 등록") -> discord.ui.Button:
    return discord.ui.Button(
        label=label, style=discord.ButtonStyle.primary, custom_id=KEY_BUTTON_ID
    )


def add_register_buttons(view: discord.ui.View, text: str) -> bool:
    """문구가 가리키는 등록 명령의 버튼을 view 에 붙인다. 붙였으면 True.

    `/캐릭터등록` 안내 = 닉네임 등록 + 키로 한 번에(키 등록 직후 계정 캐릭터를 가져오므로 대안 경로).
    `/키등록` 만 가리키면 키 버튼만.
    """
    if _NICKNAME_COMMAND in text:
        view.add_item(_nickname_button())
        view.add_item(_key_button("API 키로 한 번에"))
        return True
    if _KEY_COMMAND in text:
        view.add_item(_key_button())
        return True
    return False


def with_register_prompt(text: str) -> dict[str, discord.ui.View]:
    """send 계열에 펼쳐 넣는 kwargs — 등록 안내 문구면 `{"view": 버튼 뷰}`, 아니면 `{}`."""
    view = discord.ui.View(timeout=_PROMPT_VIEW_TIMEOUT)
    return {"view": view} if add_register_buttons(view, text) else {}


async def send_register_prompt(interaction: discord.Interaction, text: str) -> None:
    """공개 결과와 별개로, 실행한 본인에게만 등록 안내 + 버튼을 보낸다(등록 안내 문구일 때만)."""
    prompt = with_register_prompt(text)
    if prompt:
        await interaction.followup.send(
            embed=make_embed("등록 안내", text), ephemeral=True, **prompt
        )


async def prompt_self_if_missing(interaction: discord.Interaction, missing) -> None:
    """지정 대상에 실행자 본인이 미등록으로 들어 있으면 본인에게만 등록 안내를 보낸다.

    `내 스펙` 버튼·`나와 비교` 메뉴처럼 본인을 대상으로 넣는 진입점에서, 공개 결과의
    '조회 실패' 줄만으로는 등록까지 이어지지 않기 때문이다(ADR-0028).
    """
    for outcome in missing:
        if outcome.target.discord_user_id == interaction.user.id and outcome.error:
            await send_register_prompt(interaction, outcome.error)
            return
