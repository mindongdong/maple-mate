"""내 캐릭터끼리 견주는 화면 — 내 설정의 `내 캐릭터 전투력`·`내 캐릭터 레벨` (ADR-0018, ADR-0034 결정 13).

누른 사람만 본다. 본인 캐릭터끼리라 본서버와 챌린저스를 섞고, 챌린저스 캐릭터에만 월드를 함께 적는다.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress

import discord

from ..bot import comparison, status, texts
from ..bot.embeds import append_source, defer
from ..character import commands as character
from ..dependencies import Deps
from ..leaderboard import broadcast as leaderboard
from ..leaderboard import service as exp_service
from ..onboarding.start import start_button
from ..registration import service as reg
from ..registration.realm import is_challengers
from ..registration.service import Target

MAX_COMPARE = 5  # 전투력은 한 명에 넥슨을 14번쯤 부른다
_LEVEL_LIMIT = 20.0  # 레벨 그래프를 기다리는 시간(초)
_DRAW_LEFT = 6.0  # 그중 지금 레벨과 그림을 받고 그리는 몫


async def _my_targets(
    deps: Deps, interaction: discord.Interaction, ocids: list[str] | None = None
) -> list[Target]:
    """내 캐릭터를 레벨순으로 읽고 첫 답을 한다. 비었으면 안내로 끝난 것이다."""
    targets = await reg.get_my_character_targets(
        deps.session_factory, interaction.user.id, ocids or None
    )
    if targets:
        await defer(interaction, ephemeral=True)
        return targets
    view = discord.ui.View(timeout=900.0)  # 클릭은 on_interaction 이 받는다
    view.add_item(start_button())
    await interaction.response.send_message(
        embed=status.empty(texts.ME_CHARACTER_EMPTY), view=view, ephemeral=True
    )
    return []


async def handle_my_spec(
    deps: Deps, interaction: discord.Interaction, ocids: list[str]
) -> None:
    """내 캐릭터 전투력. ocids 가 비면 레벨이 높은 캐릭터부터."""
    targets = await _my_targets(deps, interaction, ocids)
    if not targets:
        return
    shown = targets[:MAX_COMPARE]
    outcomes = await character.fetch_spec_outcomes(
        deps, shown, command="내 캐릭터 전투력"
    )
    successes = [o for o in outcomes if o.ok]
    if not successes:
        reasons = {o.error for o in outcomes}  # 넥슨 점검이면 까닭이 모두 같다
        text = reasons.pop() if len(reasons) == 1 else None
        embed = status.error(text or comparison.failure_line(outcomes))
        await interaction.followup.send(embed=embed)
        return

    footer = append_source(comparison.data_footer(successes[0].data.date))
    if len(targets) > MAX_COMPARE:
        footer = f"{texts.ME_POWER_TOP.format(count=MAX_COMPARE)}\n{footer}"
    embed, file = await character.build_spec_comparison(
        deps,
        successes,
        outcomes,
        footer=footer,
        caption=lambda t: (t.world or "") if is_challengers(t.world) else "",
    )
    await interaction.followup.send(embed=embed, file=file)


async def handle_my_exp(
    deps: Deps,
    interaction: discord.Interaction,
    period_days: int = exp_service.DEFAULT_PERIOD_DAYS,
) -> None:
    """내 캐릭터 레벨. 저장된 캐릭터 중 상위 10개의 기간 그래프.

    백필은 멱등이라 매일 10시 잡이 돌았으면 넥슨 0콜, 아니면 캐릭터마다 8콜까지다.
    """
    targets = await _my_targets(deps, interaction)
    if not targets:
        return
    until = asyncio.get_running_loop().time() + _LEVEL_LIMIT
    with suppress(TimeoutError):  # 채운 날까지로 그린다. 남은 날은 다음에 채운다
        async with asyncio.timeout_at(until - _DRAW_LEFT):
            await exp_service.backfill(deps, targets, pressed=True)
    try:
        async with asyncio.timeout_at(until):
            payload = await leaderboard.build_targets_payload(
                deps,
                targets,
                labels={t.ocid: t.nickname for t in targets},
                period_days=period_days,
            )
    except TimeoutError:
        embed = status.error(texts.COMPARE_UNAVAILABLE)
        await interaction.followup.send(embed=embed, ephemeral=True)
        return
    if payload is None:
        await interaction.followup.send(
            embed=status.empty(texts.ME_LEVEL_EMPTY), ephemeral=True
        )
        return
    await interaction.followup.send(embed=payload.embed, files=payload.to_files())
