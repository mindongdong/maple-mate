"""내 캐릭터 전투력 화면의 카드와 그 밑의 글. service 결과 → 디스코드 메시지."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime, timezone

import discord

from ..registration.service import TargetOutcome
from . import status
from .embeds import format_footer


def image_message(
    picture: bytes,
    *,
    footer: str,
    outcomes: Sequence[TargetOutcome],
    filename: str,
) -> tuple[discord.Embed, discord.File]:
    """그림은 첨부로, 임베드에는 받지 못한 캐릭터와 기준 시각만. 임베드에 넣은 그림은 PC에서 400×300까지 준다."""
    embed = status.notice(failure_line(outcomes) or None)
    embed.set_footer(text=footer)
    return embed, discord.File(io.BytesIO(picture), filename=filename)


def data_footer(raw_date: str | None, now: datetime | None = None) -> str:
    """넥슨 응답 date → 푸터 텍스트. null(무지정 최신 스냅샷) → '최신 기준'."""
    now = now or datetime.now(timezone.utc)
    if not raw_date:
        return "최신 기준"
    try:
        dt = datetime.fromisoformat(raw_date)
    except ValueError:
        return "최신 기준"
    return format_footer(dt, now)


def failure_line(outcomes: Sequence[TargetOutcome]) -> str:
    """받지 못한 캐릭터를 알리는 한 줄. 없으면 빈 글."""
    return status.missing_characters([o.target.nickname for o in outcomes if not o.ok])
