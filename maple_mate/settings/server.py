"""서버 설정 `mm:server:*` — 소식, 공지, 썬데이를 올릴 채널 고르기와 주간 경험치 그래프 켜고 끄기
(ADR-0034 결정 14·15, #110, #111, #269). 채널을 고르라는 안내(`notices.py`)의 메뉴와 버튼도 받는다(#273).

소식 채널 메뉴는 채널에 공개된 환영 메시지에도 있어 누구나 누를 수 있다. 그래서 누를 때마다 서버 관리 권한과
채널을 확인하고, 답은 누른 사람만 본다.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Sequence
from contextlib import suppress

import discord

from ..bot import cooldowns, status, texts
from ..bot.embeds import Mate, make_embed
from ..bot.scope import in_uninvited_guild
from ..dependencies import Deps
from ..news import service as news
from ..notification import service as notification
from ..onboarding.start import (
    SETTINGS_ID,
    _button,
    _screen,
    _show,
    _switch,
    start_button,
)

log = logging.getLogger(__name__)

PREFIX = "mm:server:"
HOME_ID = "mm:server:home"
NEWS_ID = "mm:server:news"
QUIET_ID = "mm:server:quiet"
_GRAPH_ID = "mm:server:graph:"
_GRAPH = {f"{_GRAPH_ID}on": True, f"{_GRAPH_ID}off": False}

# 채널에 올리는 데 필요한 봇 권한과 디스코드의 한국어 이름. 소식은 그림 파일이라 파일 첨부까지 든다.
SEND_PERMISSIONS = {
    "view_channel": "채널 보기",
    "send_messages": "메시지 보내기",
    "embed_links": "링크 첨부",
    "attach_files": "파일 첨부",
}
_CHANNEL_TYPES = [discord.ChannelType.text, discord.ChannelType.news]

# 종류마다 따로 센다 — 세 메뉴를 이어서 고를 수 있게
_COOLDOWNS = {
    f"{PREFIX}{kind}": cooldowns.ComponentCooldown(2.0) for kind in texts.SERVER_KINDS
}


def missing_permissions(
    channel: discord.abc.GuildChannel,
    me: discord.Member,
    needed: Collection[str] = tuple(SEND_PERMISSIONS),
) -> list[str]:
    """그 채널에서 봇에게 부족한 권한의 이름."""
    granted = channel.permissions_for(me)
    return [SEND_PERMISSIONS[name] for name in needed if not getattr(granted, name)]


def _picker(kind: str, *, current: Sequence[int] = ()) -> discord.ui.ChannelSelect:
    """서버 설정의 채널 메뉴. 비우면 꺼진다. current = 미리 골라 둘 채널."""
    return discord.ui.ChannelSelect(
        custom_id=f"{PREFIX}{kind}",
        placeholder=texts.SERVER_PICK.format(kind=texts.SERVER_KINDS[kind]),
        channel_types=_CHANNEL_TYPES,
        min_values=0,
        default_values=[
            discord.SelectDefaultValue(
                id=channel_id, type=discord.SelectDefaultValueType.channel
            )
            for channel_id in current
        ],
    )


def news_select() -> discord.ui.ChannelSelect:
    """소식 채널을 고르는 메뉴. 어느 메시지에 붙여도 된다."""
    return discord.ui.ChannelSelect(
        custom_id=NEWS_ID,
        placeholder=texts.SERVER_NEWS_PICK,
        channel_types=_CHANNEL_TYPES,
    )


def quiet_button() -> discord.ui.Button:
    """소식을 쓰지 않는 서버로 정하는 버튼. 채널을 고르라는 안내가 더 나오지 않는다."""
    return _button(texts.SERVER_QUIET, QUIET_ID, primary=False)


def _channel(guild: discord.Guild, value: int) -> discord.abc.GuildChannel | None:
    """이 서버의 글 채널이나 공지 채널. 아니면 None."""
    channel = guild.get_channel(value)
    return channel if channel and channel.type in _CHANNEL_TYPES else None


def _picked(interaction: discord.Interaction) -> discord.abc.GuildChannel | None:
    """고른 채널. 이 서버의 글 채널이나 공지 채널이 아니면 None."""
    try:
        (value,) = interaction.data["values"]
        return _channel(interaction.guild, int(value))
    except ValueError:  # 하나가 아니거나 숫자가 아니다
        return None


# ── 서버 설정 칸 ────────────────────────────────────────────────────────────


async def _channels(deps: Deps, guild_id: int) -> dict[str, list[int]]:
    """종류 → 지금 켜진 채널. 옛 설정이면 여러 곳일 수 있다."""
    sf = deps.session_factory
    return {
        "news": [channel for _, channel in await news.enabled_channels(sf, guild_id)],
        "notice": await notification.alert_channels(
            sf, guild_id, notification.KIND_NOTICE
        ),
        "sunday": await notification.alert_channels(
            sf, guild_id, notification.KIND_SUNDAY
        ),
    }


async def _panel(deps: Deps, guild: discord.Guild) -> dict:
    """종류마다 지금 채널과 메뉴. 한 곳에 켜졌으면 메뉴에 골라져 있고, 여러 곳이면 비워 둔다."""
    now = await _channels(deps, guild.id)
    lines, items = [texts.SERVER_GUIDE, ""], []
    for kind, label in texts.SERVER_KINDS.items():
        on = now[kind]
        places = ", ".join(f"<#{channel}>" for channel in on) or texts.SERVER_NONE
        lines.append(f"**{label}**　{places}")
        # 지워진 채널이나 스레드를 미리 고르면 디스코드가 메시지를 거절한다
        known = len(on) == 1 and _channel(guild, on[0]) is not None
        items.append(_picker(kind, current=on if known else ()))
    if await news.needs_channel(deps.session_factory, guild.id):
        lines += ["", texts.SERVER_PICK_AGAIN]
    if await news.is_stopped(deps.session_factory, guild.id):
        lines += ["", texts.NEWS_STOPPED]
    on, _ = await news.graph_state(deps.session_factory, guild.id)
    items.append(_switch(texts.SERVER_GRAPH, _GRAPH_ID.rstrip(":"), on))
    embed = make_embed(texts.SERVER_TITLE, "\n".join(lines))
    return _screen(embed, [*items, _back(SETTINGS_ID)])


def _back(custom_id: str) -> discord.ui.Button:
    return _button(texts.ME_BACK, custom_id, primary=False)


async def _save(deps: Deps, guild_id: int, kind: str, channel_id: int | None) -> None:
    """그 종류를 이 채널 한 곳에만 켠다. None 이면 끈다."""
    sf = deps.session_factory
    if kind != "news":
        await notification.set_alert_channel(sf, guild_id, kind, channel_id)
    elif channel_id is None:
        await news.disable_channel(sf, guild_id)
    else:
        await news.enable_channel(sf, guild_id, channel_id)


async def _pick(
    deps: Deps, interaction: discord.Interaction, kind: str, *, in_panel: bool
) -> dict:
    """확인하고 저장한 뒤 보여 줄 화면. 환영 메시지에서 골랐으면 확인 한 줄, 아니면 서버 설정 칸이다."""
    guild = interaction.guild
    again = [_picker(kind), _back(HOME_ID)] if in_panel else [news_select()]
    retry_after = _COOLDOWNS[f"{PREFIX}{kind}"].retry_after(interaction)
    if retry_after is not None:
        return _screen(cooldowns.cooldown_embed(retry_after), again)
    if in_panel and not interaction.data.get("values"):
        await _save(deps, guild.id, kind, None)
        return await _panel(deps, guild)
    channel = _picked(interaction)
    if channel is None:
        return _screen(status.error(texts.SERVER_WRONG_CHANNEL), again)
    if missing := missing_permissions(channel, guild.me):
        text = texts.SERVER_NEED_PERMISSIONS.format(
            channel=channel.mention, missing=", ".join(missing)
        )
        return _screen(status.error(text, mate=Mate.STUCK), again)
    await _save(deps, guild.id, kind, channel.id)
    if in_panel:
        return await _panel(deps, guild)
    text = texts.SERVER_NEWS_SAVED.format(channel=channel.mention)
    return _screen(status.empty(text), [start_button()])


async def handle_component(interaction: discord.Interaction) -> None:
    """서버 설정의 버튼과 메뉴면 처리한다(그 외 컴포넌트는 무시). 권한은 누를 때마다 본다."""
    from ..news import newcomer  # 비교의 안내도 이 파일을 쓴다

    custom_id = (interaction.data or {}).get("custom_id") or ""
    if custom_id not in (HOME_ID, QUIET_ID, *_GRAPH, *_COOLDOWNS):
        return
    if interaction.guild is None or in_uninvited_guild(interaction):
        return
    in_panel = interaction.message.flags.ephemeral
    deps: Deps = interaction.client.deps  # type: ignore[attr-defined]
    opening = False  # 소식이 올라가지 않던 서버에서 소식 채널을 골랐는지
    try:
        if not interaction.permissions.manage_guild:
            embed = status.empty(texts.SERVER_MANAGER_ONLY)
            back = _back(SETTINGS_ID) if in_panel else start_button()
            screen = _screen(embed, [back])
        elif custom_id == HOME_ID:
            screen = await _panel(deps, interaction.guild)
        elif custom_id in _GRAPH:
            guild = interaction.guild
            await news.set_graph(deps.session_factory, guild.id, _GRAPH[custom_id])
            screen = await _panel(deps, guild)
        elif custom_id == QUIET_ID and await news.enabled_channels(
            deps.session_factory, interaction.guild.id
        ):  # 안내를 받은 뒤 다른 관리자가 채널을 골랐다. 끄지 않는다
            screen = await _panel(deps, interaction.guild)
        elif custom_id == QUIET_ID:
            await news.disable_channel(deps.session_factory, interaction.guild.id)
            to_panel = _button(texts.SERVER, HOME_ID, primary=False)
            screen = _screen(status.empty(texts.SERVER_QUIET_DONE), [to_panel])
        else:
            opening = custom_id == NEWS_ID and not await news.enabled_channels(
                deps.session_factory, interaction.guild.id
            )
            screen = await _pick(
                deps, interaction, custom_id.removeprefix(PREFIX), in_panel=in_panel
            )
    except Exception:
        log.exception("서버 설정을 잇지 못함 (guild=%s)", interaction.guild_id)
        again = _button(texts.RETRY, HOME_ID) if in_panel else news_select()
        screen = _screen(status.error(texts.BROKEN), [again])
    with suppress(discord.NotFound):  # 그 사이 본인이 메시지를 닫았다
        await _show(interaction, screen)
    if opening:
        await newcomer.open_channel(deps, interaction)
