"""내 캐릭터 전투력 카드 GIF — 전투력 순위대로 왼쪽부터 선 단상 (순수 렌더, ADR-0033).

1위 단상만 주황색이다. 그리기는 `podium_card` 가 한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from . import texts
from .podium_card import Stand, render_podium


@dataclass(frozen=True)
class Climber:
    """단상에 서는 캐릭터 1명. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    world: str  # 순위 옆의 작은 글씨. 없으면 빈 문자열
    power_text: str
    gap: str = ""  # 1위와의 차이. 1위이거나 모르면 빈 문자열
    frames: Sequence[bytes] = ()


def render_spec_card(climbers: Sequence[Climber], *, frame_ms: int) -> bytes:
    """순위순 1~5명 → GIF 바이트. 1위와의 차이는 세 명까지만 적는다."""
    pair = len(climbers) == 2
    stands = [
        Stand(
            name=climber.world,
            owner=climber.name,  # 모두 내 캐릭터라 별명 자리에 캐릭터 이름을 쓴다
            value=climber.power_text,
            rank=i + 1,
            accent=i == 0,
            sub=texts.COMPARE_BEHIND.format(gap=climber.gap)
            if climber.gap and len(climbers) == 3
            else "",
            frames=climber.frames,
        )
        for i, climber in enumerate(climbers)
    ]
    return render_podium(
        stands,
        title=texts.CARD_POWER,
        gap=climbers[1].gap if pair else "",
        frame_ms=frame_ms,
    )
