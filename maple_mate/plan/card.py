"""채널의 일정 카드 (#413). 글과 버튼만 만들고 디스코드나 DB 를 부르지 않는다. 그림은 `picture.py` 가 그린다."""

from __future__ import annotations

import io
from collections.abc import Mapping, Sequence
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


def weekly_text(saved: Saved) -> str:
    """`매주 목요일`. 밤 12시부터는 앞날의 밤이다. 매주 일정이 아니면 빈 글."""
    if not saved.plan.weekly:
        return ""
    day = rules.split(saved.plan.start_at)[0]
    return texts.PLAN_EVERY_WEEK.format(day="월화수목금토일"[day.weekday()])


def seats(saved: Saved) -> str:
    """`3/6명`. 정원이 없으면 `4명`."""
    most = f"/{saved.plan.capacity}" if saved.plan.capacity else ""
    return f"{len(saved.people)}{most}명"


def _today(saved: Saved, now: datetime) -> bool:
    """오늘이나 오늘 밤의 일정인지. 자정을 넘긴 뒤에도 밤 2시까지는 오늘 밤이다."""
    return rules.split(saved.plan.start_at)[0] <= now.astimezone(KST).date()


def _at(saved: Saved, now: datetime) -> str:
    """`오늘 오후 9:30`, `1/5 화 밤 12:30`."""
    day, minute = rules.split(saved.plan.start_at)
    today = texts.PLAN_TODAY.format(day="").strip()
    shown = today if _today(saved, now) else day_text(day)
    return f"{shown} {rules.time_text(minute)}"


def line(saved: Saved, now: datetime, *, plain: bool = False) -> str:
    """내 일정의 한 줄: `오늘 오후 9:30 하드 세렌 · 3/6명`. 나만 보는 일정은 `· 나만`.

    plain = 마크다운을 풀지 않는 메뉴에 넣을 글.
    """
    who = texts.PLAN_ONLY_ME if saved.alone else seats(saved)
    name = saved.what.name if plain else safe_name(saved.what.name)
    return f"{_at(saved, now)} {name} · {who}"


def coming(plans: Sequence[Saved], now: datetime, *, today: bool = False) -> str:
    """가장 가까운 일정 한 줄: `오늘 오후 9:30에 하드 세렌 약속이 있어요 · 외 2개`. 없으면 빈 글.

    today = 오늘 것만 보고 `오늘` 은 적지 않는다.
    """
    if today:
        plans = [saved for saved in plans if _today(saved, now)]
    if not plans:
        return ""
    near, *rest = plans
    at = _at(near, now)
    if today:
        at = rules.time_text(rules.split(near.plan.start_at)[1])
    said = texts.PLAN_COMING.format(at=at, what=with_subject(near.what.label))
    more = texts.PLAN_CARD_MORE.format(count=len(rest)) if rest else ""
    return " · ".join(filter(None, [said, more]))


def message(
    saved: Saved,
    names: Mapping[int, str],
    now: datetime,
    *,
    cancelled: bool = False,
    picture: tuple[bytes, str] | None = None,
) -> dict:
    """메시지를 고치는 인자. names = 유저 → 서버 별명. 모르는 사람의 이름은 적지 않는다.

    picture = (그림, 대신 읽는 글). 있으면 이름 줄을 뺀다. 이름은 그림에 있다.
    """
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
            if weekly := weekly_text(saved):
                foot.append(weekly)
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
    files = []
    if picture:
        image, alt = picture
        files.append(discord.File(io.BytesIO(image), "plan.webp", description=alt))
    return {
        "content": "\n".join(filter(None, lines)),
        "attachments": files,
        "view": view(*buttons),
    }
