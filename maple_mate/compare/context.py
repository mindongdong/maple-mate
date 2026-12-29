"""화면 하나를 그리는 데 쓰는 값."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

import discord

from ..bot.status import Missing
from ..dependencies import Deps
from ..registration.realm import Realm
from ..registration.service import Target


@dataclass(frozen=True)
class Player(Target):
    """비교에 나올 수 있는 사람과 그 월드의 대표 캐릭터."""

    owner: str = ""  # 서버 별명


@dataclass(frozen=True)
class Context:
    """누가 어느 분야와 월드를 보는지. 화면은 언제나 누른 사람 기준이다."""

    deps: Deps
    interaction: discord.Interaction
    people: Mapping[Realm, Sequence[Player]]
    world: Realm
    field: str = "power"
    only: tuple[int, ...] = ()  # 이 유저들만 세운다(`나와 비교`). 순위는 모두에서 센다
    note: str | None = None  # 월드 대신 카드에 붙이는 표시

    @property
    def me(self) -> int:
        return self.interaction.user.id

    @property
    def players(self) -> Sequence[Player]:
        """이 월드의 참여자."""
        return self.people[self.world]

    def shows(self, player: Player) -> bool:
        """카드에 설 수 있는 사람인지."""
        return not self.only or player.discord_user_id in self.only

    @property
    def badge(self) -> str | None:
        """카드 맨 아래의 표시."""
        if self.note or self.world is not Realm.CHALLENGERS:
            return self.note
        return self.world.value


@dataclass(frozen=True)
class Screen:
    """카드 한 장과 그 밑의 글."""

    picture: bytes  # PNG 나 GIF
    cast: Sequence[Player]  # `아이템` 이 비교할 사람
    missing: Sequence[tuple[str, Missing]]
    as_of: datetime
    buttons: Sequence[discord.ui.Item] = ()  # 버튼과 선택 메뉴
    private: bool = False  # 연 사람이 눌러도 그 메시지를 바꾸지 않고 본인에게만 답한다


@dataclass(frozen=True)
class Notice:
    """카드 대신 본인에게만 보이는 안내."""

    embed: discord.Embed
    buttons: Sequence[discord.ui.Button] = ()
    cast: Sequence[Player] = ()  # `아이템` 이 비교할 사람
