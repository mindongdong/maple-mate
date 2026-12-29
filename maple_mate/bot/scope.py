"""명령을 어디에 보일지와, 봇이 없는 서버인지 판별 (ADR-0019, ADR-0035).

키·캐릭터·알림은 유저에 하나라 서버와 DM 이 같은 데이터를 본다. DM 인지는 `interaction.guild_id is None`
으로 가린다. 유저 설치인지는 보지 않는다 — 서버만 공유한 사람도 봇 DM 을 쓴다(ADR-0036).

데코레이터 배선(§3-2)의 그룹용 상수도 여기 모은다 — 명령은 `@app_commands.allowed_installs`
데코레이터, 프로그램 생성 그룹은 생성자 kwargs 로 지정한다(둘 다 기본값 드리프트 방지 명시).
"""

from __future__ import annotations

import discord
from discord import app_commands

# 채널에 공개로 답하는 명령을 봇이 없는 서버에서 불렀을 때의 거부 문구(§3-1).
MSG_UNAVAILABLE = "이 명령은 서버 채널 또는 봇 DM에서 사용할 수 있어요."

# 그룹 생성자용 배선 상수(§3-2). 개방 = 유저 설치 + 봇 DM 허용(그룹 DM 은 항상 차단).
# 미개방 = 길드 설치 전용 + 길드 컨텍스트 전용 — 명시해서 포털 기본값 드리프트를 막는다.
OPEN_INSTALLS = app_commands.AppInstallationType(guild=True, user=True)
OPEN_CONTEXTS = app_commands.AppCommandContext(
    guild=True, dm_channel=True, private_channel=False
)
GUILD_INSTALLS = app_commands.AppInstallationType(guild=True, user=False)
GUILD_CONTEXTS = app_commands.AppCommandContext(
    guild=True, dm_channel=False, private_channel=False
)


def in_bot_dm(interaction: discord.Interaction) -> bool:
    """둘만 보는 봇 DM 인지. 그룹 DM 도 `guild_id` 가 없지만 다른 사람이 함께 본다."""
    return interaction.guild_id is None and not interaction.context.private_channel


def _is_user_install(interaction: discord.Interaction) -> bool:
    """유저 설치 경로 인터랙션인가. 판별 메서드가 없는 가짜(테스트 SimpleNamespace)는 길드 설치로 간주."""
    checker = getattr(interaction, "is_user_integration", None)
    return checker is not None and checker()


def in_uninvited_guild(interaction: discord.Interaction) -> bool:
    """봇이 없는 서버에서 유저 설치로 부른 것인가. 공개로 답하는 명령은 거부한다(ADR-0019 결정 4)."""
    return (
        interaction.guild_id is not None
        and _is_user_install(interaction)
        and not interaction.is_guild_integration()
    )
