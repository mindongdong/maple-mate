"""내 캐릭터 전투력 카드 GIF — 전투력 순위대로 왼쪽부터 선 단상 (순수 렌더, ADR-0033).

단상 높이는 1위 대비 전투력 비율이고, 1위 단상만 주황색이다. 그리기는 `podium_card` 가 한다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .podium_card import Stand, render_podium


@dataclass(frozen=True)
class Climber:
    """단상에 서는 캐릭터 1명. frames = 걷기 프레임 PNG 들(못 받았으면 빈 값)."""

    name: str
    owner: str  # 이름 아래 작은 글씨(디스코드 별명). 없으면 빈 문자열
    power: int | None  # 단상 높이 기준
    power_text: str
    frames: Sequence[bytes] = ()


def render_spec_card(climbers: Sequence[Climber], *, frame_ms: int) -> bytes:
    """순위순 1~5명 → GIF 바이트."""
    top_power = max((c.power or 0 for c in climbers), default=0)
    stands = [
        Stand(
            climber.name,
            climber.owner,
            climber.power_text,
            ratio=(climber.power or 0) / top_power if top_power else 0,
            rank=i + 1,
            accent=i == 0,
            frames=climber.frames,
        )
        for i, climber in enumerate(climbers)
    ]
    return render_podium(stands, frame_ms=frame_ms)
