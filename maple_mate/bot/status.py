"""상태 화면 — 빈 상태, 불러오는 중, 오류, 일부 누락 (#97).

그림을 그리지 않는 임베드라 바로 띄울 수 있다. 버튼은 부르는 쪽이 붙인다. 글에 이름을 넣을 때는
부르는 쪽이 `safe_name` 을 거친다.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import Enum

import discord

from . import emojis
from .embeds import make_embed
from .names import safe_name
from .tokens import COLOR


def empty(text: str) -> discord.Embed:
    """빈 상태 — 키 없음, 내 데이터 없음."""
    return make_embed(description=text)


def notice(text: str) -> discord.Embed:
    """카드 밑의 안내 — 일부 누락(`missing_lines`), 마지막 값."""
    return make_embed(description=text, color=discord.Color.from_rgb(*COLOR["neutral"]))


def loading(text: str) -> discord.Embed:
    return notice(f"{emojis.get('loading')} {text}")


def error(text: str) -> discord.Embed:
    return make_embed(description=text, color=discord.Color.red())


class Missing(Enum):
    """카드에서 빠진 이유와 문구. 차례는 `PRODUCT.md` 의 '데이터가 없는 이유' 표와 같다."""

    NOT_UPDATED = "{}은 아직 넥슨 기록이 갱신되기 전이라 빠졌어요"
    NEW_CHARACTER = "{}은 새 캐릭터라 아직 넥슨에 기록이 없어요"
    NO_HISTORY = "{}은 이 기간에 강화 기록이 없어요"
    UNAVAILABLE = "{} 기록은 지금 불러올 수 없어요"


def missing_lines(people: Iterable[tuple[str, Missing]]) -> list[str]:
    """(이름, 이유)들 → 카드 밖에 적을 글 0~2줄. 이유가 같으면 묶고, 셋째부터는 수만 센다."""
    people = list(people)
    lines, counted = [], 0
    for reason in Missing:
        names = [name for name, why in people if why is reason]
        if not names:
            continue
        others = f" 외 {len(names) - 1}명" if len(names) > 1 else ""
        lines.append(reason.value.format(f"{safe_name(names[0])} 님{others}"))
        if len(lines) == 1:
            counted = len(names)
    if len(lines) > 2:
        lines[1:] = [f"외 {len(people) - counted}명은 지금 비교할 수 없어요"]
    return lines
