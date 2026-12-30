"""스케줄러의 캐릭터 상세 — 남은 것만 묶음 제목 아래에 (ADR-0036 결정 5)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import date
from typing import NamedTuple

from ..bot import texts
from ..bot.scheduler_detail_card import Section, render_scheduler_detail
from ..dependencies import Deps
from ..registration.service import has_personal_key
from . import fetch, home, service
from .category_filter import BUCKET_BOSS, BUCKET_DAILY, BUCKET_GUILD, BUCKET_WEEKLY
from .home import Screen, button
from .service import BossItem, ContentItem, Homework


class _Kind(NamedTuple):
    title: str
    due: str
    bucket: str
    pick: Callable[[list], list] = list  # 묶음에서 이 제목에 넣을 것


def _cycle(cycle: str) -> Callable[[list], list]:
    return lambda bosses: service.bosses_by_cycle(bosses, cycle)


# 그리는 순서. 초기화는 `service.due_today` 에 있다. 요일을 모르는 것은 마감을 적지 않는다.
SECTIONS = (
    _Kind(texts.SCHEDULER_DAILY, texts.SCHEDULER_DUE_TODAY, BUCKET_DAILY),
    _Kind(texts.SCHEDULER_WEEKLY, "", BUCKET_WEEKLY),
    _Kind(
        texts.SCHEDULER_BOSS_DAILY,
        texts.SCHEDULER_DUE_TODAY,
        BUCKET_BOSS,
        _cycle(service.CYCLE_DAILY),
    ),
    _Kind(
        texts.SCHEDULER_BOSS_WEEKLY,
        texts.SCHEDULER_DUE_WEDNESDAY,
        BUCKET_BOSS,
        _cycle(service.CYCLE_WEEKLY),
    ),
    _Kind(
        texts.SCHEDULER_BOSS_MONTHLY,
        texts.SCHEDULER_DUE_MONTH,
        BUCKET_BOSS,
        _cycle(service.CYCLE_MONTHLY),
    ),
    _Kind(texts.SCHEDULER_BOSS, "", BUCKET_BOSS, service.bosses_other_cycle),
    _Kind(texts.SCHEDULER_GUILD, "", BUCKET_GUILD),
)


def sections(hw: Homework, excluded: frozenset[str], day: date) -> list[Section]:
    """남은 것이 있는 제목들. 마감이 오늘인 제목의 항목 수를 더하면 홈의 `N개 남음` 과 같다. 순수."""
    buckets = service.by_bucket(hw, excluded)
    found = []
    for title, due, bucket, pick in SECTIONS:
        left = [item for item in pick(buckets.get(bucket, [])) if not item.done]
        if left:
            items = tuple((service.strip_prefix(i.name), _extra(i)) for i in left)
            today = service.due_today(bucket, left[0], day)  # 한 제목은 마감이 같다
            found.append(Section(title, due, items, today))
    return found


def _extra(item: ContentItem | BossItem) -> str:
    """이름에 덧붙는 값 — 보스는 난이도, 횟수를 세는 항목은 `7/14`."""
    if isinstance(item, BossItem):
        return service.difficulty_ko(item.difficulty)
    if item.category == service.CAT_COUNT:
        return f"{item.now_count}/{item.max_count}"
    return ""


async def detail(deps: Deps, user_id: int, ocid: str, *, fresh: bool = False) -> Screen:
    """고른 캐릭터의 남은 것. 내 것이 아니거나 보여 줄 수 없으면 홈. fresh = 넥슨에서 다시 받는다."""
    if not await has_personal_key(deps.session_factory, user_id):
        return await home.no_key(deps, user_id)
    got = await fetch.load(deps, user_id, fresh=fresh)
    saved = await service.get_subscription(deps.session_factory, user_id)
    excluded = saved.excluded if saved else frozenset()
    day = got.at.date()
    given = ((c.ocid, c.homework) for c in got.characters)
    rows = service.home_rows(given, excluded, day)
    row = next((row for row in rows if row.ocid == ocid), None)
    if row is None:
        return await home.home(deps, user_id)

    hw = next(c.homework for c in got.characters if c.ocid == ocid)
    level = f"Lv.{hw.character_level}" if hw.character_level else ""
    info = " · ".join(filter(None, (level, hw.world_name)))
    faces = await fetch.faces(deps, got, {ocid: home.emotion(row)})
    picture = await asyncio.to_thread(
        render_scheduler_detail, row, info, sections(hw, excluded, day), faces[ocid]
    )
    buttons = [
        home.menu(rows, picked=ocid),
        button(texts.SCHEDULER_ALL, home.HOME_ID),
        button(texts.SCHEDULER_REFRESH, f"{home.CHARACTER_ID}:{ocid}"),
    ]
    return Screen(home.notice(home.hidden(excluded), got.at), buttons, picture)
