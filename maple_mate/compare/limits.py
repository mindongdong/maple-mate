"""너무 자주 누르는 것과 채널 도배, 조회 중인 클릭의 겹침 막기, 채널에 올려도 되는 사람 (ADR-0034, #142).

넥슨 호출은 클릭 수가 아니라 받은 값과 실패를 기억하는 시간(`data.py`)이 묶는다.

메모리에만 둔다. 재시작으로 사라져도 된다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import discord

from ..bot.cooldowns import (
    ComponentCooldown,
    TooSoon,
    first_wait,
    per_channel,
    per_guild,
    per_person,
)
from . import ids

# 화면을 그리는 모든 명령과 버튼(아이템은 따로). 한 사람이 쉬지 않고 눌러도 서버의 몫은 남는다. 서버를 오가는 사람은
# 모든 서버를 합쳐서도 센다.
_ACTIONS = (
    ComponentCooldown(20.0, 10),
    ComponentCooldown(20.0, 15, per_person),
    ComponentCooldown(60.0, 60, per_guild),
)
# 아이템 화면은 24부위를 차례로 넘겨 본다. 받아 둔 값으로 그려 넥슨을 부르지 않는다. 둘이 쉬지 않고 눌러도 서버의
# 몫이 남는다.
_ITEM_ACTIONS = (
    ComponentCooldown(20.0, 30),
    ComponentCooldown(20.0, 40, per_person),
    ComponentCooldown(60.0, 240, per_guild),
)
# 채널에 공개로 올리는 카드와 초대 글, 자랑
_POSTS = ComponentCooldown(60.0, 3), ComponentCooldown(60.0, 6, per_channel)
# `interaction.extras` 의 표시. 누른 것이 아니라 메이트가 스스로 다시 그리는 화면이라 세지 않는다
AUTO = "auto"
_cooldowns: dict[str, ComponentCooldown] = {}  # 분야 → 유저별 간격
_busy: set[tuple[int, int, str]] = set()  # 조회 중인 (메시지, 유저, 버튼)


def act(interaction: discord.Interaction) -> None:
    """화면 하나를 센다. 너무 잦으면 TooSoon."""
    if AUTO in interaction.extras:
        return
    pressed = ids.split((interaction.data or {}).get("custom_id") or "")
    actions = _ITEM_ACTIONS if pressed and pressed[0] == "item" else _ACTIONS
    retry_after = first_wait(interaction, *actions)
    if retry_after is not None:
        raise TooSoon(retry_after)


def post(
    interaction: discord.Interaction, channel: discord.TextChannel | None = None
) -> float | None:
    """채널에 올릴 글 하나를 센다. 너무 잦으면 세지 않고 남은 초를 준다.

    channel = 누른 곳이 아닌 채널에 올릴 때. 거기에서 누른 것과 함께 센다.
    """
    if channel is not None:
        interaction = SimpleNamespace(
            guild_id=channel.guild.id,
            channel_id=channel.id,
            user=interaction.user,
            created_at=interaction.created_at,
        )
    return first_wait(interaction, *_POSTS)


def can_write(interaction: discord.Interaction) -> bool:
    """누른 사람이 이 채널에 직접 글을 쓸 수 있는지. 명령이나 버튼으로 채널에 글을 올리기 전에 본다.

    답은 봇이 올려 디스코드가 막지 않는다. 보지 않으면 공지 전용 채널에 누구나 글을 올린다.
    권한이 오지 않았으면 쓸 수 없는 것으로 본다.
    """
    may, channel = interaction.permissions, interaction.channel
    if not isinstance(channel, discord.Thread):
        return may.send_messages
    return may.send_messages_in_threads and (not channel.locked or may.manage_threads)


def spend(interaction: discord.Interaction, field: str, per: float) -> None:
    """이번 조회를 센다. 앞의 조회에서 per 초가 지나지 않았으면 TooSoon."""
    if AUTO in interaction.extras:
        return
    cooldown = _cooldowns.setdefault(field, ComponentCooldown(per))
    retry_after = cooldown.retry_after(interaction)
    if retry_after is not None:
        raise TooSoon(retry_after)


@contextmanager
def alone(interaction: discord.Interaction, button: str = "") -> Iterator[bool]:
    """같은 사람이 같은 메시지에서 조회 중이면 False. 늦게 끝난 조회가 새 화면을 덮지 않게 한다.

    button 을 주면 그 버튼끼리만 본다. 답이 저마다 새 메시지라 서로 덮지 않는 버튼들이다.
    """
    key = interaction.message.id, interaction.user.id, button
    if key in _busy:
        yield False
        return
    _busy.add(key)
    try:
        yield True
    finally:
        _busy.discard(key)
