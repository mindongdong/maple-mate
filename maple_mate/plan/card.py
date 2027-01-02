"""채널의 일정 카드 (#413). 글과 버튼만 만들고 디스코드나 DB 를 부르지 않는다.

`picture` 를 넘기면 이름 줄 대신 그림이 붙는다(#415).
"""

from __future__ import annotations

import io
from collections.abc import Mapping
from datetime import date, datetime

import discord

from ..bot import texts
from ..bot.names import safe_name, with_subject
from ..nexon.client import KST
from . import rules
from .service import Saved

NEW_ID = "mm:plan:new"
JOIN_ID = "mm:plan:join:"
LEAVE_ID = "mm:plan:leave:"
MANAGE_ID = "mm:plan:manage:"
_VIEW_TIMEOUT = 900.0  # 클릭은 on_interaction 이 받으므로 뷰가 만료돼도 동작한다


def button(
    label: str, custom_id: str, *, primary: bool = False, row: int | None = None
) -> discord.ui.Button:
    style = discord.ButtonStyle.primary if primary else discord.ButtonStyle.secondary
    return discord.ui.Button(label=label, custom_id=custom_id, style=style, row=row)


def view(*items: discord.ui.Item) -> discord.ui.View:
    made = discord.ui.View(timeout=_VIEW_TIMEOUT)
    for item in items:
        made.add_item(item)
    return made


def new_button(row: int | None = None) -> discord.ui.Button:
    """만들기를 여는 버튼. 어느 메시지에 붙여도 된다."""
    return button(texts.PLAN_NEW, NEW_ID, row=row)


def link(saved: Saved) -> discord.ui.Button:
    plan = saved.plan
    url = f"https://discord.com/channels/{plan.guild_id}/{plan.channel_id}/{plan.message_id}"
    return discord.ui.Button(label=texts.PLAN_CARD, url=url)


def when(start: datetime, style: str) -> str:
    """디스코드의 시각 표기. 보는 사람의 시간대로 바뀐다. F = 날짜와 시각, R = `3일 후`."""
    return f"<t:{int(start.timestamp())}:{style}>"


def day_text(day: date) -> str:
    """`1/5 화`"""
    return f"{day.month}/{day.day} {'월화수목금토일'[day.weekday()]}"


def seats(saved: Saved) -> str:
    """`3/6명`. 정원이 없으면 `4명`."""
    most = f"/{saved.plan.capacity}" if saved.plan.capacity else ""
    return f"{len(saved.people)}{most}명"


def line(saved: Saved, now: datetime) -> str:
    """내 일정의 한 줄: `오늘 오후 9:30 하드 세렌 · 3/6명`. 나만 보는 일정은 `· 나만`."""
    day, minute = rules.split(saved.plan.start_at)
    today = day == now.astimezone(KST).date()
    at = texts.PLAN_TODAY.format(day="").strip() if today else day_text(day)
    who = seats(saved) if saved.plan.guild_id else texts.PLAN_ONLY_ME
    return f"{at} {rules.time_text(minute)} {safe_name(saved.what.name)} · {who}"


def message(
    saved: Saved,
    names: Mapping[int, str],
    now: datetime,
    *,
    cancelled: bool = False,
    picture: bytes | None = None,
) -> dict:
    """메시지를 고치는 인자. names = 유저 → 서버 별명. 모르는 사람의 이름은 적지 않는다."""
    plan, label = saved.plan, saved.what.label
    started = plan.start_at <= now
    at = when(plan.start_at, "F")
    foot = []
    if plan.creator_id in names:
        foot.append(texts.PLAN_BY.format(name=safe_name(names[plan.creator_id])))
    buttons = [new_button()]
    if cancelled:
        head = texts.PLAN_CANCELLED.format(what=with_subject(label))
    else:
        at = f"{at} · {when(plan.start_at, 'R')}"
        head = f"{safe_name(label)} · {seats(saved)}"
        if started:
            head = texts.PLAN_STARTED.format(what=with_subject(label))
        else:
            if plan.reminded_at is None:
                foot.append(texts.PLAN_CALLS)
            buttons = [
                button(texts.PLAN_JOIN, f"{JOIN_ID}{plan.id}", primary=True),
                button(texts.PLAN_LEAVE, f"{LEAVE_ID}{plan.id}"),
                button(texts.PLAN_MANAGE, f"{MANAGE_ID}{plan.id}"),
                new_button(row=1),
            ]
    lines = [f"**{head}**", at]
    if not (cancelled or picture):
        lines.append(
            " · ".join(safe_name(names[u]) for u in saved.people if u in names)
        )
    if foot:
        lines.append(f"-# {' · '.join(foot)}")
    files = [discord.File(io.BytesIO(picture), "plan.webp")] if picture else []
    return {
        "content": "\n".join(filter(None, lines)),
        "attachments": files,
        "view": view(*buttons),
    }
