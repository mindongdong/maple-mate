"""정시 스케줄러 알림 (ADR-0036 결정 9) — 알림을 켠 사람에게 하루 한 번, 스케줄러 홈 한 장을 DM 으로.

매시 정각 잡의 본체다. 화면은 `home.py` 의 것을 그대로 쓰고 위에 글만 더한다. 보여 줄 것이 없으면
보내지 않고, 넥슨 장애면 홈의 장애 화면을 대신 보낸다(#186).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime, time, timedelta

import discord

from ..bot import drawing, texts
from ..dependencies import Deps
from ..nexon.client import KST
from ..notification.dm import send_alert
from . import home, service

log = logging.getLogger(__name__)


async def run_scheduler_reminder_job(bot: discord.Client, deps: Deps) -> None:
    """이 시각에 받을 사람을 한 명씩. 한 사람의 실패가 다음 사람을 막지 않는다."""
    now = datetime.now(KST)
    await service.forget_alerted(deps.session_factory, now)
    due = await service.subscriptions_at_hour(deps.session_factory, now.hour)
    sent = 0
    for subscription in due:
        user_id = subscription.discord_user_id
        try:
            sent += await _alert(bot, deps, user_id, now)
        except Exception as exc:  # 오류의 글에는 비밀이 섞일 수 있어 종류만 남긴다
            log.warning("스케줄러 알림 실패 (user=%s): %s", user_id, type(exc).__name__)
    log.info("스케줄러 알림: %d시 %d명 중 %d명에게 보냄", now.hour, len(due), sent)


async def _alert(bot: discord.Client, deps: Deps, user_id: int, now: datetime) -> bool:
    """한 사람의 알림. 보냈으면 True."""
    sf = deps.session_factory
    with drawing.patient():
        screen = await home.home(deps, user_id, fresh=True)
    if screen.today is None and not screen.outage:
        return False
    # 보내기 전에 표시한다. 보내다 멈추거나 DM 이 막혔어도 오늘은 다시 보내지 않는다
    if not await service.mark_alerted(sf, user_id, now):
        return False
    if screen.outage:  # 알림 대신 그 화면을 글 없이
        return await send_alert(bot, sf, user_id, **screen.send())
    lines = [texts.SCHEDULER_ALERT_DONE, screen.plan_today]
    if screen.today:
        midnight = datetime.combine(now.date() + timedelta(days=1), time(), KST)
        reset = texts.SCHEDULER_ALERT_RESET.format(at=int(midnight.timestamp()))
        left = texts.SCHEDULER_ALERT_LEFT.format(count=screen.today)
        lines = [left, _bosses(screen), screen.plan_today, f"-# {reset}"]
    elif screen.later:
        lines[0] = texts.SCHEDULER_ALERT_TODAY_DONE.format(count=screen.later)
    if screen.plan_today:  # 홈의 일정 줄과 겹친다
        screen = replace(screen, plan="")
    text = "\n".join(filter(None, lines))
    return await send_alert(bot, sf, user_id, **screen.with_line(text).send())


def _bosses(screen: home.Screen) -> str:
    """오늘 밤 초기화되는 보스를 알리는 한 줄 (#189). 없으면 빈 글."""
    counts = (
        (texts.SCHEDULER_ALERT_WEEKLY_BOSSES, screen.weekly_bosses),
        (texts.SCHEDULER_ALERT_MONTHLY_BOSSES, screen.monthly_bosses),
    )
    bosses = "와 ".join(text.format(count=count) for text, count in counts if count)
    return bosses and texts.SCHEDULER_ALERT_BOSS_RESET.format(bosses=bosses)
