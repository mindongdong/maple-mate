"""넥슨을 부르는 클릭의 간격과, 조회 중인 클릭의 겹침 막기 (ADR-0034).

메모리에만 둔다. 재시작으로 사라져도 된다.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import discord

from ..bot.cooldowns import ComponentCooldown


class TooSoon(Exception):
    def __init__(self, retry_after: float) -> None:
        super().__init__(retry_after)
        self.retry_after = retry_after


_cooldowns: dict[str, ComponentCooldown] = {}  # 분야 → 유저별 간격
_busy: set[tuple[int, int]] = set()  # 조회 중인 (메시지, 유저)


def spend(interaction: discord.Interaction, field: str, per: float) -> None:
    """이번 조회를 센다. 앞의 조회에서 per 초가 지나지 않았으면 TooSoon."""
    cooldown = _cooldowns.setdefault(field, ComponentCooldown(per))
    retry_after = cooldown.retry_after(interaction)
    if retry_after is not None:
        raise TooSoon(retry_after)


@contextmanager
def alone(interaction: discord.Interaction) -> Iterator[bool]:
    """같은 사람이 같은 메시지에서 조회 중이면 False. 늦게 끝난 조회가 새 화면을 덮지 않게 한다."""
    key = interaction.message.id, interaction.user.id
    if key in _busy:
        yield False
        return
    _busy.add(key)
    try:
        yield True
    finally:
        _busy.discard(key)
