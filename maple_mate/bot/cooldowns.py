"""화면의 종류별 per-user 쿨다운 (스케일 튜닝 3-3, D3).

in-memory 라 단일 인스턴스 전제(단계 3 분산 시 재검토). 키 = (guild_id, user.id): 같은 유저라도
서버가 다르면 독립.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Hashable

import discord
from discord import app_commands

from . import status, texts

# 종류별 간격(초): 1회 / N초 (그릴링 D3).
HISTORY_PER = 30.0  # 강화 운 — 처음 조회 1건이 한 사람에 개인 키 많아야 7콜
SPEC_PER = 10.0  # 넥슨에서 스펙을 새로 받는 화면
SETTINGS_PER = 5.0  # 시작하기, 설정, 스케줄러 열기

# 간격 하나가 기억하는 사람 수. 넘으면 다 지난 것을 지운다.
BUCKETS_KEPT = 1000


def _per_user(interaction: discord.Interaction) -> Hashable:
    return (interaction.guild_id, interaction.user.id)


class TooSoon(Exception):
    """지금은 하지 않는다. retry_after 초 뒤에 다시 누르면 된다."""

    def __init__(self, retry_after: float) -> None:
        super().__init__(retry_after)
        self.retry_after = retry_after


def cooldown_embed(retry_after: float) -> discord.Embed:
    """쿨다운 안내(불러오는 중 화면) — 남은 시간은 디스코드 상대 시각이라 화면에서 저절로 줄어든다(ADR-0026)."""
    ready_at = math.ceil(time.time() + retry_after)
    return status.loading(texts.TRY_LATER.format(left=f"<t:{ready_at}:R>"))


def per_guild(interaction: discord.Interaction) -> Hashable:
    """서버마다. 봇 DM 은 유저마다라 서로 막지 않는다."""
    return interaction.guild_id or _per_user(interaction)


def per_person(interaction: discord.Interaction) -> Hashable:
    """서버와 상관없이 한 사람."""
    return interaction.user.id


def per_channel(interaction: discord.Interaction) -> Hashable:
    return interaction.channel_id


class ComponentCooldown:
    """버튼·입력창·메뉴용 쿨다운 (ADR-0026). 기본은 유저마다 per 초에 한 번이다.

    핸들러가 직접 묻는다. 인스턴스마다 독립 버킷이다.
    """

    def __init__(
        self,
        per: float,
        rate: int = 1,
        key: Callable[[discord.Interaction], Hashable] = _per_user,
    ) -> None:
        self._per, self._rate, self._key = per, rate, key
        self._buckets: dict[Hashable, app_commands.Cooldown] = {}

    def retry_after(self, interaction: discord.Interaction) -> float | None:
        """지금 실행해도 되면 None(이번 실행을 기록), 아니면 남은 초."""
        key, now = self._key(interaction), interaction.created_at.timestamp()
        if key not in self._buckets:
            if len(self._buckets) >= BUCKETS_KEPT:
                self._buckets = {
                    k: b
                    for k, b in self._buckets.items()
                    if b.get_tokens(now) < self._rate
                }
            self._buckets[key] = app_commands.Cooldown(self._rate, self._per)
        return self._buckets[key].update_rate_limit(now)

    def reset(self, interaction: discord.Interaction) -> None:
        """방금 기록한 실행을 되돌린다 — 실제 작업 없이 거부로 끝난 경우."""
        bucket = self._buckets.get(self._key(interaction))
        if bucket is not None:
            bucket.reset()


# 넥슨을 부르지 않고 그림만 다시 그리는 버튼. 캐릭터를 하나씩 열어 보고 돌아오는 것은 걸리지 않는다.
DRAWS = ComponentCooldown(20.0, 40, per_person)


def first_wait(
    interaction: discord.Interaction, *cooldowns: ComponentCooldown
) -> float | None:
    """앞에서부터 센다. 걸리면 남은 초를 주고 뒤의 것은 세지 않는다 — 한 사람의 연타가 서버의 몫을 쓰지 않는다."""
    for cooldown in cooldowns:
        if (left := cooldown.retry_after(interaction)) is not None:
            return left
    return None
