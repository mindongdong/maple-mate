"""`/소식알림`·`/소식설정`과 소식 버튼 (ADR-0031).

버튼은 고정 custom_id 라 봇이 재시작해도 동작하고(ADR-0026), 답은 모두 누른 사람만 본다(ADR-0034).
채널에 남은 옛 현황판과 옛 소식의 버튼도 여기서 답한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import discord
from discord import app_commands

from ..bot import cooldowns
from ..bot.embeds import defer, make_embed
from ..bot.scope import GUILD_CONTEXTS, GUILD_INSTALLS
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration.prompt import KeyModal
from ..registration.realm import Realm
from ..registration.service import has_personal_key
from . import broadcast, service
from .messages import Scene, around, build_position

log = logging.getLogger(__name__)

JOIN_ID, LEAVE_ID, BOARD_ID = "mm:news:join", "mm:news:leave", "mm:news:board"
_POSITION_PREFIX = "mm:news:position:"
_POSITION_IDS = {
    Realm.MAIN: f"{_POSITION_PREFIX}main",
    Realm.CHALLENGERS: f"{_POSITION_PREFIX}challengers",
}
_MODAL_TIMEOUT = 600.0
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다

_TITLE = "서버 소식"
_JOINED = "소식에 참여하고 있어요. 참여한 친구끼리만 비교해요."
_NOT_JOINED = (
    "참여하면 친구들과의 역전·추격·레벨업 소식이 채널에 올라가요."
    " 참여한 친구끼리만 비교해요."
)
_KEY_MISSING = "지금은 소식에 나오지 않아요. API 키를 등록하면 참여가 그대로 돌아와요."
_NO_CHANNEL = "지금은 소식을 올리는 채널이 없어요."
_PICK_CHANNEL = (
    "참여자만 보던 방식이 없어져 그 소식은 멈췄어요."
    " 소식을 올릴 채널에서 `/소식알림 켜기`를 실행해 주세요."
)
_MANAGER_ONLY = "소식 채널은 서버 관리 권한이 있는 사람만 바꿀 수 있어요."
_MEMBERS_ONLY_GONE = (
    "참여자만 보는 방식은 없어졌어요. 이제 소식은 채널에 공개돼요."
    " 이 채널에 올려도 괜찮으면 `공개` 옵션 없이 `/소식알림 켜기`를 실행해 주세요."
)
_IN_PRIVATE_THREAD = "비공개 스레드에서는 켤 수 없어요. 소식을 올릴 채널에서 켜 주세요."
# 카드를 파일로 보내므로 파일 첨부까지 필요하다.
_SEND_PERMISSIONS = {
    "view_channel": "채널 보기",
    "embed_links": "링크 첨부",
    "attach_files": "파일 첨부",
}

_POSITION_COOLDOWN = cooldowns.ComponentCooldown(cooldowns.SPEC_PER)
_SETTING_COOLDOWN = cooldowns.ComponentCooldown(2.0)


def _button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def message_view() -> discord.ui.View:
    """모든 소식에 붙는 버튼."""
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(_button("소식 설정", BOARD_ID))
    return view


async def _reply(interaction: discord.Interaction, text: str, **kwargs) -> None:
    """누른 본인에게만 보이는 안내."""
    await interaction.response.send_message(
        embed=make_embed(_TITLE, text), ephemeral=True, **kwargs
    )


# ── 내 참여 상태 ────────────────────────────────────────────────────────────


async def _pick_channel_notice(
    deps: Deps, interaction: discord.Interaction
) -> str | None:
    """참여자만 보던 소식이 멈춘 서버면, 서버 관리 권한자에게만 보여 줄 안내."""
    if interaction.permissions.manage_guild and await service.needs_channel(
        deps.session_factory, interaction.guild_id
    ):
        return _PICK_CHANNEL
    return None


async def _status(deps: Deps, interaction: discord.Interaction) -> dict:
    """누른 사람의 참여 상태와 버튼(본인만 보는 메시지의 내용)."""
    me = deps.session_factory, interaction.guild_id, interaction.user.id
    joined = await service.is_member(*me)
    has_key = await has_personal_key(deps.session_factory, interaction.user.id)
    lines = [_NOT_JOINED if not joined else _JOINED if has_key else _KEY_MISSING]
    if notice := await _pick_channel_notice(deps, interaction):
        lines.append(notice)
    elif not await service.enabled_channels(*me[:2]):
        lines.append(_NO_CHANNEL)

    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    if not (joined and has_key):
        view.add_item(_button("소식 참여", JOIN_ID, primary=True))
    if joined:
        view.add_item(_button("참여 취소", LEAVE_ID))
    return {"embed": make_embed(_TITLE, "\n".join(lines)), "view": view}


async def handle_settings(deps: Deps, interaction: discord.Interaction) -> None:
    await interaction.response.send_message(
        **await _status(deps, interaction), ephemeral=True
    )


async def _remove_old_board(message: discord.Message | None) -> None:
    """참여·취소 버튼이 달린 공개 메시지는 옛 현황판뿐이다. 명단이 남지 않게 지운다."""
    if message is None or message.flags.ephemeral:
        return
    try:
        await message.delete()
    except discord.HTTPException as exc:  # 그 사이 지워졌거나 볼 수 없는 채널
        log.debug("옛 현황판 삭제 생략: %s", exc)


async def _show_change(deps: Deps, interaction: discord.Interaction) -> None:
    """바뀐 참여 상태를 보여 준다. 내 상태 메시지에서 눌렀으면 그 자리에서 바꾼다."""
    if interaction.message is not None and interaction.message.flags.ephemeral:
        await interaction.response.edit_message(**await _status(deps, interaction))
        return
    await handle_settings(deps, interaction)
    await _remove_old_board(interaction.message)


class JoinModal(KeyModal, title="소식 참여 · API 키 등록"):
    """키가 없는 사람이 참여를 누르면 뜨는 입력창. 키가 등록되면 참여까지 이어서 한다."""

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await super().on_submit(interaction)
        deps: Deps = interaction.client.deps  # type: ignore[attr-defined]
        me = deps.session_factory, interaction.guild_id, interaction.user.id
        if not await has_personal_key(deps.session_factory, interaction.user.id):
            return
        await service.join(*me)
        await interaction.followup.send(
            **await _status(deps, interaction), ephemeral=True
        )
        await _remove_old_board(interaction.message)


async def handle_join(deps: Deps, interaction: discord.Interaction) -> None:
    me = deps.session_factory, interaction.guild_id, interaction.user.id
    if not await has_personal_key(deps.session_factory, interaction.user.id):
        await interaction.response.send_modal(JoinModal(timeout=_MODAL_TIMEOUT))
        return
    await service.join(*me)
    await _show_change(deps, interaction)


async def handle_leave(deps: Deps, interaction: discord.Interaction) -> None:
    me = deps.session_factory, interaction.guild_id, interaction.user.id
    await service.leave(*me)
    await _show_change(deps, interaction)


# ── 내 위치 ─────────────────────────────────────────────────────────────────


async def handle_position(
    deps: Deps, interaction: discord.Interaction, realm: Realm
) -> None:
    """옛 소식의 `내 위치` — 누른 사람과 바로 위·아래 친구의 카드를 본인에게만 보여 준다."""
    guild = interaction.guild
    targets, names = await broadcast.member_targets(deps, guild, realm)
    mine = next(
        (t.ocid for t in targets if t.discord_user_id == interaction.user.id), None
    )
    if mine is None or len(targets) < broadcast.MIN_MEMBERS:
        _POSITION_COOLDOWN.reset(interaction)
        if mine is not None:
            await _reply(interaction, "아직 비교할 친구가 없어요.")
            return
        await _reply(
            interaction,
            f"{realm.value} 소식에 참여하면 내 위치를 볼 수 있어요."
            " 소식 설정에서 참여를 눌러 주세요.",
        )
        return

    await defer(interaction, ephemeral=True)
    now = datetime.now(KST)
    current = await service.fetch_current(deps, targets)
    if mine not in current:
        _POSITION_COOLDOWN.reset(interaction)
        await interaction.followup.send(
            embed=make_embed(
                _TITLE, "넥슨에서 기록을 받지 못했어요. 잠시 후 눌러 주세요."
            ),
            ephemeral=True,
        )
        return
    # 이번에 조회하지 못한 친구는 직전 값으로 순위 자리를 지킨다.
    prev, _ = await service.load_state(deps.session_factory, guild.id, realm)
    roster = {ocid: entry for ocid, entry in prev.items() if ocid in names}
    roster |= {ocid: c.entry for ocid, c in current.items()}
    scene = Scene(realm=realm, names=names, current=current, roster=roster, now=now)
    weekly: dict[str, float] = {}
    for ocid in around(roster, mine):
        before = await service.progress_on(deps, ocid, now.date() - timedelta(days=7))
        if before is not None:
            weekly[ocid] = max(roster[ocid].progress - before, 0.0)
    message = await build_position(deps.nexon, mine, scene, weekly)
    await interaction.followup.send(
        embed=message.embed,
        files=message.to_files(),
        view=message_view(),
        ephemeral=True,
    )


# ── 버튼 라우팅 ─────────────────────────────────────────────────────────────


async def handle_component(interaction: discord.Interaction) -> None:
    """소식 버튼이면 처리한다(그 외 컴포넌트는 무시)."""
    custom_id = (interaction.data or {}).get("custom_id", "")
    if not custom_id.startswith("mm:news:") or interaction.guild is None:
        return
    deps: Deps = interaction.client.deps  # type: ignore[attr-defined]
    is_position = custom_id.startswith(_POSITION_PREFIX)
    cooldown = _POSITION_COOLDOWN if is_position else _SETTING_COOLDOWN
    retry_after = cooldown.retry_after(interaction)
    if retry_after is not None:
        await interaction.response.send_message(
            embed=cooldowns.cooldown_embed(retry_after), ephemeral=True
        )
        return
    if is_position:
        realm = next(r for r, cid in _POSITION_IDS.items() if cid == custom_id)
        await handle_position(deps, interaction, realm)
        if notice := await _pick_channel_notice(deps, interaction):
            await interaction.followup.send(
                embed=make_embed(_TITLE, notice), ephemeral=True
            )
    elif custom_id == JOIN_ID:
        await handle_join(deps, interaction)
    elif custom_id == LEAVE_ID:
        await handle_leave(deps, interaction)
    elif custom_id == BOARD_ID:
        await handle_settings(deps, interaction)


# ── 명령 ────────────────────────────────────────────────────────────────────


def _missing_permissions(interaction: discord.Interaction) -> list[str]:
    """소식을 보내는 데 부족한 봇 권한(디스코드 한국어 이름)."""
    needed = dict(_SEND_PERMISSIONS)
    if isinstance(interaction.channel, discord.Thread):
        needed["send_messages_in_threads"] = "스레드에서 메시지 보내기"
    else:
        needed["send_messages"] = "메시지 보내기"
    granted = interaction.app_permissions
    return [label for name, label in needed.items() if not getattr(granted, name)]


async def handle_enable(deps: Deps, interaction: discord.Interaction) -> None:
    """이 채널을 소식 채널로 고른다. 전에 켠 다른 채널은 꺼진다."""
    if not interaction.permissions.manage_guild:
        await _reply(interaction, _MANAGER_ONLY)
        return
    # 디스코드에 남은 옛 명령의 `공개: 참여자만`. 모르는 옵션은 무시되므로 그냥 두면 공개로 켜진다.
    if interaction.namespace.공개 == "members":
        await _reply(interaction, _MEMBERS_ONLY_GONE)
        return
    if interaction.channel.type is discord.ChannelType.private_thread:
        await _reply(interaction, _IN_PRIVATE_THREAD)
        return
    missing = _missing_permissions(interaction)
    if missing:
        await _reply(
            interaction,
            f"메이트에게 권한이 더 필요해요: **{', '.join(missing)}**\n"
            "메이트의 권한을 추가한 뒤 다시 켜 주세요.",
        )
        return
    await service.enable_channel(
        deps.session_factory, interaction.guild_id, interaction.channel_id
    )
    await interaction.response.send_message(
        embed=make_embed(
            _TITLE,
            "이제 이 채널에 역전·추격·레벨업 소식을 올려요."
            " 참여한 친구끼리만 비교해요.",
        ),
        view=message_view(),
    )


async def handle_disable(deps: Deps, interaction: discord.Interaction) -> None:
    if not interaction.permissions.manage_guild:
        await _reply(interaction, _MANAGER_ONLY)
        return
    if not await service.disable_channel(
        deps.session_factory, interaction.guild_id, interaction.channel_id
    ):
        await _reply(interaction, "이 채널은 소식을 받고 있지 않았어요.")
        return
    await interaction.response.send_message(
        embed=make_embed(
            _TITLE,
            "이제 이 채널에 소식을 보내지 않아요. `/소식알림 켜기`로 다시 켤 수 있어요.",
        )
    )


def setup(bot: discord.Client) -> None:
    """`/소식알림 켜기·끄기`, `/소식설정` 을 트리에 등록."""
    deps: Deps = bot.deps  # type: ignore[attr-defined]
    tree: app_commands.CommandTree = bot.tree  # type: ignore[attr-defined]

    group = app_commands.Group(
        name="소식알림",
        description="참여한 친구들의 역전·추격·레벨업 소식을 이 채널에 보냅니다.",
        allowed_installs=GUILD_INSTALLS,
        allowed_contexts=GUILD_CONTEXTS,
        # 디스코드 설정에서 서버가 바꿀 수 있는 값이라 실행할 때도 확인한다.
        default_permissions=discord.Permissions(manage_guild=True),
    )

    @group.command(
        name="켜기",
        description="서버 소식을 이 채널에 올립니다. 다른 채널에 켠 소식은 꺼집니다.",
    )
    @cooldowns.settings_cooldown()
    async def on(interaction: discord.Interaction) -> None:
        await handle_enable(deps, interaction)

    @group.command(name="끄기", description="이 채널의 서버 소식을 끕니다.")
    @cooldowns.settings_cooldown()
    async def off(interaction: discord.Interaction) -> None:
        await handle_disable(deps, interaction)

    tree.add_command(group)

    @tree.command(
        name="소식설정",
        description="서버 소식 참여 상태를 보고 참여하거나 취소합니다. 본인에게만 보여요.",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @cooldowns.settings_cooldown()
    async def settings(interaction: discord.Interaction) -> None:
        await handle_settings(deps, interaction)
