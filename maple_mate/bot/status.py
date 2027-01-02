"""상태 화면 — 빈 상태, 불러오는 중, 오류, 일부 누락 (#97).

그림을 그리지 않는 임베드라 바로 띄울 수 있다. 버튼은 부르는 쪽이 붙인다. 글에 이름을 넣을 때는
부르는 쪽이 `safe_name` 을 거친다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from enum import Enum

import discord

from . import emojis, texts
from .embeds import Mate, make_embed
from .names import safe_name, with_topic
from .tokens import COLOR


def empty(text: str, *, mate: Mate | None = None) -> discord.Embed:
    """빈 상태 — 키 없음, 내 데이터 없음."""
    return make_embed(description=text, mate=mate)


def notice(text: str | None) -> discord.Embed:
    """카드 밑의 안내 — 일부 누락(`missing_lines`), 마지막 값."""
    return make_embed(description=text, color=discord.Color.from_rgb(*COLOR["neutral"]))


def loading(text: str) -> discord.Embed:
    return notice(f"{emojis.get('loading')} {text}")


def error(text: str, *, mate: Mate | None = None) -> discord.Embed:
    return make_embed(description=text, color=discord.Color.red(), mate=mate)


class Missing(Enum):
    """카드에서 빠진 이유와 문구. 차례는 `PRODUCT.md` 의 '데이터가 없는 이유' 표와 같다."""

    NOT_UPDATED = texts.MISSING_NOT_UPDATED
    NEW_CHARACTER = texts.MISSING_NEW_CHARACTER
    LOADING = texts.MISSING_LOADING
    LIMITED = texts.MISSING_LIMITED
    NO_HISTORY = texts.MISSING_NO_HISTORY
    FEW_TRIES = texts.MISSING_FEW_TRIES
    LUCK_OFF = texts.MISSING_LUCK_OFF
    UNAVAILABLE = texts.MISSING_UNAVAILABLE


def missing_lines(
    people: Iterable[tuple[str, Missing]], percent: int | None = None
) -> list[str]:
    """(이름, 이유)들 → 카드 밖에 적을 글 0~2줄. 이유가 같으면 묶고, 셋째부터는 수만 센다.

    percent = 지난 강화를 받는 중인 사람이 하나일 때 그 사람이 받은 만큼.
    """
    people = list(people)
    lines, counted = [], 0
    for reason in Missing:
        names = [name for name, why in people if why is reason]
        if not names:
            continue
        others = f" 외 {len(names) - 1}명" if len(names) > 1 else ""
        text = reason.value
        if reason is Missing.LOADING and percent is not None and not others:
            text = texts.MISSING_LOADING_ONE
        who = f"{safe_name(names[0])} 님{others}"
        lines.append(text.format(who=who, percent=percent))
        if len(lines) == 1:
            counted = len(names)
    if len(lines) > 2:
        lines[1:] = [texts.MISSING_REST.format(count=len(people) - counted)]
    return lines


def missing_characters(names: Sequence[str]) -> str:
    """못 받아 카드에서 빠진 캐릭터를 알리는 한 줄. 없으면 빈 글."""
    if not names:
        return ""
    who = with_topic(names[0])
    if len(names) > 1:
        who = texts.MISSING_CHARACTERS.format(
            name=safe_name(names[0]), count=len(names) - 1
        )
    return texts.MISSING_CHARACTER.format(who=who)
