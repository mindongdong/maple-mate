"""명령을 어디에 보일지와, 봇이 없는 서버인지 판별 (ADR-0019, ADR-0035).

키·캐릭터·알림은 유저에 하나라 서버와 DM 이 같은 데이터를 본다. DM 인지는 `interaction.guild_id is None`
으로 가린다. 유저 설치인지는 보지 않는다 — 서버만 공유한 사람도 봇 DM 을 쓴다(ADR-0036).
"""

from __future__ import annotations

import discord


def in_bot_dm(interaction: discord.Interaction) -> bool:
    """둘만 보는 봇 DM 인지. 그룹 DM 도 `guild_id` 가 없지만 다른 사람이 함께 본다."""
    return interaction.guild_id is None and not interaction.context.private_channel


def _is_user_install(interaction: discord.Interaction) -> bool:
    """유저 설치 경로 인터랙션인가. 판별 메서드가 없는 가짜(테스트 SimpleNamespace)는 길드 설치로 간주."""
    checker = getattr(interaction, "is_user_integration", None)
    return checker is not None and checker()


def in_uninvited_guild(interaction: discord.Interaction) -> bool:
    """봇이 없는 서버에서 유저 설치로 부른 것인가. 비교, 시작하기, 설정이 받지 않는다."""
    return (
        interaction.guild_id is not None
        and _is_user_install(interaction)
        and not interaction.is_guild_integration()
    )
