"""스케줄러의 캐릭터 상세 — 남은 것만 마감이 오늘인 것과 그 밖의 것으로 (ADR-0036 결정 5)."""

from __future__ import annotations

from datetime import date

import discord

from ..bot import drawing, texts
from ..bot.scheduler_detail_card import Item, render_scheduler_detail
from ..dependencies import Deps
from ..plan.card import button as plan_button
from ..plan.card import new_button
from ..registration.service import has_personal_key
from . import fetch, home, service
from .category_filter import BUCKET_BOSS, BUCKET_GUILD, BUCKET_WEEKLY
from .home import Screen, button
from .service import BossItem, ContentItem, Homework
from .week import LAST_ID

_WHEN = {
    BUCKET_WEEKLY: texts.SCHEDULER_WEEKLY,
    BUCKET_GUILD: texts.SCHEDULER_GUILD,
}
_BOSS_WHEN = {
    service.CYCLE_WEEKLY: texts.SCHEDULER_DUE_WEDNESDAY,
    service.CYCLE_MONTHLY: texts.SCHEDULER_DUE_MONTH,
}
# 마감이 오늘이 아닌 것의 순서. 마감이 가까울 수 있는 것부터다
_ORDER = (
    texts.SCHEDULER_DUE_WEDNESDAY,
    texts.SCHEDULER_WEEKLY,
    texts.SCHEDULER_GUILD,
    texts.SCHEDULER_DUE_MONTH,
    texts.SCHEDULER_BOSS,
)


def sections(
    hw: Homework, excluded: frozenset[str], day: date
) -> tuple[list[Item], list[Item]]:
    """남은 것을 (마감이 오늘인 것, 그 밖의 것)으로. 수는 홈의 두 수와 같다. 순수.

    초기화는 `service.due_today` 에 있다. 요일을 모르는 것은 마감 대신 묶음을 적는다.
    """
    today, later = [], []
    for bucket, items in service.by_bucket(hw, excluded).items():
        for item in items:
            if item.done:
                continue
            name, extra = service.strip_prefix(item.name), _extra(item)
            if service.due_today(bucket, item, day):
                today.append(Item(name, extra))
            else:
                later.append(Item(name, extra, _when(bucket, item)))
    return today, sorted(later, key=lambda item: _ORDER.index(item.when))


def _when(bucket: str, item: ContentItem | BossItem) -> str:
    """칸 오른쪽에 적는 마감이나 묶음."""
    if bucket == BUCKET_BOSS:
        return _BOSS_WHEN.get(item.cycle, texts.SCHEDULER_BOSS)
    return _WHEN[bucket]


def _extra(item: ContentItem | BossItem) -> str:
    """이름에 덧붙는 값 — 보스는 난이도, 횟수를 세는 항목은 `7/14`."""
    if isinstance(item, BossItem):
        return service.difficulty_ko(item.difficulty)
    if item.category == service.CAT_COUNT:
        return f"{item.now_count}/{item.max_count}"
    return ""


async def picture(
    deps: Deps,
    got: fetch.Loaded,
    row: service.HomeRow,
    hw: Homework,
    excluded: frozenset[str],
    *,
    badge: str | None = None,
) -> bytes:
    """한 캐릭터의 카드. 캐릭터가 하나면 홈도 이 그림이다."""
    level = f"Lv.{hw.character_level}" if hw.character_level else ""
    info = " · ".join(filter(None, (level, hw.world_name)))
    faces = await fetch.faces(deps, got, {row.ocid: home.emotion(row)})
    day = got.at.date()
    today, later = sections(hw, excluded, day)
    return await drawing.draw(
        render_scheduler_detail,
        row,
        info,
        today,
        later,
        faces[row.ocid],
        day,
        badge=badge,
    )


async def detail(
    deps: Deps, user_id: int, ocid: str, bot: discord.Client, *, fresh: bool = False
) -> Screen:
    """고른 캐릭터의 남은 것. 내 것이 아니거나 보여 줄 수 없거나 캐릭터가 하나면 홈.

    fresh = 넥슨에서 다시 받는다.
    """
    if not await has_personal_key(deps.session_factory, user_id):
        return await home.no_key(deps, user_id)
    got = await fetch.load(deps, user_id, fresh=fresh)
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    given = {c.ocid: c.homework for c in got.characters}
    rows = service.home_rows(given.items(), excluded, got.at.date())
    row = next((row for row in rows if row.ocid == ocid), None)
    if row is None or len(rows) == 1:
        return await home.home(deps, user_id, bot=bot)

    drawn = await picture(deps, got, row, given[ocid], excluded)
    buttons = [
        home.menu(rows, picked=ocid),
        button(texts.SCHEDULER_ALL, home.HOME_ID),
        button(texts.SCHEDULER_REFRESH, f"{home.CHARACTER_ID}:{ocid}"),
        plan_button(texts.SCHEDULER_LAST_WEEK, f"{LAST_ID}{ocid}", row=2),
        new_button(row=2),
    ]
    said = home.under(home.hidden(excluded), got.at)
    return Screen(**said, buttons=buttons, picture=drawn)
