"""스케줄러 화면 (ADR-0036). 홈의 내용은 #181, 키가 없는 사람의 화면은 #185, 설정은 #184 가 채운다."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import discord

from ..bot import status, texts
from ..bot.embeds import append_source, format_footer, make_embed
from ..bot.names import safe_name
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration.prompt import key_button
from ..registration.service import has_personal_key
from . import service
from .broadcast import build_homeworks

HOME_ID = "mm:sch:home"
VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


@dataclass(frozen=True)
class Screen:
    """메시지 한 장. 새로 보낼 때는 `send`, 있는 메시지를 바꿀 때는 `edit` 의 인자를 쓴다."""

    embed: discord.Embed
    buttons: Sequence[discord.ui.Button] = ()

    def send(self) -> dict:
        view = {"view": _view(self.buttons)} if self.buttons else {}
        return {"embed": self.embed, **view}

    def edit(self) -> dict:
        """앞 화면의 버튼은 남기지 않는다."""
        return {"view": None, **self.send()}


def _view(buttons: Sequence[discord.ui.Button]) -> discord.ui.View:
    view = discord.ui.View(timeout=VIEW_TIMEOUT)
    for item in buttons:
        view.add_item(item)
    return view


def button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


async def home(deps: Deps, user_id: int) -> Screen:
    """전 캐릭터의 남은 것 한 장. 저장된 묶음 끄기를 적용한다."""
    if not await has_personal_key(deps.session_factory, user_id):
        return start()
    homeworks, _ = await build_homeworks(deps, user_id)
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    lines = [
        f"{safe_name(hw.character_name)} · {_left(hw, excluded)}"
        for hw in homeworks
        if not service.is_empty_filtered(hw, excluded)
    ]
    if not lines:
        return Screen(status.empty(texts.SCHEDULER_EMPTY))
    now = datetime.now(KST)
    footer = append_source(format_footer(now, now))
    return Screen(make_embed(description="\n".join(lines), footer=footer))


def _left(hw: service.Homework, excluded: frozenset[str]) -> str:
    done, total = service.visible_remaining(hw, excluded)
    if done == total:
        return texts.SCHEDULER_DONE
    return texts.SCHEDULER_LEFT.format(count=total - done)


def start() -> Screen:
    """키가 없는 사람의 첫 화면."""
    embed = make_embed(texts.SCHEDULER_START_TITLE, texts.SCHEDULER_START)
    return Screen(embed, [key_button()])


def settings() -> Screen:
    """설정. 칸마다 다른 내용은 #184 가 넣는다."""
    return Screen(
        make_embed(texts.SCHEDULER_SETTINGS),
        [button(texts.SCHEDULER_BACK, HOME_ID)],
    )
