"""화면 하나를 그리는 데 쓰는 값."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

import discord

from ..bot.status import Missing
from ..dependencies import Deps
from ..metrics.service import Item
from ..registration.realm import Realm
from ..registration.service import Target

if TYPE_CHECKING:
    from .luck_wait import Wait


@dataclass(frozen=True)
class Player(Target):
    """비교에 나올 수 있는 사람과 그 월드의 대표 캐릭터."""

    owner: str = ""  # 서버 별명
    luck_shown: bool = True  # 이 서버의 강화 운에 나오는지(#287)


@dataclass(frozen=True)
class Context:
    """누가 어느 분야와 월드를 보는지. 화면은 언제나 누른 사람 기준이다."""

    deps: Deps
    interaction: discord.Interaction
    people: Mapping[Realm, Sequence[Player]]
    world: Realm
    field: str = "power"
    hidden: Sequence[Player] = ()  # 강화 운을 꺼 `people` 에서 뺀 참여자
    only: tuple[int, ...] = ()  # 이 유저들만 세운다(`나와 비교`). 순위는 모두에서 센다
    note: str = ""  # 월드 대신 카드의 제목 옆에 적는 말
    stale: datetime | None = None  # 넥슨 장애라 마지막 값으로 그릴 때 그 값의 시각
    joined: bool = True  # 누른 사람이 이 서버에 참여했는지
    public: bool = (
        False  # 봇이 채널에 올리는 카드. 보는 사람이 정해지지 않아 `(나)` 가 없다
    )

    @property
    def me(self) -> int:
        return 0 if self.public else self.interaction.user.id

    @property
    def players(self) -> Sequence[Player]:
        """이 월드의 참여자."""
        return self.people[self.world]

    def shows(self, player: Player) -> bool:
        """카드에 설 수 있는 사람인지."""
        return not self.only or player.discord_user_id in self.only

    @property
    def marks(self) -> dict:
        """카드의 제목 줄(`card_parts.title_row`)에 넘기는 표시."""
        challengers = not self.note and self.world is Realm.CHALLENGERS
        stale = self.stale is not None
        return {"challengers": challengers, "note": self.note, "stale": stale}


@dataclass(frozen=True)
class Screen:
    """카드 한 장과 그 밑의 글."""

    picture: bytes
    cast: Sequence[Player]  # 카드에 선 사람. `아이템` 이 비교할 사람은 `item.button`
    missing: Sequence[tuple[str, Missing]]
    as_of: datetime
    percent: int | None = None  # `Loaded.percent`
    buttons: Sequence[discord.ui.Item] = ()  # 버튼과 선택 메뉴
    private: bool = False  # 연 사람이 눌러도 그 메시지를 바꾸지 않고 본인에게만 답한다
    outage: str | None = None  # 마지막 값으로 그렸으면 카드 밑에 적을 넥슨 장애 안내
    notes: Sequence[str] = ()  # 빠진 사람의 이유 다음에 적는 글
    counted: Item | None = None  # 그려서 보여 주면 셀 사용 지표

    @property
    def retry(self) -> bool:
        """지금 받지 못한 값이 있어 `다시 시도` 를 붙이는지."""
        return bool(self.outage) or any(
            why is Missing.UNAVAILABLE for _, why in self.missing
        )


@dataclass(frozen=True)
class Notice:
    """카드 대신 본인에게만 보이는 안내."""

    embed: discord.Embed
    buttons: Sequence[discord.ui.Button] = ()
    cast: Sequence[Player] = ()  # `아이템` 이 비교할 사람
    retry: bool = False  # `다시 시도` 를 붙인다
    counted: Item | None = None  # 답한 뒤에 셀 사용 지표
    content: str | None = None  # 안내 위의 글. 공유 링크의 주소
    picture: bytes | None = None  # 안내에 넣는 PNG. 공유될 그림
    wait: Wait | None = None  # 강화 운을 받는 동안의 화면. 답한 뒤에 저절로 바뀐다
