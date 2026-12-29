"""스케줄러 화면 (ADR-0036). 키가 없는 사람의 화면은 #185, 설정은 #184 가 채운다."""

from __future__ import annotations

import asyncio
import io
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import discord

from ..bot import status, texts
from ..bot.embeds import append_source, format_footer, make_embed
from ..bot.scheduler_card import render_scheduler_card
from ..bot.scheduler_home_card import left_text, render_scheduler_home
from ..dependencies import Deps
from ..nexon.client import KST
from ..registration.prompt import key_button
from ..registration.service import has_personal_key
from . import fetch, service
from .category_filter import ALL_BUCKETS
from .service import HomeRow

HOME_ID = "mm:sch:home"
REFRESH_ID = "mm:sch:refresh"
CHARACTER_ID = "mm:sch:char"
ALERT_ID = "mm:sch:alert"
SETTINGS_ID = "mm:me:home"
VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다

_LEFT_FACE, _DONE_FACE = "E02", "E09"  # 웃음, 환호


@dataclass(frozen=True)
class Screen:
    """메시지 한 장. 새로 보낼 때는 `send`, 있는 메시지를 바꿀 때는 `edit` 의 인자를 쓴다."""

    embed: discord.Embed
    buttons: Sequence[discord.ui.Item] = ()
    picture: bytes | None = None

    def send(self) -> dict:
        view = {"view": _view(self.buttons)} if self.buttons else {}
        file = {"file": self._file()} if self.picture else {}
        return {"embed": self.embed, **file, **view}

    def edit(self) -> dict:
        """앞 화면의 버튼과 그림은 남기지 않는다."""
        view = _view(self.buttons) if self.buttons else None
        files = [self._file()] if self.picture else []
        return {"embed": self.embed, "attachments": files, "view": view}

    def _file(self) -> discord.File:
        return discord.File(io.BytesIO(self.picture), "scheduler.png")


def _view(buttons: Sequence[discord.ui.Item]) -> discord.ui.View:
    view = discord.ui.View(timeout=VIEW_TIMEOUT)
    for item in buttons:
        view.add_item(item)
    return view


def button(label: str, custom_id: str, *, primary: bool = False) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style)


async def home(deps: Deps, user_id: int, *, fresh: bool = False) -> Screen:
    """전 캐릭터의 남은 것 한 장. 저장된 묶음 끄기를 적용한다. fresh = 넥슨에서 다시 받는다."""
    if not await has_personal_key(deps.session_factory, user_id):
        return start()
    got = await fetch.load(deps, user_id, fresh=fresh)
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    rows = service.home_rows(((c.ocid, c.homework) for c in got.characters), excluded)
    to_settings = button(texts.SCHEDULER_SETTINGS, SETTINGS_ID)
    if not rows and got.failed:
        retry = button(texts.RETRY, REFRESH_ID, primary=True)
        return Screen(status.error(texts.SCHEDULER_UNAVAILABLE), [retry, to_settings])
    refresh = button(texts.SCHEDULER_REFRESH, REFRESH_ID)
    if not rows:
        return Screen(status.empty(texts.SCHEDULER_EMPTY), [refresh, to_settings])

    emotions = {row.ocid: _LEFT_FACE if row.count else _DONE_FACE for row in rows}
    faces = await fetch.faces(deps, got, emotions)
    picture = await asyncio.to_thread(render_scheduler_home, rows, faces, got.at.date())
    notes, items = [], []
    if any(row.count for row in rows):
        items.append(_menu(rows))
    if saved is None or not saved.enabled:
        notes.append(texts.SCHEDULER_ALERT_OFF)
        items.append(button(texts.SCHEDULER_TURN_ON_ALERT, ALERT_ID, primary=True))
    if hidden := [bucket for bucket in ALL_BUCKETS if bucket in excluded]:
        notes.append(texts.SCHEDULER_HIDDEN.format(buckets="·".join(hidden)))
    embed = _notice(" · ".join(notes), got.at)
    return Screen(embed, [*items, refresh, to_settings], picture)


async def character(deps: Deps, user_id: int, ocid: str) -> Screen:
    """고른 캐릭터. 내 것이 아니거나 보여 줄 수 없으면 홈. #182 가 새 카드로 바꾼다."""
    if not await has_personal_key(deps.session_factory, user_id):
        return start()
    got = await fetch.load(deps, user_id)
    picked = next((c for c in got.characters if c.ocid == ocid), None)
    if picked is None:
        return await home(deps, user_id)
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    picture = await asyncio.to_thread(
        render_scheduler_card, picked.homework, got.at, excluded
    )
    back = button(texts.SCHEDULER_ALL, HOME_ID)
    return Screen(_notice("", got.at), [back], picture)


async def turn_on_alert(deps: Deps, user_id: int) -> Screen:
    if await has_personal_key(deps.session_factory, user_id):
        await service.turn_on(deps.session_factory, user_id)
    return await home(deps, user_id)


def _menu(rows: Sequence[HomeRow]) -> discord.ui.Select:
    """캐릭터 고르기. 메뉴는 마크다운을 풀지 않아 이름을 그대로 넣는다(`bot/names.py`)."""
    options = [
        discord.SelectOption(
            label=f"{row.name} · {left_text(row.count)}", value=row.ocid
        )
        for row in rows
    ]
    return discord.ui.Select(
        custom_id=CHARACTER_ID, placeholder=texts.SCHEDULER_PICK, options=options
    )


def _notice(text: str, at: datetime) -> discord.Embed:
    """카드 밑의 안내와 기준 시각."""
    embed = status.notice(text)
    embed.set_footer(text=append_source(format_footer(at, datetime.now(KST))))
    return embed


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
