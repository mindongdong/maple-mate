"""일정을 만들고 고치는 화면 (#413). 누른 사람만 본다. 화면은 메시지를 바꾸는 인자다.

고른 값은 모두 custom_id 에 담는다. 봇 DM 에서도 같은 화면이고 `올릴 곳` 메뉴와 `스케줄러로` 가 있다(#414).
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta

import discord

from ..bot import status, texts
from ..bot.names import safe_name, with_object, with_subject
from ..nexon.client import KST
from . import card, rules
from .card import button
from .left import Left
from .rules import BOSSES, Boss, Draft, What
from .service import Saved

WHAT_ID = "mm:plan:what"
LEVEL_ID = "mm:plan:level:"
TITLE_ID = "mm:plan:title"  # 입력창 제출
DAY_ID = "mm:plan:day:"
TIME_ID = "mm:plan:time:"
WEEKLY_ID = "mm:plan:weekly:"
PLACE_ID = "mm:plan:place:"  # 봇 DM 에만 있다
MAKE_ID = "mm:plan:make:"
CLOSE_ID = "mm:plan:close"
# 일정 관리. 뒤에 `<일정>:<날짜>:<시각>` 이나 `<일정>` 이 붙는다
PICK_ID = "mm:plan:pick"  # 고치거나 지울 일정을 고르는 메뉴
MOVE_DAY_ID = "mm:plan:mday:"
MOVE_TIME_ID = "mm:plan:mtime:"
MOVE_ID = "mm:plan:move:"
CANCEL_ID = "mm:plan:cancel:"  # 한 번 더 묻는다
DROP_ID = "mm:plan:drop:"

OTHER = "other"  # `무엇을 하나요` 메뉴의 `그 밖의 일정`
_MODAL_TIMEOUT = 600.0
_NEAR = 2  # 첫째 화면의 위에 적는 내 일정
_OPTIONS = 25  # 메뉴의 한도


def _screen(
    content: str | None,
    items: Sequence[discord.ui.Item] = (),
    embed: discord.Embed | None = None,
) -> dict:
    """앞 화면의 글, 그림, 버튼은 남기지 않는다."""
    view = card.view(*items) if items else None
    return {"content": content, "embed": embed, "attachments": [], "view": view}


def notice(text: str, *items: discord.ui.Item) -> dict:
    return _screen(None, items, status.empty(text))


def broken() -> dict:
    retry = button(texts.RETRY, card.NEW_ID, primary=True)
    return _screen(None, [retry], status.error(texts.BROKEN))


def again_button() -> discord.ui.Button:
    return button(texts.PLAN_AGAIN, card.NEW_ID)


def close_button() -> discord.ui.Button:
    return button(texts.PLAN_CLOSE, CLOSE_ID)


# ── 첫째 화면 ───────────────────────────────────────────────────────────────


def first(
    mine: Sequence[Saved],
    now: datetime,
    *,
    hosted: Sequence[Saved] = (),
    left: Sequence[Left] = (),
    boss: Boss | None = None,
    note: str | None = None,
    end: discord.ui.Button | None = None,
) -> dict:
    """무엇과 난이도. mine = 다가오는 내 일정이고 위에 둘까지 적는다. hosted = 그 가운데 내가 고칠 수 있는 것.

    left = 넥슨 스케줄러에 남은 보스(봇 DM 에만), boss = 난이도를 고를 보스, end = 맨 끝의 버튼.
    """
    near = [card.line(saved, now) for saved in mine[:_NEAR]]
    lines = [f"**{texts.PLAN_NEW}**", *near]
    if note:
        lines.append(note)
    items: list[discord.ui.Item] = [
        discord.ui.Select(
            custom_id=WHAT_ID,
            placeholder=texts.PLAN_WHAT,
            options=_whats(left, boss),
        )
    ]
    if boss:
        levels = [
            discord.SelectOption(label=rules.LEVELS[level], value=level)
            for level in boss.levels
        ]
        items.append(
            discord.ui.Select(
                custom_id=f"{LEVEL_ID}{boss.key}",
                placeholder=texts.PLAN_LEVEL,
                options=levels,
            )
        )
    if hosted:
        items.append(_pick(hosted, now))
    return _screen("\n".join(lines), [*items, end or close_button()])


def _pick(hosted: Sequence[Saved], now: datetime) -> discord.ui.Select:
    options = [
        discord.SelectOption(
            label=card.line(saved, now, plain=True), value=str(saved.plan.id)
        )
        for saved in hosted[:_OPTIONS]
    ]
    return discord.ui.Select(
        custom_id=PICK_ID, placeholder=texts.PLAN_PICK, options=options
    )


def _whats(left: Sequence[Left], picked: Boss | None) -> list[discord.SelectOption]:
    """`그 밖의 일정`, 남은 보스, 나머지 보스.

    남은 보스는 난이도까지 채워 한 줄을 더하고, 다른 난이도를 고를 줄은 아래에 그대로 둔다. 메뉴에 자리가 없거나
    채울 난이도를 모르면 있던 줄을 위로 올린다.
    """
    other = discord.SelectOption(
        label=texts.PLAN_OTHER, value=OTHER, description=texts.PLAN_OTHER_NOTE
    )
    top, rest, room = [other], dict(BOSSES), _OPTIONS - 1 - len(BOSSES)
    for item in left:
        boss, note = item.boss, _left_by(item)
        if item.level and len(boss.levels) > 1 and room:
            room -= 1
            what = What(boss, item.level)
            value = f"{boss.key}.{item.level}"
            top.append(
                discord.SelectOption(label=what.name, value=value, description=note)
            )
        else:
            top.append(_boss_option(rest.pop(boss.key), boss is picked, note))
    return [*top, *(_boss_option(boss, boss is picked) for boss in rest.values())]


def _left_by(item: Left) -> str:
    """남긴 캐릭터: `별사탕이 이번 주에 남겼어요`."""
    name, *more = item.names
    if more:
        name = texts.PLAN_LEFT_MORE.format(name=name, count=len(more))
    said = texts.PLAN_LEFT_MONTH if item.boss.monthly else texts.PLAN_LEFT_WEEK
    return said.format(who=with_subject(name))


def _boss_option(
    boss: Boss, picked: bool, note: str | None = None
) -> discord.SelectOption:
    """난이도가 하나뿐인 보스는 난이도까지 고른 것이다."""
    only = What(boss, boss.levels[0]) if len(boss.levels) == 1 else None
    return discord.SelectOption(
        label=only.name if only else boss.name,
        value=f"{boss.key}.{only.level}" if only else boss.key,
        description=note or (texts.PLAN_MONTHLY if boss.monthly else None),
        default=picked,
    )


class TitleModal(discord.ui.Modal, title=texts.PLAN_OTHER):
    """띄우기만 한다. 제출은 버튼처럼 `handle_component` 가 받는다."""

    name = discord.ui.Label(
        text=texts.PLAN_TITLE,
        description=texts.PLAN_TITLE_NOTE,
        component=discord.ui.TextInput(
            placeholder=texts.PLAN_TITLE_EXAMPLE,
            min_length=1,
            max_length=rules.TITLE_MAX,
        ),
    )


def title_modal() -> TitleModal:
    return TitleModal(timeout=_MODAL_TIMEOUT, custom_id=TITLE_ID)


# ── 둘째 화면 ───────────────────────────────────────────────────────────────


def second(
    draft: Draft,
    now: datetime,
    *,
    note: str | None = None,
    places: discord.ui.Select | None = None,
) -> dict:
    """날짜와 시각. places = 봇 DM 의 `올릴 곳` 메뉴. 있으면 골라야 만들 수 있다."""
    draft = draft.fresh(now)
    make = button(texts.PLAN_MAKE, f"{MAKE_ID}{draft.code}", primary=True)
    make.disabled = not draft.ready(now) or (places is not None and draft.place is None)
    items = [
        _days(f"{DAY_ID}{draft.code}", draft, now),
        _times(f"{TIME_ID}{draft.code}", draft, now),
        *([places] if places else []),
        *([] if draft.what.monthly else [_weekly(draft)]),
        make,
        again_button(),
    ]
    said = _when(draft.start, draft.past(now))
    lines = [f"**{safe_name(draft.what.label)}**", said, note]
    return _screen("\n".join(filter(None, lines)), items)


def _weekly(draft: Draft) -> discord.ui.Button:
    """`매주 같은 때` 를 켜고 끄는 버튼. 지금 값을 담고 누르면 뒤집는다."""
    label = texts.PLAN_WEEKLY_ON if draft.weekly else texts.PLAN_WEEKLY
    return button(label, f"{WEEKLY_ID}{draft.code}")


def places(
    draft: Draft, channels: Sequence[discord.TextChannel], last: int | None
) -> discord.ui.Select:
    """`올릴 곳`. 메뉴는 마크다운을 풀지 않아 이름을 그대로 넣는다. last = 내가 지난번에 올린 채널."""
    alone = discord.SelectOption(
        label=texts.PLAN_ALONE,
        value=str(rules.ALONE),
        default=draft.place == rules.ALONE,
    )
    options = [
        discord.SelectOption(
            label=f"{channel.guild.name[:40]} · #{channel.name}"[:100],
            value=str(channel.id),
            description=texts.PLAN_LAST_PLACE if channel.id == last else None,
            default=channel.id == draft.place,
        )
        for channel in channels
    ]
    return discord.ui.Select(
        custom_id=f"{PLACE_ID}{draft.code}",
        placeholder=texts.PLAN_PLACE,
        options=[alone, *options],
    )


def _when(start: datetime | None, past: bool) -> str:
    if start is None:
        return texts.PLAN_PICK_WHEN
    said = f"{card.when(start, 'F')} · {card.when(start, 'R')}"
    return f"{said}\n{texts.PLAN_PAST}" if past else said


def _week(day: date, today: date, monthly: bool) -> str:
    if monthly:
        return texts.PLAN_MONTHS[rules.months_from(day, today)]
    return texts.PLAN_WEEKS[rules.weeks_from(day, today)]


def _resets(day: date, monthly: bool) -> bool:
    """그 보스가 이날 0시에 초기화되는지. 주간은 목요일, 월간은 1일이다."""
    return day.day == 1 if monthly else day.weekday() == 3


def _days(custom_id: str, draft: Draft, now: datetime) -> discord.ui.Select:
    today, monthly = now.astimezone(KST).date(), draft.what.monthly
    reset = texts.PLAN_MONTHLY_RESET if monthly else texts.PLAN_WEEKLY_RESET
    options = []
    for day in rules.days(now):
        label, note = card.day_text(day), _week(day, today, monthly)
        options.append(
            discord.SelectOption(
                label=texts.PLAN_TODAY.format(day=label) if day == today else label,
                value=f"{day:%Y%m%d}",
                description=f"{note} · {reset}" if _resets(day, monthly) else note,
                default=day == draft.day,
            )
        )
    return discord.ui.Select(
        custom_id=custom_id, placeholder=texts.PLAN_DAY, options=options
    )


def _times(custom_id: str, draft: Draft, now: datetime) -> discord.ui.Select:
    options = [
        discord.SelectOption(
            label=rules.time_text(minute),
            value=str(minute),
            description=_night(minute, draft, now),
            default=minute == draft.minute,
        )
        for minute in rules.TIMES
    ]
    return discord.ui.Select(
        custom_id=custom_id, placeholder=texts.PLAN_TIME, options=options
    )


def _night(minute: int, draft: Draft, now: datetime) -> str | None:
    """밤 12시부터는 다음 날이라는 것과, 그사이 보스가 초기화되는지."""
    if minute < 24 * 60:
        return None
    clock = f"{minute // 60 - 24}시" + (f" {minute % 60}분" if minute % 60 else "")
    if draft.day is None:
        return f"{texts.PLAN_NEXT_DAY} {clock}"
    day, monthly = draft.day + timedelta(days=1), draft.what.monthly
    said = f"{card.day_text(day)}요일 {clock}"
    if not _resets(day, monthly):
        return said
    week = _week(day, now.astimezone(KST).date(), monthly)
    return f"{said} · {week} · {texts.PLAN_AFTER_RESET}"


# ── 일정 관리 ───────────────────────────────────────────────────────────────


def panel(
    saved: Saved,
    now: datetime,
    picked: tuple[date | None, int | None] | None = None,
    *,
    end: discord.ui.Button | None = None,
) -> dict:
    """시각 바꾸기와 취소. picked = 메뉴에서 고른 날짜와 시각. 없으면 지금의 것이다. end = 맨 끝의 버튼."""
    plan = saved.plan
    draft = Draft(saved.what, *(picked or rules.split(plan.start_at))).fresh(now)
    state = f"{plan.id}:{rules.write_when(draft.day, draft.minute)}"
    left = saved.moves_left
    change = button(texts.PLAN_MOVE, f"{MOVE_ID}{state}", primary=True)
    change.disabled = not draft.ready(now) or draft.start == plan.start_at
    items: list[discord.ui.Item] = [
        _days(f"{MOVE_DAY_ID}{state}", draft, now),
        _times(f"{MOVE_TIME_ID}{state}", draft, now),
        change,
    ]
    lines = [f"**{safe_name(saved.what.label)}**", _when(draft.start, draft.past(now))]
    if weekly := card.weekly_text(saved):
        moves = [] if left == 0 else [texts.PLAN_WEEKLY_MOVES]
        lines.append(f"-# {' · '.join([weekly, *moves])}")
    if left is not None:
        lines.append(f"-# {texts.PLAN_MOVES_LEFT.format(count=left)}")
    if left == 0:
        items, lines[-1] = [], f"-# {texts.PLAN_NO_MORE_MOVES}"
    cancel = button(texts.PLAN_CANCEL, f"{CANCEL_ID}{plan.id}")
    return _screen("\n".join(lines), [*items, cancel, end or close_button()])


def ask_cancel(saved: Saved) -> dict:
    plan_id = saved.plan.id
    yes = button(texts.PLAN_CANCEL, f"{DROP_ID}{plan_id}")
    yes.style = discord.ButtonStyle.danger
    lines = [texts.PLAN_CANCEL_ASK.format(what=with_object(saved.what.label))]
    if saved.plan.weekly:
        lines.append(texts.PLAN_WEEKLY_STOPS)
    if not saved.alone:
        lines.append(texts.PLAN_CANCEL_GUIDE)
    return notice(
        "\n".join(lines),
        yes,
        button(texts.BACK, f"{card.MANAGE_ID}{plan_id}"),
    )


def read_move(rest: str) -> tuple[int, date | None, int | None] | None:
    """`<일정>:<날짜>:<시각>`. 읽을 수 없으면 None."""
    plan_id, _, when = rest.partition(":")
    number, picked = read_id(plan_id), rules.read_when(when)
    return None if number is None or picked is None else (number, *picked)


def read_id(text: str) -> int | None:
    """일정의 번호. DB 의 BIGINT 에 들지 않으면 None."""
    number = int(text) if re.fullmatch(r"[0-9]{1,19}", text) else 2**63
    return number if number < 2**63 else None
