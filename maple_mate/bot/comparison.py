"""내 캐릭터 화면의 임베드 (handoff §2·§4). 얇은 discord 어댑터 — service 결과 → 임베드.

- 부분 성공: 성공분은 그림으로, 실패분은 '⚠️ 조회 실패' 묶음 필드로 하단에 모음.
- 전체 실패: 에러 임베드 하나(실패 사유 행).
- 데이터 기준 시점 푸터: 넥슨 응답 date(무지정 호출은 null → '최신 기준')를 format_footer 로.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone

import discord

from ..registration.service import (
    TargetOutcome,
)
from .embeds import format_footer, make_embed
from .names import safe_name

_MAX_FIELD = 1024


def image_message(
    title: str,
    png: bytes,
    *,
    footer: str,
    outcomes: list[TargetOutcome],
    filename: str,
) -> tuple[discord.Embed, discord.File]:
    """이미 렌더된 그림을 임베드로. (임베드, 첨부파일) 반환 — 호출자가 send."""
    file = discord.File(io.BytesIO(png), filename=filename)
    embed = make_embed(title, footer=footer)
    embed.set_image(url=f"attachment://{filename}")
    attach_failures(embed, outcomes)
    return embed, file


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


def _failure_lines(outcomes: list[TargetOutcome]) -> list[str]:
    return [
        f"• **{safe_name(o.target.nickname)}** — {o.error}"
        for o in outcomes
        if not o.ok
    ]


def _clip(value: str) -> str:
    if len(value) <= _MAX_FIELD:
        return value
    return value[: _MAX_FIELD - 2].rstrip() + "\n…"


def attach_failures(embed: discord.Embed, outcomes: list[TargetOutcome]) -> None:
    """실패 대상을 '조회 실패' 묶음 필드로 하단에 추가(실패 없으면 미추가)."""
    lines = _failure_lines(outcomes)
    if lines:
        name = f"⚠️ 조회 실패 ({len(lines)}명)"
        embed.add_field(name=name, value=_clip("\n".join(lines)), inline=False)


def all_failed_embed(title: str, outcomes: list[TargetOutcome]) -> discord.Embed:
    """전체 실패 시 에러 임베드(실패 사유 행)."""
    return make_embed(title, _clip("\n".join(_failure_lines(outcomes))))
