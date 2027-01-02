"""스케줄러의 지난 기록 — 한 캐릭터의 지난주와 이번 주 (#191, ADR-0036 결정 18).

한 주는 메이플의 주(목~수)다. 값은 `fetch.load_past` 가 메모리에만 둔다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta

import discord

from ..bot import drawing, status, texts
from ..bot.embeds import Mate
from ..bot.scheduler_week_card import Line, render_scheduler_week, week_alt
from ..character.motion import pose_image
from ..dependencies import Deps
from ..nexon.client import KST
from ..plan.card import day_text
from ..registration.service import has_personal_key
from . import fetch, home, service
from .category_filter import BUCKET_BOSS, BUCKET_DAILY, BUCKET_GUILD, BUCKET_WEEKLY
from .home import Screen, button
from .service import BossItem, ContentItem, Homework

# 뒤에 ocid 가 붙는다. BACK_ID 는 상세로 가고, 새로고침(`mm:sch:char:<ocid>`)과 달리 다시 받지 않는다
LAST_ID, THIS_ID, BACK_ID = "mm:sch:last:", "mm:sch:this:", "mm:sch:back:"

Item = ContentItem | BossItem


# ── 한 주 (순수) ────────────────────────────────────────────────────────────


def days(today: date, *, this: bool) -> list[date]:
    """지난주 목~수 7일이나, 이번 목요일부터 어제까지(목요일에는 없다). 오래된 날부터."""
    thursday = today - timedelta(days=(today.weekday() - 3) % 7)
    if this:
        return [thursday + timedelta(days=i) for i in range((today - thursday).days)]
    return [thursday + timedelta(days=i) for i in range(-7, 0)]


def _line(label: str, items: Sequence[Item]) -> Line | None:
    """등록한 것이 없으면 None."""
    missed = tuple(_name(item) for item in items if not item.done)
    done = len(items) - len(missed)
    return Line(label, done, len(items), missed) if items else None


def _name(item: Item) -> str:
    """`하드 스우`, `지하 수로`."""
    name = service.strip_prefix(item.name)
    if isinstance(item, BossItem):
        return f"{service.difficulty_ko(item.difficulty)} {name}".strip()
    return name


def _bosses(hw: Homework, excluded: frozenset[str], cycle: str) -> list[BossItem]:
    bosses = service.by_bucket(hw, excluded).get(BUCKET_BOSS, [])
    return [boss for boss in bosses if boss.cycle == cycle]


def weekly_lines(
    hw: Homework | None, excluded: frozenset[str], empty: str
) -> list[Line]:
    """한 주의 끝 값 → `주간 보스` 와 `주간`. 그 주의 기록이 없으면 수 대신 empty 를 적는다. 순수."""
    seen = hw is not None and hw.weekly_seen
    kept = service.by_bucket(hw, excluded) if seen else {}
    bosses = _bosses(hw, excluded, service.CYCLE_WEEKLY) if seen else []
    if seen and 0 < hw.weekly_boss_clear_limit <= hw.weekly_boss_clear_count:
        bosses = [boss for boss in bosses if boss.done]  # 한도만큼 잡아 더 잡을 수 없다
    weekly = [*kept.get(BUCKET_WEEKLY, []), *kept.get(BUCKET_GUILD, [])]
    lines = []
    for label, buckets, items in (
        (texts.SCHEDULER_WEEKLY_BOSS, {BUCKET_BOSS}, bosses),
        (texts.SCHEDULER_WEEKLY, {BUCKET_WEEKLY, BUCKET_GUILD}, weekly),
    ):
        if not buckets <= excluded:
            lines.append(_line(label, items) if seen else Line(label, said=empty))
    return [line for line in lines if line]


def monthly_line(
    values: Mapping[date, Homework], shown: Sequence[date], excluded: frozenset[str]
) -> Line | None:
    """그 주에 말일이 들었으면 말일의 값으로 `12월 월간`. 순수."""
    for day in shown:
        if (day + timedelta(days=1)).day == 1 and day in values:
            label = texts.SCHEDULER_MONTHLY.format(month=day.month)
            return _line(label, _bosses(values[day], excluded, service.CYCLE_MONTHLY))
    return None


def daily_lines(
    values: Mapping[date, Homework], shown: Sequence[date], excluded: frozenset[str]
) -> list[Line]:
    """날마다 일일과 일간 보스. 어제부터 거꾸로. 순수.

    접속하지 않은 날은 `기록 없음`, 넥슨이 답하지 않은 날은 `받지 못함` 이다. 등록한 것이 없으면 줄이 없다.
    """
    lines, registered, seen = [], False, False
    for day in reversed(shown):
        hw, line = values.get(day), None
        said = texts.SCHEDULER_NOT_FETCHED
        if hw is not None:
            said = texts.SCHEDULER_NO_RECORD
            if hw.daily_seen:
                seen = True
                daily = service.by_bucket(hw, excluded).get(BUCKET_DAILY, [])
                bosses = _bosses(hw, excluded, service.CYCLE_DAILY)
                line = _line(day_text(day), [*daily, *bosses])
        registered |= line is not None
        lines.append(line or Line(day_text(day), said=said))
    return lines if registered or not (seen or BUCKET_DAILY in excluded) else []


def span(shown: Sequence[date], *, this: bool) -> str:
    """`12월 24일 목 ~ 12월 30일 수`, 이번 주는 `12월 31일 목 ~ 어제`. 하루뿐이면 그날만."""

    def said(day: date) -> str:
        return f"{day.month}월 {day.day}일 {'월화수목금토일'[day.weekday()]}"

    if len(shown) == 1:
        return said(shown[0])
    return (
        f"{said(shown[0])} ~ {texts.SCHEDULER_YESTERDAY if this else said(shown[-1])}"
    )


# ── 화면 ────────────────────────────────────────────────────────────────────


def loading(user_id: int, custom_id: str) -> str | None:
    """넥슨에 물을 날이 있으면 받는 동안의 글. 받아 둔 값으로 되면 None."""
    shown, this, ocid = _asked(custom_id)
    if not fetch.to_ask(user_id, ocid, shown):
        return None
    return texts.SCHEDULER_WEEK_LOADING.format(week=_title(this))


def _asked(custom_id: str) -> tuple[list[date], bool, str]:
    """(보여 줄 날짜들, 이번 주인지, ocid). 목요일에는 이번 주가 없어 지난주를 연다."""
    ocid = custom_id.split(":", 3)[-1]
    today = datetime.now(KST).date()
    this = days(today, this=True) if custom_id.startswith(THIS_ID) else []
    return this or days(today, this=False), bool(this), ocid


def _title(this: bool) -> str:
    return texts.SCHEDULER_THIS_WEEK if this else texts.SCHEDULER_LAST_WEEK


async def week(deps: Deps, user_id: int, custom_id: str, bot: discord.Client) -> Screen:
    """지난주나 이번 주의 카드. 내 캐릭터가 아니면 홈."""
    if not await has_personal_key(deps.session_factory, user_id):
        return await home.no_key(deps, user_id)
    shown, this, ocid = _asked(custom_id)
    now = datetime.now(KST)
    buttons = [
        button(texts.BACK, f"{BACK_ID}{ocid}"),
        button(texts.SCHEDULER_ALL, home.HOME_ID),
    ]
    try:
        past = await fetch.load_past(deps, user_id, ocid, shown)
    except fetch.TooMany as full:
        limit = texts.SCHEDULER_WEEK_LIMIT
        if not full.characters:
            limit = texts.SCHEDULER_WEEK_CALL_LIMIT
        return Screen(status.empty(limit), buttons)
    if past is None:
        return await home.home(deps, user_id, bot=bot)
    values = past.values
    missing = len(values) < len(shown)
    if missing and not await has_personal_key(deps.session_factory, user_id):
        return await home.no_key(deps, user_id)  # 받다가 죽은 키로 드러났다
    today = fetch.latest(user_id, ocid)
    if this and not today:  # 봇이 다시 떠 오늘의 값을 잊었다
        await fetch.load(deps, user_id)
        today = fetch.latest(user_id, ocid)
    if _asked(custom_id)[:2] != (shown, this):
        # 받는 사이에 자정이 지나 보여 줄 날이 달라졌다. 오늘의 값은 벌써 새 날의 것이라 다시 연다
        return await week(deps, user_id, custom_id, bot)
    if not values and not (this and today):
        again = button(texts.RETRY, custom_id, primary=True)
        embed = status.error(texts.SCHEDULER_UNAVAILABLE, mate=Mate.SLEEP)
        return Screen(embed, [again, *buttons], outage=True)
    if this:
        last = button(texts.SCHEDULER_LAST_WEEK, f"{LAST_ID}{ocid}")
        buttons = [last, *buttons]
    elif days(now.date(), this=True):
        current = button(texts.SCHEDULER_THIS_WEEK, f"{THIS_ID}{ocid}")
        buttons = [current, *buttons]

    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    if this:
        heading = texts.SCHEDULER_LEFT_TODO
        end, note = today.homework if today else None, ""
    else:
        heading, values = texts.SCHEDULER_MISSED, trusted(values, shown[-1])
        end, note = _end_of_week(values, shown[-1])
    empty = texts.SCHEDULER_NO_RECORD if end else texts.SCHEDULER_NOT_FETCHED
    blocks = weekly_lines(end, excluded, empty)
    if monthly := monthly_line(values, shown, excluded):
        blocks.append(_past_due(monthly) if this else monthly)
    daily = daily_lines(values, shown, excluded)
    if not blocks and not daily:
        return Screen(status.empty(texts.SCHEDULER_EMPTY, mate=Mate.HELLO), buttons)

    got = [values[day] for day in sorted(values)]
    if today:
        got.append(today.homework)
    # 초기화 뒤 접속하지 않은 날의 값에는 레벨과 월드가 없다
    hw = next((one for one in reversed(got) if one.character_level), got[-1])
    name = hw.character_name or past.name
    level = f"Lv.{hw.character_level}" if hw.character_level else ""
    info = " · ".join(filter(None, (level, hw.world_name)))
    url = today.image_url if today else await fetch.image_url(deps.nexon, ocid)
    picture = await pose_image(deps.nexon, url, "A00", "E02")
    said = (_title(this), span(shown, this=this), heading, blocks, daily)
    drawn = await drawing.draw(render_scheduler_week, name, info, *said, picture)
    notes = " · ".join(filter(None, [note, home.hidden(excluded)]))
    return Screen(
        **home.under(notes, today.at if this and today else now),
        buttons=buttons,
        picture=drawn,
        alt=week_alt(name, *said),
    )


def trusted(
    values: Mapping[date, Homework], wednesday: date
) -> Mapping[date, Homework]:
    """수요일의 처치 수가 앞선 날보다 줄었으면 목요일에 초기화된 뒤의 값이다. 일일도 그래서 못 받은 날로 둔다."""
    end = values.get(wednesday)
    most = max((hw.weekly_boss_clear_count for hw in values.values()), default=0)
    if end is None or not end.weekly_seen or end.weekly_boss_clear_count >= most:
        return values
    return {day: hw for day, hw in values.items() if day != wednesday}


def _end_of_week(
    values: Mapping[date, Homework], wednesday: date
) -> tuple[Homework | None, str]:
    """(지난주의 끝 값, 수요일이 아니면 어느 날의 것인지). 그 주의 기록이 있는 마지막 날의 값이다.

    처치 수는 한 주 안에서 줄지 않는다. 줄어든 날은 건너뛴다. 기록이 있는 날이 없으면 수요일의 값이고, 수요일도
    못 받았으면 그 뒤에 접속했는지 몰라 None 이다.
    """
    seen = [day for day, hw in values.items() if hw.weekly_seen]
    if not seen:
        return values.get(wednesday), ""
    last = max(seen, key=lambda day: (values[day].weekly_boss_clear_count, day))
    if last == wednesday:
        return values[last], ""
    return values[last], texts.SCHEDULER_WEEK_UNTIL.format(day=day_text(last))


def _past_due(line: Line) -> Line:
    """이번 주 칸의 제목은 남은 것이라, 지난 말일에 못 한 것은 놓친 것이라고 적는다."""
    if not line.missed:
        return line
    first, *rest = line.missed
    return line._replace(missed=(f"{texts.SCHEDULER_MISSED} {first}", *rest))
