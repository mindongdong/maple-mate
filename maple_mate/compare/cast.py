"""순위와 카드에 설 사람 (순수). 누가 부르든 순위는 같고, 자리만 누른 사람을 따른다."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .context import Player

RANKING = 10  # `전체 순위` 한 쪽의 인원이자 버튼이 나오는 참여 인원


@dataclass(frozen=True)
class Place:
    player: Player
    value: float
    rank: int
    tied: bool  # 공동 순위

    @property
    def written(self) -> str:
        """글에 적는 순위. `2`, `공동 2`"""
        return f"공동 {self.rank}" if self.tied else str(self.rank)


def rank(values: Mapping[Player, float]) -> list[Place]:
    """앞선 사람부터. 값이 같으면 캐릭터 이름, 캐릭터 순이라 누가 불러도 같은 사람이 먼저 선다."""
    order = sorted(values, key=lambda p: (-values[p], p.nickname, p.ocid))
    ranked = [values[p] for p in order]
    return [
        Place(p, values[p], ranked.index(values[p]) + 1, ranked.count(values[p]) > 1)
        for p in order
    ]


def index_of(places: Sequence[Place], me: int) -> int | None:
    return next(
        (i for i, p in enumerate(places) if p.player.discord_user_id == me), None
    )


def podium(places: Sequence[Place]) -> list[Place]:
    """시상대의 왼쪽부터 2위, 1위, 3위. 둘이면 앞선 사람이 오른쪽."""
    first, *others = places[:3]
    return [*others[:1], first, *others[1:]]


def below(places: Sequence[Place], me: int, players: int) -> list[Place]:
    """시상대 밑의 얼굴 칸. players = 이 화면의 참여 인원.

    `전체 순위` 버튼이 없는 인원이면 시상대에 서지 못한 모두다(#277). 버튼이 있으면 나와 바로
    위아래 친구만이고, 시상대에 선 친구는 뺀다.
    """
    if players < RANKING:
        return list(places[3:])
    i = index_of(places, me)
    if i is None or i < 3:
        return []
    return list(places[max(i - 1, 3) : i + 2])


def pair(places: Sequence[Place], users: Sequence[int]) -> list[Place]:
    """이 사람들만. 뒤 → 앞이라 앞선 사람이 오른쪽에 선다."""
    return [p for p in reversed(places) if p.player.discord_user_id in users]


def neighbors(places: Sequence[Place], me: int) -> list[Place]:
    """레벨 카드에 나란히 설 세 명. 뒤 → 앞. 나와 바로 위아래 친구이고, 1위면 나와 아래 둘, 꼴찌면 나와 위 둘이다.

    내가 없으면 상위 세 명이다. 값이 있는 사람이 둘이면 둘만 선다.
    """
    i = index_of(places, me) or 0
    start = max(0, min(i - 1, len(places) - 3))
    return list(reversed(places[start : start + 3]))
