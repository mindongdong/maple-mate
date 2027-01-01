"""전투력 조회와 단상 카드 (ADR-0032, ADR-0033) — 내 설정의 `내 캐릭터 전투력` 이 쓴다."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime

import discord

from ..bot import comparison, drawing, spec_card, texts
from ..dependencies import Deps
from ..error_log import service as error_log
from ..nexon.client import KST
from ..nexon.recent import Recent
from ..registration import service as reg
from . import motion, service
from .service import PowerInfo, format_eok, format_power_behind, format_power_lead

log = logging.getLogger(__name__)

_LIMIT = 20.0  # 모두의 전투력을 기다리는 시간(초). `/비교` 의 한 사람과 같다
# 재료를 다 받지 못한 캐릭터는 다음에 처음부터 다시 받는다. 이 동안(초)은 앞의 답을 쓴다.
_AGAIN_AFTER = 30.0
_partial: Recent[reg.TargetOutcome] = Recent()  # ocid → 앞의 답


async def fetch_spec_outcomes(
    deps: Deps, targets: list[reg.Target], *, command: str
) -> list[reg.TargetOutcome]:
    """대상들의 전투력과 외형(`PowerInfo`). 일부만 실패할 수 있다. 시간 안에 받지 못한 대상도 실패다."""
    today = datetime.now(KST).date()

    async def fetch(ocid: str) -> PowerInfo:
        info = await service.fetch_power_info(deps.nexon, ocid)
        best = await service.fetch_best_power(
            deps.nexon, ocid, today, cache=deps.combat_power_cache
        )
        if best.issue:  # 패치로 계산이 어긋나면 운영 요약에 드러난다(ADR-0032)
            await error_log.record(
                deps.session_factory,
                error_type="power_estimate",
                command=command,
                target_ocid=ocid,
                retry_count=0,
                detail=best.issue[:500],
            )
        return replace(info, best_power=best)

    async def one(target: reg.Target) -> reg.TargetOutcome:
        if known := _partial.get(target.ocid):
            return replace(known, target=target)
        [outcome] = await reg.fetch_each(
            targets=[target],
            nexon=deps.nexon,
            cipher=deps.cipher,
            session_factory=deps.session_factory,
            command=command,
            fetch=fetch,
        )
        if not outcome.ok or not outcome.data.best_power.complete:
            _partial.put(target.ocid, outcome, _AGAIN_AFTER)
        return outcome

    until = asyncio.get_running_loop().time() + _LIMIT
    outcomes = []
    for target in targets:
        try:
            async with asyncio.timeout_at(until):
                outcomes.append(await one(target))
        except TimeoutError:
            late = reg.TargetOutcome(target=target, error=texts.COMPARE_UNAVAILABLE)
            outcomes.append(late)
    return outcomes


# 순위별 표정(ADR-0033): 환호 → 윙크 → 웃음 → 불꽃 → 울기. 우는 표정은 5명이 다 찼을 때만 쓴다.
_EMOTIONS = ("E09", "E01", "E02", "E07", "E03")
_LAST_EMOTION = "E02"


def rank_emotions(count: int) -> list[str]:
    """순위순 표정(순수). 2~4명이면 꼴찌는 웃는다."""
    emotions = list(_EMOTIONS[:count])
    if 1 < count < len(_EMOTIONS):
        emotions[-1] = _LAST_EMOTION
    return emotions


async def build_spec_comparison(
    deps: Deps,
    successes: list[reg.TargetOutcome],
    outcomes: list[reg.TargetOutcome],
    *,
    footer: str,
    caption: Callable[[reg.Target], str],
) -> tuple[discord.Embed, discord.File]:
    """단상 카드의 (그 밑의 임베드, 첨부) (ADR-0033).

    최고 프리셋 전투력(ADR-0032) 내림차순으로 단상에 세운다. 미상은 맨 뒤. caption = 캐릭터
    이름 아래 순위 옆의 작은 글씨(월드). 그림을 못 받은 사람은 실루엣이 된다.
    """

    def _power(outcome) -> int | None:
        best = outcome.data.best_power
        return best.value if best is not None else None

    ranked = sorted(
        successes, key=lambda o: p if (p := _power(o)) is not None else -1, reverse=True
    )
    frames = await asyncio.gather(
        *(
            motion.walk_frames(deps.nexon, o.data.image_url, emotion)
            for o, emotion in zip(ranked, rank_emotions(len(ranked)), strict=True)
        )
    )
    top, *others = map(_power, ranked)
    format_gap = format_power_lead if len(ranked) == 2 else format_power_behind
    gaps = [
        format_gap(top, power) if top is not None and power is not None else ""
        for power in others
    ]
    climbers = [
        spec_card.Climber(
            name=o.target.nickname,
            world=caption(o.target),
            power_text=format_eok(_power(o)),
            gap=gap,
            frames=walk,
        )
        for o, gap, walk in zip(ranked, ["", *gaps], frames, strict=True)
    ]
    # 렌더(CPU)는 워커 스레드로 — 이벤트루프 비차단(D6).
    picture = await drawing.draw(
        spec_card.render_spec_card,
        climbers,
        frame_ms=motion.FRAME_MS,
        motion=deps.config.card_motion,
    )
    return comparison.image_message(
        picture, footer=footer, outcomes=outcomes, filename="spec.webp"
    )
