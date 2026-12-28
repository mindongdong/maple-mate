"""`/소식알림`·`/소식설정`과 소식 버튼 (ADR-0031).

설정은 채널이 함께 보는 참여 현황판 하나로 끝낸다. 버튼은 고정 custom_id 라 봇이 재시작해도
동작하고(ADR-0026), 누른 사람에게만 적용된다. 본인에게만 보이는 것은 등록 입력창과 안내뿐이다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from datetime import datetime, timedelta

import discord
from discord import app_commands

from ..bot import cooldowns
from ..bot.embeds import defer, make_embed
from ..bot.scope import GUILD_CONTEXTS, GUILD_INSTALLS
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration.prompt import NicknameModal
from ..registration.realm import CHALLENGERS_ENABLED, Realm
from ..registration.service import get_characters, get_targets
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
_NOT_READY = "서버 소식은 아직 준비 중이에요. 조금만 기다려 주세요."
_NOT_ENABLED = "이 채널은 소식을 받고 있지 않아요. `/소식알림 켜기`로 먼저 켜 주세요."
_TEXT_ONLY = "참여자만 보기는 일반 텍스트 채널에서만 켤 수 있어요."
_ADMIN_NOTE = "스레드 관리 권한이 있는 서버 관리자는 참여하지 않아도 볼 수 있어요."
_IN_THREAD_ONLY = (
    "이 채널의 소식은 참여자만 봐요. `메이트 소식` 스레드에서 눌러 주세요."
)
_THREAD_FAILED = (
    "참여자 전용 스레드를 만들지 못해서 지금은 소식을 보낼 수 없어요."
    " 메이트의 스레드 권한을 확인한 뒤 다시 켜 주세요."
)
# 카드를 파일로 보내므로 파일 첨부까지 필요하다.
_SEND_PERMISSIONS = {
    "view_channel": "채널 보기",
    "embed_links": "링크 첨부",
    "attach_files": "파일 첨부",
}
_THREAD_PERMISSIONS = {
    "create_private_threads": "비공개 스레드 만들기",
    "send_messages_in_threads": "스레드에서 메시지 보내기",
    "manage_threads": "스레드 관리하기",
}

_POSITION_COOLDOWN = cooldowns.ComponentCooldown(300.0)  # 공개 메시지라 5분에 한 번
_SETTING_COOLDOWN = cooldowns.ComponentCooldown(2.0)
# 서버별 잠금 — 동시에 눌러도 옛 명단이 새 현황판을 덮어쓰지 않게 한다(단일 프로세스 전제).
_BOARD_LOCKS: defaultdict[int, asyncio.Lock] = defaultdict(asyncio.Lock)


def _button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


def message_view(realm: Realm) -> discord.ui.View:
    """모든 소식에 붙는 버튼. 내 위치는 그 소식의 realm 순위를 보여 준다."""
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(_button("내 위치", _POSITION_IDS[realm]))
    view.add_item(_button("소식 설정", BOARD_ID))
    return view


def board_view() -> discord.ui.View:
    view = discord.ui.View(timeout=_VIEW_TIMEOUT)
    view.add_item(_button("소식 참여", JOIN_ID, primary=True))
    view.add_item(_button("참여 취소", LEAVE_ID))
    return view


async def _reply(interaction: discord.Interaction, text: str, **kwargs) -> None:
    """누른 본인에게만 보이는 안내."""
    await interaction.response.send_message(
        embed=make_embed(_TITLE, text), ephemeral=True, **kwargs
    )


# ── 참여 현황판 ─────────────────────────────────────────────────────────────


async def build_board(
    deps: Deps, guild: discord.Guild, *, private: bool
) -> discord.Embed:
    """채널이 함께 보는 참여 명단. 참여하지 않은 사람은 드러내지 않는다."""
    user_ids = await service.member_ids(deps.session_factory, guild.id)
    names = broadcast.member_names(guild, user_ids)
    lines = [
        "경험치 순위가 바뀌거나 격차가 크게 움직이면 알려 드려요.",
        "**참여를 누른 친구끼리만** 비교해요.",
        "",
    ]
    counts = []
    for realm in Realm if CHALLENGERS_ENABLED else (Realm.MAIN,):
        targets = (
            await get_targets(
                deps.session_factory, guild.id, user_ids=list(names), realm=realm
            )
            if names
            else []
        )
        counts.append(len(targets))
        joined = ", ".join(
            discord.utils.escape_markdown(names[t.discord_user_id]) for t in targets
        )
        lines.append(f"**{realm.value}** {joined or '아직 없음'}")
    if max(counts) < broadcast.MIN_MEMBERS:
        lines += ["", "같은 서버 구분에 두 명이 모이면 비교를 시작해요."]
    if private:
        lines += [
            "",
            f"소식은 참여자만 보는 스레드에 올라가요. {_ADMIN_NOTE}"
            " 다른 채널에서 소식을 켜면 그 채널에도 올라가요.",
        ]
    return make_embed(
        "서버 소식 참여 현황",
        "\n".join(lines)[:4000],
        footer="버튼은 누른 사람에게만 적용돼요",
    )


async def _channel_setting(
    deps: Deps, interaction: discord.Interaction
) -> service.NewsChannel | None:
    """누른 곳의 소식 설정. 비공개 스레드 안이면 그 스레드의 원래 채널 것을 찾는다."""
    here = interaction.channel_id
    for channel in await service.enabled_channels(
        deps.session_factory, interaction.guild_id
    ):
        if here in (channel.channel_id, channel.thread_id):
            return channel
    return None


async def _post_board(
    deps: Deps, interaction: discord.Interaction, setting: service.NewsChannel
) -> None:
    """현황판을 새로 올리고, 채널에 있던 이전 현황판은 지운다."""
    embed = await build_board(deps, interaction.guild, private=setting.private)
    await interaction.response.send_message(embed=embed, view=board_view())
    if interaction.channel_id != setting.channel_id:
        return  # 스레드 안에서 연 것은 채널의 현황판을 바꾸지 않는다
    message = await interaction.original_response()
    async with _BOARD_LOCKS[setting.guild_id]:
        current = await _channel_setting(deps, interaction)
        old_id = current.board_message_id if current else setting.board_message_id
        await service.update_channel(
            deps.session_factory,
            setting.guild_id,
            setting.channel_id,
            news_board_message_id=message.id,
        )
        try:
            if old_id is not None:
                await interaction.channel.get_partial_message(old_id).delete()
        except discord.HTTPException as exc:
            log.debug("이전 현황판 삭제 생략: %s", exc)
        # 올리는 사이에 누가 참여·취소했으면 맞춘다.
        latest = await build_board(deps, interaction.guild, private=setting.private)
        if latest != embed:
            await _edit_board(message, latest)


async def _edit_board(message, embed: discord.Embed) -> None:
    try:
        await message.edit(embed=embed, view=board_view())
    except discord.HTTPException as exc:  # 그 사이 지워졌거나 볼 수 없는 채널
        log.debug("현황판 수정 생략: %s", exc)


async def _sync_threads(
    deps: Deps, interaction: discord.Interaction, *, present: bool
) -> None:
    """참여·취소에 맞춰 이 서버의 비공개 스레드에 초대하거나 내보낸다."""
    for channel in await service.enabled_channels(
        deps.session_factory, interaction.guild_id
    ):
        if channel.thread_id is None or (present and not channel.private):
            continue
        thread, _ = await broadcast.find_thread(interaction.client, channel.thread_id)
        if thread is not None:
            await broadcast.set_thread_member(
                thread, interaction.user.id, present=present
            )


async def _refresh_boards(deps: Deps, interaction: discord.Interaction) -> None:
    """누른 현황판과, 이 서버에서 소식을 켠 모든 채널의 현황판을 그 자리에서 고친다."""
    guild, clicked = interaction.guild, interaction.message
    async with _BOARD_LOCKS[interaction.guild_id]:
        boards = {
            private: await build_board(deps, guild, private=private)
            for private in (False, True)
        }
        here = await _channel_setting(deps, interaction)
        await _edit_board(clicked, boards[here is not None and here.private])
        for channel in await service.enabled_channels(deps.session_factory, guild.id):
            place = interaction.client.get_channel(channel.channel_id)
            if channel.board_message_id in (None, clicked.id) or place is None:
                continue
            board = place.get_partial_message(channel.board_message_id)
            await _edit_board(board, boards[channel.private])


class JoinModal(NicknameModal, title="캐릭터 등록"):
    """등록하지 않은 사람이 참여를 누르면 뜨는 입력창. 등록되면 참여까지 이어서 한다."""

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await super().on_submit(interaction)
        deps: Deps = interaction.client.deps  # type: ignore[attr-defined]
        if await get_characters(
            deps.session_factory, interaction.guild_id, interaction.user.id
        ):
            await _join(deps, interaction)


async def _join(deps: Deps, interaction: discord.Interaction) -> None:
    await service.join(deps.session_factory, interaction.guild_id, interaction.user.id)
    await _sync_threads(deps, interaction, present=True)
    await _refresh_boards(deps, interaction)


async def handle_join(deps: Deps, interaction: discord.Interaction) -> None:
    characters = await get_characters(
        deps.session_factory, interaction.guild_id, interaction.user.id
    )
    if not characters:
        await interaction.response.send_modal(JoinModal(timeout=_MODAL_TIMEOUT))
        return
    await interaction.response.defer()  # 새 메시지 없이 현황판만 바꾼다
    await _join(deps, interaction)


async def handle_leave(deps: Deps, interaction: discord.Interaction) -> None:
    await interaction.response.defer()
    await service.leave(deps.session_factory, interaction.guild_id, interaction.user.id)
    await _sync_threads(deps, interaction, present=False)
    await _refresh_boards(deps, interaction)


# ── 내 위치 ─────────────────────────────────────────────────────────────────


async def handle_position(
    deps: Deps, interaction: discord.Interaction, realm: Realm
) -> None:
    """누른 사람과 바로 위·아래 친구의 카드를 채널에 올린다."""
    guild = interaction.guild
    setting = await _channel_setting(deps, interaction)
    if setting is None or (
        setting.private and interaction.channel_id != setting.thread_id
    ):
        # 전에 올린 소식의 버튼이라도, 지금 공개하지 않는 채널에는 올리지 않는다.
        _POSITION_COOLDOWN.reset(interaction)
        await _reply(interaction, _NOT_ENABLED if setting is None else _IN_THREAD_ONLY)
        return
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

    await defer(interaction)
    now = datetime.now(KST)
    current = await service.fetch_current(deps, targets)
    if mine not in current:
        _POSITION_COOLDOWN.reset(interaction)
        await interaction.followup.send(
            embed=make_embed(
                _TITLE, "넥슨에서 기록을 받지 못했어요. 잠시 후 눌러 주세요."
            )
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
        embed=message.embed, files=message.to_files(), view=message_view(realm)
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
    elif custom_id == JOIN_ID:
        await handle_join(deps, interaction)
    elif custom_id == LEAVE_ID:
        await handle_leave(deps, interaction)
    elif custom_id == BOARD_ID:
        await handle_settings(deps, interaction)


# ── 명령 ────────────────────────────────────────────────────────────────────


async def handle_settings(deps: Deps, interaction: discord.Interaction) -> None:
    setting = await _channel_setting(deps, interaction)
    if setting is None:
        await _reply(interaction, _NOT_ENABLED)
        return
    await _post_board(deps, interaction, setting)


def _missing_permissions(
    interaction: discord.Interaction, *, private: bool
) -> list[str]:
    """소식을 보내는 데 부족한 봇 권한(디스코드 한국어 이름)."""
    needed = dict(_SEND_PERMISSIONS)
    if private:
        needed |= _THREAD_PERMISSIONS
    elif isinstance(interaction.channel, discord.Thread):
        name = "send_messages_in_threads"
        needed[name] = _THREAD_PERMISSIONS[name]
    else:
        needed["send_messages"] = "메시지 보내기"
    granted = interaction.app_permissions
    return [label for name, label in needed.items() if not getattr(granted, name)]


async def handle_enable(
    deps: Deps, interaction: discord.Interaction, *, private: bool
) -> None:
    if not deps.config.news_enabled:
        await _reply(interaction, _NOT_READY)
        return
    guild_id, channel_id = interaction.guild_id, interaction.channel_id
    channel_type = interaction.channel.type
    if private and channel_type is not discord.ChannelType.text:
        await _reply(interaction, _TEXT_ONLY)
        return
    if await service.is_news_thread(deps.session_factory, guild_id, channel_id):
        await _reply(
            interaction, "여기는 참여자 전용 소식 스레드예요. 원래 채널에서 켜 주세요."
        )
        return
    missing = _missing_permissions(interaction, private=private)
    if missing:
        hint = (
            "서버 관리자에게 권한을 부탁하거나, `공개: 채널 전체`로 켜 주세요."
            if private
            else "서버 관리자에게 권한을 부탁해 주세요."
        )
        await _reply(
            interaction,
            f"메이트에게 권한이 더 필요해요: **{', '.join(missing)}**\n{hint}",
        )
        return
    await service.enable_channel(
        deps.session_factory, guild_id, channel_id, private=private
    )
    setting = await _channel_setting(deps, interaction)
    await _post_board(deps, interaction, setting)
    if private:
        await _open_thread(deps, interaction, setting)


async def _open_thread(
    deps: Deps, interaction: discord.Interaction, setting: service.NewsChannel
) -> None:
    """참여자 전용 스레드를 준비한다. 전에 쓰던 스레드가 있으면 인원만 맞춰 이어 쓴다."""
    members = await service.member_ids(deps.session_factory, setting.guild_id)
    if setting.thread_id is not None:
        thread, gone = await broadcast.find_thread(
            interaction.client, setting.thread_id
        )
        if thread is not None:
            await broadcast.align_thread(thread, members)
        if not gone:
            return
    try:
        await broadcast.create_thread(deps, interaction.channel, members)
    except discord.HTTPException as exc:  # 다음 소식 때 다시 만들어 본다
        log.warning("소식 스레드 생성 실패 (channel=%s): %s", setting.channel_id, exc)
        await interaction.followup.send(
            embed=make_embed(_TITLE, _THREAD_FAILED), ephemeral=True
        )


async def handle_disable(deps: Deps, interaction: discord.Interaction) -> None:
    setting = await _channel_setting(deps, interaction)
    if setting is None:
        await _reply(interaction, "이 채널은 소식을 받고 있지 않았어요.")
        return
    await service.disable_channel(
        deps.session_factory, setting.guild_id, setting.channel_id
    )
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
    )

    @group.command(
        name="켜기", description="이 채널에 서버 소식을 켭니다 (권한 불필요)."
    )
    @app_commands.rename(visibility="공개")
    @app_commands.describe(
        visibility="소식을 볼 사람 (참여자만 = 비공개 스레드) · 미지정 시 채널 전체"
    )
    @app_commands.choices(
        visibility=[
            app_commands.Choice(name="채널 전체", value="channel"),
            app_commands.Choice(name="참여자만", value="members"),
        ]
    )
    @cooldowns.settings_cooldown()
    async def on(
        interaction: discord.Interaction,
        visibility: app_commands.Choice[str] | None = None,
    ) -> None:
        private = visibility is not None and visibility.value == "members"
        await handle_enable(deps, interaction, private=private)

    @group.command(
        name="끄기", description="이 채널의 서버 소식을 끕니다 (권한 불필요)."
    )
    @cooldowns.settings_cooldown()
    async def off(interaction: discord.Interaction) -> None:
        await handle_disable(deps, interaction)

    tree.add_command(group)

    @tree.command(
        name="소식설정",
        description="서버 소식 참여 현황판을 채널에 올립니다. 여기서 참여하거나 취소해요.",
    )
    @app_commands.allowed_installs(guilds=True, users=False)
    @app_commands.allowed_contexts(guilds=True, dms=False, private_channels=False)
    @cooldowns.settings_cooldown()
    async def settings(interaction: discord.Interaction) -> None:
        await handle_settings(deps, interaction)
