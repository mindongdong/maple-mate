"""썬데이 발송 어댑터 + APScheduler 라이프사이클 (작업지시서 빌드 단위 #3, Q1·Q4·Q7).

전달-무관 service 위에 Discord 발송과 스케줄을 얹는 얇은 어댑터. 봇이 스케줄러를 소유한다
(`start_scheduler`/`shutdown`). 잡 본체(`run_sunday_job`)는 주차 dedup·채널 0개·매칭 0개를
순서대로 가지치기한 뒤 발송한다. 수동 발송(`manual_broadcast_sunday`)도 같은 발송을 쓴다.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import discord
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from .. import switches
from ..bot import emojis, texts
from ..bot.embeds import BRAND_COLOR, DATA_SOURCE
from ..dependencies import Deps
from ..error_log import service as error_log
from ..error_log import summary as ops_summary
from ..guilds import cleanup
from ..history import service as history_cache
from ..leaderboard import service as leaderboard_service
from ..metrics import service as metrics
from ..news.rules import DAY_START_HOUR
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError, to_error_log_type
from ..scheduler.commands import open_button, settings_button
from ..scheduler.home import VIEW_TIMEOUT
from ..share import service as share
from . import notice_service, service
from .dm import send_alert
from .models import NoticeState
from .notice_service import NoticeItem
from .service import SundayEvent

log = logging.getLogger(__name__)

KST_ZONE = ZoneInfo("Asia/Seoul")
# 썬데이: 매일 10:10~21:10 KST 매시. 넥슨은 그 주의 마지막 영업일 10시에 올린다. 휴일을 계산하지 않고
# 올라온 것을 보면 보낸다(#380). 보낸 주에는 넥슨을 부르지 않는다. 놓친 회차는 다음 시각에 다시 본다.
SUNDAY_FIRST_HOUR, SUNDAY_LAST_HOUR, SUNDAY_MINUTE = 10, 21, 10
SUNDAY_MISFIRE_GRACE = 50 * 60
# 이 요일의 마지막 회차까지 보내지 못했으면 운영 요약에 알린다. 그 뒤로도 일요일까지 계속 본다.
SUNDAY_DEADLINE_WEEKDAY = 4  # 금요일

# /공지알림 폴링: 24시간 매 30분(정각·30분) KST. 심야 버그픽스 공지도 아침에 몰아보내지 않고
# 게시 후 ~30분 내 개별 발송한다(design §3.6 개정). 발송 대상은 공지+업데이트(이벤트 제외).
NOTICE_MINUTE = "0,30"

# 운영 요약: 매일 09:00 KST.
OPS_SUMMARY_HOUR, OPS_SUMMARY_MINUTE = 9, 0

# 계정 갱신: 매일 08:20 KST(#109). 경험치 기록보다 먼저 돌아 새 캐릭터가 그날부터 잡힌다. 다른 잡의 분과
# 08:00(소식의 하루가 바뀌는 때)을 피한다. 놓친 날은 1시간까지만 따라잡고 다음 날 한다.
ACCOUNT_SYNC_HOUR, ACCOUNT_SYNC_MINUTE = 8, 20
ACCOUNT_SYNC_MISFIRE_GRACE = 3600

# 경험치 기록: 매일 10:00 KST(작업지시서 #7). 이번 주의 경험치 그래프를 아직 올리지 않은 서버면 이어서 올린다(#269). 10:00 D-1 미준비면 그 캐릭만 그날 제외.
EXP_HOUR, EXP_MINUTE = 10, 0
# 봇이 10:00에 꺼져 있었으면 당일 안에 켜질 때 따라잡기. 10:00~자정 ≈ 13h59m.
EXP_MISFIRE_GRACE_SAME_DAY = 13 * 3600 + 59 * 60
# 한 메시지 임베드 상한(디스코드). 신규 다건이 이를 넘으면 여러 메시지로 쪼개 보낸다.
EMBEDS_PER_MESSAGE = 10

# 스케줄러 알리미: 매시 정각(분=0) 디스패치. 그 시(hour) per-user 구독을 조회해 DM(ADR-0012 결정 4).
SCHEDULER_REMINDER_MINUTE = 0
# 놓친 정시 알림은 30분까지만 따라잡는다. 받을 사람을 지금의 시(hour)로 찾으므로 그 시를 넘기면 안 되고,
# 이미 받은 사람은 하루 한 번 표시(#183)로 빠진다.
SCHEDULER_REMINDER_MISFIRE_GRACE = 30 * 60

# 문의의 답(#161): 분류가 끝난 문의가 있는지 10분마다 본다.
CS_ANSWERS_EVERY = timedelta(minutes=10)

# 서버 소식: 08:00~00:45 매 15분(넥슨 캐릭터 데이터 평균 반영 15분). 새벽은 쉰다(ADR-0031).
NEWS_HOUR, NEWS_MINUTE = f"0,{DAY_START_HOUR}-23", "*/15"

# 강화 기록 미리 받기: 다른 잡의 분을 피해 매시 5분과 35분(#400). 백업이 도는 04시대는 쉰다.
LUCK_HOUR, LUCK_MINUTE = "0-3,5-23", "5,35"

# 잡의 마지막 실행 시각은 notice_state 에 `job:<id>` 행의 updated_at 으로 둔다(#154).
JOB_KEY = "job:"
# 예정 시각에서 이만큼 지나도 실행 기록이 없으면 늦은 잡으로 본다.
JOB_LATE_AFTER = timedelta(hours=1)
# 놓친 잡 다시 돌리기(#157). 잡 정보가 메모리에만 있어 봇이 다시 뜨면 그사이의 예정이 사라진다.
CATCH_UP_EVERY = timedelta(minutes=10)
CATCH_UP_FIRST = timedelta(seconds=30)  # 봇이 뜨고 첫 확인까지
CATCH_UP_TRIES = 3  # 같은 예정 시각을 다시 돌리는 횟수
# `catch_up:<id>` 행의 last_identifier 에 "<예정 시각> <횟수>". 잡이 봇을 죽여도 횟수가 남는다.
CATCH_UP_KEY = "catch_up:"
_JUST_DUE = timedelta(minutes=1)  # 방금 시작했을 잡은 스케줄러에 맡긴다
_running: set[str] = set()  # 이 봇에서 도는 중인 잡
STOP_WAIT = 10.0  # 봇을 끌 때 도는 잡을 기다리는 초(#365)
# 봇을 끌 때 기다리지 않는 잡. 오래 걸리고, 보내는 것이 없고, 끊겨도 다음 봇이 이어 받는다(#400)
_RESUMES = {"luck_backfill"}

# 봇 밖에서 도는 잡. 끝나면 같은 자리에 시각을 남긴다(ops/backup/backup.sh, #159). 시각을 바꾸면
# Railway 예약 서비스의 Cron Schedule 도 바꾼다.
OUTSIDE_JOBS = {"db_backup": CronTrigger(hour=4, minute=40, timezone=KST_ZONE)}


def build_event_embeds(events: Sequence[SundayEvent]) -> list[discord.Embed]:
    """이벤트 → 임베드(클릭 제목 + 기간 + 작은 썸네일 + 상세 배너 큰 이미지). 순수 — 단위테스트 대상(Q6).

    `thumbnail_url`=목록의 작은 썸네일(우상단), `detail_image_url`=상세 본문 배너(본문 하단 큰 이미지).
    둘 다 None 가드 — 없으면 해당 이미지 생략. 링크와 이미지는 넥슨의 주소만 쓴다(수동 발송도 같다).
    """
    embeds: list[discord.Embed] = []
    for event in events:
        embed = discord.Embed(
            title=emojis.with_title("cheer", event.title),  # 주말 강화 예고(ADR-0029)
            url=service.nexon_url(event.url),
            description=event.period_text,
            color=BRAND_COLOR,
        )
        if thumbnail := service.nexon_url(event.thumbnail_url):
            embed.set_thumbnail(url=thumbnail)
        if image := service.nexon_url(event.detail_image_url):
            embed.set_image(url=image)
        embed.set_footer(text=DATA_SOURCE)  # 넥슨 결과데이터 출처표시(제6조④)
        embeds.append(embed)
    return embeds


async def _resolve_channel(
    bot: discord.Client, guild_id: int, channel_id: int
) -> discord.abc.Messageable | None:
    """채널 해석: 캐시(`get_channel`) → 실패 시 `fetch_channel` 폴백. 끝내 실패면 앱로그만(Q7)."""
    channel = bot.get_channel(channel_id)
    if channel is not None:
        return channel  # type: ignore[return-value]
    try:
        return await bot.fetch_channel(channel_id)  # type: ignore[return-value]
    except Exception as exc:  # NotFound/Forbidden 과 연결 끊김
        log.warning(
            "채널 해석 실패 (guild=%s channel=%s): %s", guild_id, channel_id, exc
        )
        return None


def _dm_view() -> discord.ui.View:
    view = discord.ui.View(timeout=VIEW_TIMEOUT)
    view.add_item(open_button())
    view.add_item(settings_button("alert", texts.SCHEDULER_ALERT_SETTINGS))
    return view


async def _dm_embeds(
    bot: discord.Client,
    deps: Deps,
    user_ids: Sequence[int],
    embeds: Sequence[discord.Embed],
) -> int:
    """공지·썬데이 개인 구독자(distinct user)에게 임베드 DM(10개씩 배치, ADR-0017). 보낸 user 수 반환.

    user_ids 는 dm_subscriber_users 가 이미 distinct(글로벌 콘텐츠 디듀프, 결정 6). DM 차단·실패는
    send_alert 가 앱로그만 남기고 False(차단이면 다음부터 멈춘다, #131) — 한 묶음 실패 시 그 user 의 나머지 묶음은 건너뛴다(채널 패턴).
    마지막 메시지에 스케줄러로 가는 버튼을 단다(ADR-0036 결정 11).
    """
    if not embeds or not user_ids:
        return 0
    batches = [
        list(embeds[i : i + EMBEDS_PER_MESSAGE])
        for i in range(0, len(embeds), EMBEDS_PER_MESSAGE)
    ]
    sent = 0
    for user_id in user_ids:
        delivered = False
        for batch in batches:
            last = {"view": _dm_view()} if batch is batches[-1] else {}
            try:
                if not await send_alert(
                    bot, deps.session_factory, user_id, embeds=batch, **last
                ):
                    break
            except Exception as exc:  # 한 사람의 오류가 다음 사람을 막지 않는다
                log.warning("알림 발송 실패 (user=%s): %s", user_id, type(exc).__name__)
                break
            delivered = True
        if delivered:
            sent += 1
    return sent


async def broadcast_sunday(
    bot: discord.Client,
    channels: Sequence[tuple[int, int]],
    events: Sequence[SundayEvent],
) -> int:
    """채널 목록에 썬데이 임베드 발송(재사용 가능). 다중 매칭은 단일 메시지 다중 임베드(Q6).

    채널/발송 실패는 앱로그만 남기고 계속(디스코드 발송 실패는 error_log 미적재 — Q7,
    enum·설계 경계 보존). 발송에 성공한 채널 수를 반환.
    """
    embeds = build_event_embeds(events)
    if not embeds:
        return 0
    sent = 0
    for guild_id, channel_id in channels:
        channel = await _resolve_channel(bot, guild_id, channel_id)
        if channel is None:
            continue
        try:
            await channel.send(embeds=embeds)
            sent += 1
        except Exception as exc:  # 한 채널의 오류가 다음 채널을 막지 않는다
            log.warning(
                "썬데이 발송 실패 (guild=%s channel=%s): %s", guild_id, channel_id, exc
            )
    return sent


async def _mark_sunday(deps: Deps, week_id: str) -> None:
    """그 주를 보낸 것으로 적는다. 적지 못하면 프로세스가 기억해 다음 회차에 표시만 다시 적는다."""
    deps.unmarked_sundays.add(week_id)
    try:
        await service.mark_week_sent(deps.session_factory, week_id)
    except Exception as exc:  # 여기서 멈추면 회차마다 다시 보낸다
        kind = type(exc).__name__
        log.warning("썬데이 표시 실패 (%s): %s", week_id, kind)
        await error_log.record(
            deps.session_factory,
            error_type="internal",
            command="썬데이",
            detail=texts.SUNDAY_UNMARKED.format(kind=kind),
        )
    else:
        deps.unmarked_sundays.discard(week_id)


async def _send_sunday(
    bot: discord.Client,
    deps: Deps,
    channels: Sequence[tuple[int, int]],
    dm_users: Sequence[int],
    events: Sequence[SundayEvent],
    week_id: str,
) -> tuple[int, int]:
    """채널과 개인 DM 에 보내고 그 주를 마킹한다. (보낸 채널 수, 보낸 사람 수) 반환.

    처음 한 곳이 받은 바로 뒤에 마킹한다. 보내다 멈춘 잡을 다시 돌려도(#157) 두 번 나가지 않고, 아무도
    못 받았으면 다음 시각에 다시 보낸다. 일부만 실패한 곳에는 다시 보내지 않는다.
    """
    embeds = build_event_embeds(events)
    sent = dm_sent = 0
    for channel in channels:
        got = await broadcast_sunday(bot, [channel], events)
        if got and not sent:
            await _mark_sunday(deps, week_id)
        sent += got
    for user_id in dm_users:
        got = await _dm_embeds(bot, deps, [user_id], embeds)
        if got and not (sent or dm_sent):
            await _mark_sunday(deps, week_id)
        dm_sent += got
    log.info(
        "썬데이 발송: 이벤트 %d건 → 채널 %d/%d · 개인 DM %d/%d",
        len(events),
        sent,
        len(channels),
        dm_sent,
        len(dm_users),
    )
    return sent, dm_sent


async def manual_broadcast_sunday(
    bot: discord.Client, deps: Deps, event: SundayEvent
) -> tuple[int, int, int]:
    """운영자 수동 발송: 채널과 개인 DM 에 즉시 발송. (보낸 채널, 전체 채널, 보낸 사람) 반환.

    자동 run_sunday_job 과 달리 already_sent_this_week 체크 없음(운영자 override, #2).
    """
    channels = await service.enabled_sunday_channels(deps.session_factory)
    dm_users = await service.dm_subscriber_users(
        deps.session_factory, service.KIND_SUNDAY
    )
    week_id = service.current_week_id(datetime.now(KST))
    sent, dm_sent = await _send_sunday(bot, deps, channels, dm_users, [event], week_id)
    return sent, len(channels), dm_sent


async def run_sunday_job(bot: discord.Client, deps: Deps) -> None:
    """정기 잡: 주차 체크→스킵 / 채널·구독자 0→스킵 / 이번 주 것 0→스킵 / 채널 발송 + 개인 DM, 처음 받은 곳 뒤에 마킹.

    채널 발송과 병행해 개인 DM 구독자(kind=sunday)에게도 같은 이벤트를 DM 한다(ADR-0017).
    공지·썬데이는 글로벌 콘텐츠라 user distinct(dm_subscriber_users) 로 다중 길드 중복을 막는다.
    주차 마커는 채널과 DM 이 함께 쓴다. 보내지 못한 회차는 다음 시각에 처음부터 다시 한다(#380).
    보냈는데 마커를 적지 못했으면 다음 시각에 마커만 다시 적는다.
    """
    session_factory = deps.session_factory
    now = datetime.now(KST)
    week_id = service.current_week_id(now)

    if week_id in deps.unmarked_sundays:
        log.info("썬데이 잡 스킵: %s 이미 발송됨. 표시만 다시 적음", week_id)
        await _mark_sunday(deps, week_id)
        return
    if await service.already_sent_this_week(session_factory, week_id):
        log.info("썬데이 잡 스킵: %s 이미 발송됨", week_id)
        return

    channels = await service.enabled_sunday_channels(session_factory)
    dm_users = await service.dm_subscriber_users(session_factory, service.KIND_SUNDAY)
    if not channels and not dm_users:
        log.info("썬데이 잡 스킵: 알림 켠 채널·구독자 없음(넥슨 호출 안 함)")
        return

    events: list[SundayEvent] = []
    try:
        events = await service.select_sunday_events(deps.nexon, now)
    except NexonAPIError as exc:
        log.warning("썬데이 이벤트 페치 실패: %s", exc)
        await error_log.record(
            session_factory,
            error_type=to_error_log_type(exc.error_class) or "nexon_api",
            command="썬데이",
            detail=f"{exc.code}: {exc.message}"[:500],
        )

    if events and any(
        await _send_sunday(bot, deps, channels, dm_users, events, week_id)
    ):
        return
    log.info("썬데이 잡: %s 아직 보내지 못함(이벤트 %d건)", week_id, len(events))
    if now.weekday() == SUNDAY_DEADLINE_WEEKDAY and now.hour >= SUNDAY_LAST_HOUR:
        await error_log.record(
            session_factory,
            error_type="sunday_missing",
            command="썬데이",
            detail=texts.SUNDAY_MISSING,
        )


async def _fetch_admin_channel(
    bot: discord.Client, channel_id: int
) -> discord.abc.Messageable | None:
    """어드민 채널 해석: 캐시 → fetch 폴백. 실패 시 앱로그만(guild 인자 없음)."""
    try:
        return await bot.fetch_channel(channel_id)  # type: ignore[return-value]
    except discord.HTTPException as exc:
        log.warning("운영 요약 채널 해석 실패 (channel=%s): %s", channel_id, exc)
        return None


def build_ops_summary_embed(
    s: ops_summary.OpsSummary, ref_date
) -> discord.Embed | None:
    """OpsSummary → 운영 요약 임베드. 비면 None(순수 — 단위테스트 대상).

    색: 앱키 실패 ≥1 → 빨강 / 아니면 BRAND_COLOR. 섹션 순서 앱키→미상→헬스, 있는 것만.
    """
    if s.is_empty:
        return None
    color = discord.Color.red() if s.app_key_failures else BRAND_COLOR
    embed = discord.Embed(title=f"🛠 운영 요약 · {ref_date:%Y-%m-%d}", color=color)

    # 🚨 앱키 실패 섹션
    if s.app_key_failures:
        lines = [f"{s.app_key_failures}건 — 봇 앱 키 인증 실패(봇 전체 마비 가능)"]
        if s.app_key_recent_detail:
            lines.append(f"최근: {s.app_key_recent_detail}")
        embed.add_field(name="🚨 봇 앱 키 실패", value="\n".join(lines), inline=False)

    # 🔧 미상 장비 섹션
    if s.unmatched:
        item_lines = [f"`{name}` ×{cnt}" for name, cnt in s.unmatched]
        if s.unmatched_kinds > len(s.unmatched):
            item_lines.append(f"…외 {s.unmatched_kinds - len(s.unmatched)}종")
        embed.add_field(
            name="🔧 미상 장비 레벨", value="\n".join(item_lines), inline=False
        )

    # ⚠️ 헬스 섹션(타입별 필드)
    for entry in s.health:
        lines = [f"{entry.count}건"]
        if entry.by_command:
            lines.append(" · ".join(f"{cmd} {cnt}" for cmd, cnt in entry.by_command))
        if entry.recent_detail:
            lines.append(f"최근: {entry.recent_detail}")
        embed.add_field(
            name=f"⚠️ {entry.error_type}", value="\n".join(lines), inline=False
        )

    embed.set_footer(text=f"데이터 기준: {ref_date:%Y-%m-%d} KST")
    return embed


async def run_ops_summary_job(bot: discord.Client, deps: Deps) -> None:
    """09:00 잡: 집계 → (비어있지 않으면)ADMIN_CHANNEL 발송 → prune. 발송과 prune 독립."""
    now = datetime.now(KST)
    rows = await ops_summary.fetch_yesterday_errors(deps.session_factory, now)
    s = ops_summary.aggregate(rows)
    ref_date = (now.astimezone(KST) - timedelta(days=1)).date()
    embed = build_ops_summary_embed(s, ref_date)
    if embed is not None:  # 0건이면 발송 생략(Q3)
        channel = bot.get_channel(
            deps.config.admin_channel_id
        ) or await _fetch_admin_channel(bot, deps.config.admin_channel_id)
        if channel is not None:
            try:
                await channel.send(embed=embed)
            except discord.HTTPException as exc:  # 발송 실패는 앱로그만(자기참조 차단)
                log.warning("운영 요약 발송 실패: %s", exc)
    pruned = await ops_summary.prune_old_errors(
        deps.session_factory, now
    )  # 발송 여부와 독립
    # history_cache prune(date 기준 400일, D4)은 같은 일일 잡에 편승.
    pruned_cache = await history_cache.prune_old_history_cache(
        deps.session_factory, now
    )
    # exp_snapshot prune(snapshot_date 기준 90일, 작업지시서 Q12)도 같은 일일 잡에 편승.
    pruned_exp = await leaderboard_service.prune_old_snapshots(
        deps.session_factory, now
    )
    log.info(
        "운영 요약: 발송=%s, error_log prune=%d행, history_cache prune=%d행, "
        "exp_snapshot prune=%d행",
        embed is not None,
        pruned,
        pruned_cache,
        pruned_exp,
    )
    await metrics.daily(bot, deps)  # 서버 수와 등록자 수(#133)
    await cleanup.sync(bot, deps)  # 나간 서버 정리(#149)도 같은 일일 잡에 편승


def build_notice_embeds(items: Sequence[NoticeItem]) -> list[discord.Embed]:
    """공지 → 임베드(클릭 제목 + 등록일, design §3.6). 순수 — 단위테스트 대상."""
    embeds: list[discord.Embed] = []
    for item in items:
        embed = discord.Embed(
            title=emojis.with_title("hello", item.title),  # 공지 알림(ADR-0029)
            url=service.nexon_url(item.url),
            description=item.date_text,
            color=BRAND_COLOR,
        )
        embed.set_footer(text=DATA_SOURCE)  # 넥슨 결과데이터 출처표시(제6조④)
        embeds.append(embed)
    return embeds


async def broadcast_notices(
    bot: discord.Client,
    channels: Sequence[tuple[int, int]],
    items: Sequence[NoticeItem],
) -> int:
    """채널 목록에 신규 공지 임베드 발송. 다건은 10개씩 묶어 여러 메시지로(디스코드 임베드 상한).

    채널/발송 실패는 앱로그만 남기고 계속(썬데이와 동일 정책 — 디스코드 실패는 error_log 미적재).
    한 채널이라도 발송에 성공하면 카운트. 한 묶음 실패 시 그 채널의 나머지 묶음은 건너뛴다.
    """
    embeds = build_notice_embeds(items)
    if not embeds:
        return 0
    batches = [
        embeds[i : i + EMBEDS_PER_MESSAGE]
        for i in range(0, len(embeds), EMBEDS_PER_MESSAGE)
    ]
    sent = 0
    for guild_id, channel_id in channels:
        channel = await _resolve_channel(bot, guild_id, channel_id)
        if channel is None:
            continue
        delivered = False
        for batch in batches:
            try:
                await channel.send(embeds=batch)
                delivered = True
            except Exception as exc:  # 한 채널의 오류가 다음 채널을 막지 않는다
                log.warning(
                    "공지 발송 실패 (guild=%s channel=%s): %s",
                    guild_id,
                    channel_id,
                    exc,
                )
                break
        if delivered:
            sent += 1
    return sent


async def _poll_notice_category(
    bot: discord.Client,
    deps: Deps,
    channels: Sequence[tuple[int, int]],
    dm_users: Sequence[int],
    category: str,
    fetch: Callable[[], Awaitable[list[dict]]],
) -> None:
    """한 카테고리(공지 또는 업데이트) 1회 폴링: 페치→파싱→신규선별→마킹→채널 발송 + 개인 DM.

    페치 실패는 error_log 적재 후 마킹 없이 반환(다음 폴링 재시도). baseline(last_id None)은
    발송 없이 최대 id 만 마킹해 과거 공지 폭주를 막는다(design §3.6). 마커는 채널·DM 공유라
    DM 도 같은 신규분을 1회만 받는다(ADR-0017).
    """
    try:
        raw = await fetch()
    except NexonAPIError as exc:
        log.warning("공지 폴링 페치 실패 (%s): %s", category, exc)
        await error_log.record(
            deps.session_factory,
            error_type=to_error_log_type(exc.error_class) or "nexon_api",
            command="공지알림",
            detail=f"{category} {exc.code}: {exc.message}"[:500],
        )
        return

    items = notice_service.parse_notices(raw)
    if not items:
        return

    last_id = await notice_service.get_last_notice_id(deps.session_factory, category)
    new_items = notice_service.select_new(items, last_id)
    # 마커는 전진만(절대 후퇴 금지). 페이지가 일시적으로 짧게 와 max id 가 last_id 보다 작아도
    # 마커를 낮추지 않는다 — 낮추면 이미 보낸 공지를 다음 폴링에 중복 재발송하게 됨.
    # 보내기 전에 적는다. 보내다 멈춰도 다음 폴링이 같은 공지를 되풀이하지 않는다. 한 곳도 못 받았으면 되돌린다.
    # baseline(last_id None) 포함, marker > last_id 일 때만 기록(items 비어있지 않으므로 marker 는 int).
    marker = notice_service.latest_id(items)
    if marker is not None and (last_id is None or marker > last_id):
        await notice_service.set_last_notice_id(deps.session_factory, category, marker)
    if new_items:
        sent = await broadcast_notices(bot, channels, new_items)
        dm_sent = (
            await _dm_embeds(bot, deps, dm_users, build_notice_embeds(new_items))
            if dm_users
            else 0
        )
        if not sent and not dm_sent:  # 아무도 못 받았다. 다음 폴링에서 다시 보낸다
            await notice_service.set_last_notice_id(
                deps.session_factory, category, last_id
            )
        log.info(
            "공지 발송(%s): 신규 %d건 → 채널 %d/%d · 개인 DM %d/%d",
            category,
            len(new_items),
            sent,
            len(channels),
            dm_sent,
            len(dm_users),
        )


async def run_notice_job(bot: discord.Client, deps: Deps) -> None:
    """정기 잡: 채널·구독자 0이면 넥슨 호출 없이 스킵, 있으면 공지·업데이트 두 카테고리 폴링.

    채널 발송과 병행해 개인 DM 구독자(kind=notice)에게도 신규분을 보낸다(ADR-0017, user distinct).
    """
    channels = await notice_service.enabled_notice_channels(deps.session_factory)
    dm_users = await service.dm_subscriber_users(
        deps.session_factory, service.KIND_NOTICE
    )
    if not channels and not dm_users:
        log.info("공지 잡 스킵: 알림 켠 채널·구독자 없음(넥슨 호출 안 함)")
        return

    await _poll_notice_category(
        bot, deps, channels, dm_users, notice_service.NOTICE_CATEGORY, deps.nexon.notice
    )
    await _poll_notice_category(
        bot,
        deps,
        channels,
        dm_users,
        notice_service.NOTICE_UPDATE_CATEGORY,
        deps.nexon.notice_update,
    )


async def run_share_job(bot: discord.Client, deps: Deps) -> None:
    await share.sweep(deps)


# 저장소를 오래 기다릴 수 있어 트랜잭션을 열지 않고 도는 잡(#367)
_WITHOUT_TRANSACTION = {"share_links"}


@asynccontextmanager
async def _without_transaction(deps: Deps) -> AsyncIterator[AsyncSession]:
    """SQL 마다 바로 커밋하는 세션. 잠금은 연결에 묶인다. 연결을 돌려주지 않고 닫아 잠금이 남지 않게 한다."""
    engine = deps.session_factory.kw["bind"]
    async with engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        try:
            async with deps.session_factory(bind=conn) as session:
                yield session
        finally:
            await conn.invalidate()


async def _run_once(
    job_id: str,
    job: Callable[[discord.Client, Deps], Awaitable[None]],
    bot: discord.Client,
    deps: Deps,
) -> None:
    """DB 잠금을 잡은 봇만 잡을 실행한다 — 배포로 봇 두 개가 함께 떠 있으면 같은 알림이 두 번 나간다.

    잠금은 트랜잭션에 묶여 있어, 끝나거나 연결이 끊기면 저절로 풀린다(`_WITHOUT_TRANSACTION` 의 잡은 연결에
    묶인다). 예외 없이 끝난 잡만 시작한 시각을 남긴다. 스위치로 꺼진 잡은 돌지 않고 시각도 남기지 않는다(#156).
    """
    if switches.is_off(switches.JOBS.get(job_id)):
        log.info("잡 스킵: 꺼진 기능 (%s)", job_id)
        return
    key = func.hashtext(JOB_KEY + job_id)
    if job_id in _WITHOUT_TRANSACTION:
        lock, opened = func.pg_try_advisory_lock(key), _without_transaction(deps)
    else:
        lock, opened = func.pg_try_advisory_xact_lock(key), deps.session_factory()
    async with opened as session:
        if not await session.scalar(select(lock)):
            log.info("잡 스킵: 다른 봇이 실행 중 (%s)", job_id)
            return
        started = datetime.now(KST)
        _running.add(job_id)
        try:
            await job(bot, deps)
            await mark_run(session, job_id, started)
            await session.commit()
        finally:
            _running.discard(job_id)


async def mark_run(session: AsyncSession, job_id: str, at: datetime) -> None:
    await session.execute(
        pg_insert(NoticeState)
        .values(category=JOB_KEY + job_id, updated_at=at)
        .on_conflict_do_update(index_elements=["category"], set_={"updated_at": at})
    )


async def last_runs(
    session_factory: async_sessionmaker[AsyncSession],
) -> dict[str, datetime]:
    """잡 id → 마지막으로 예외 없이 끝난 실행의 시작 시각."""
    async with session_factory() as session:
        rows = await session.execute(
            select(NoticeState.category, NoticeState.updated_at).where(
                NoticeState.category.startswith(JOB_KEY)
            )
        )
        return {category.removeprefix(JOB_KEY): at for category, at in rows}


def missed_jobs(
    scheduler: AsyncIOScheduler, runs: dict[str, datetime], now: datetime
) -> dict[str, datetime]:
    """다시 돌릴 잡 id → 놓친 예정 시각. 유예(misfire_grace_time)를 따로 주지 않은 잡은 다음 차례를 기다린다."""
    missed: dict[str, datetime] = {}
    for job in scheduler.get_jobs():
        grace = timedelta(seconds=job.misfire_grace_time)
        due = job.trigger.get_next_fire_time(None, now - grace)
        if due > now - _JUST_DUE or job.id in _running:
            continue
        if switches.is_off(switches.JOBS.get(job.id)):
            continue
        last = runs.get(job.id)
        if last is None or last < due:
            missed[job.id] = due
    return missed


async def run_catch_up_job(bot: discord.Client, deps: Deps) -> None:
    """놓친 잡의 다음 실행을 지금으로 당긴다. 실행은 평소처럼 `_run_once` 가 한다."""
    if bot.discord_state() != "ok":
        return  # 보내지 못한 채 끝나면 돈 것으로 남는다
    await switches.refresh(deps.session_factory)  # 뜰 때 읽지 못했을 수 있다
    runs = await last_runs(deps.session_factory)
    now = datetime.now(KST)
    for job_id, due in missed_jobs(bot.scheduler, runs, now).items():
        if await _take_try(deps.session_factory, job_id, due):
            log.info("놓친 잡을 다시 돌림: %s (예정 %s)", job_id, due)
            bot.scheduler.modify_job(job_id, next_run_time=now)


async def _take_try(
    session_factory: async_sessionmaker[AsyncSession], job_id: str, due: datetime
) -> bool:
    """이 예정 시각을 다시 돌리는 횟수를 먼저 센다. 다 썼으면 False."""
    key, at = CATCH_UP_KEY + job_id, f"{due:%Y-%m-%dT%H:%M}"
    async with session_factory() as session:
        row = await session.get(NoticeState, key)
        before, _, count = ((row and row.last_identifier) or "").partition(" ")
        tries = int(count) if before == at else 0
        if tries >= CATCH_UP_TRIES:
            return False
        await session.merge(
            NoticeState(category=key, last_identifier=f"{at} {tries + 1}")
        )
        await session.commit()
    return True


def job_states(
    scheduler: AsyncIOScheduler,
    runs: dict[str, datetime] | None,
    since: datetime,
    now: datetime,
) -> dict[str, dict[str, str | None]]:
    """`/health`용 잡별 상태. since 는 봇이 뜬 시각으로, 기록이 없는 잡은 이때부터 늦음을 센다.

    runs 가 None(DB를 읽지 못함)이면 늦었는지 알 수 없어 전부 unknown. 봇 밖의 잡은 켜지 않은 곳(테스트
    봇, 로컬)이 있어, 기록이 없으면 계속 waiting.
    """
    states: dict[str, dict[str, str | None]] = {}
    triggers = {job.id: job.trigger for job in scheduler.get_jobs()} | OUTSIDE_JOBS
    for job_id, trigger in triggers.items():
        last = (runs or {}).get(job_id)
        due = trigger.get_next_fire_time(last or since, now)
        if switches.is_off(switches.JOBS.get(job_id)):
            state = "off"
        elif runs is None:
            state = "unknown"
        elif now > due + JOB_LATE_AFTER and (last or job_id not in OUTSIDE_JOBS):
            state = "late"
        else:
            state = "ok" if last else "waiting"
        states[job_id] = {
            "state": state,
            "last_run": last and last.astimezone(KST).isoformat(timespec="seconds"),
        }
    return states


def start_scheduler(bot: discord.Client, deps: Deps) -> AsyncIOScheduler:
    """KST 스케줄러 생성 + 썬데이·공지 잡 등록 후 시작."""
    scheduler = AsyncIOScheduler(timezone=KST_ZONE)
    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(
            hour=f"{SUNDAY_FIRST_HOUR}-{SUNDAY_LAST_HOUR}",
            minute=SUNDAY_MINUTE,
            timezone=KST_ZONE,
        ),
        args=["sunday", run_sunday_job, bot, deps],
        id="sunday",
        name="썬데이 알림",
        misfire_grace_time=SUNDAY_MISFIRE_GRACE,
        coalesce=True,
    )
    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(minute=NOTICE_MINUTE, timezone=KST_ZONE),
        args=["notice", run_notice_job, bot, deps],
        id="notice",
        name="공지 알림",
        coalesce=True,
        max_instances=1,  # 마커 read-modify-write 가 비트랜잭션이라 중복 실행 시 중복 발송 위험 → 명시.
    )
    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(
            hour=OPS_SUMMARY_HOUR, minute=OPS_SUMMARY_MINUTE, timezone=KST_ZONE
        ),
        args=["ops_summary", run_ops_summary_job, bot, deps],
        id="ops_summary",
        name="운영 요약",
        coalesce=True,
        max_instances=1,
    )
    # 파일 비대화·순환 import 방지를 위해 잡 함수는 여기서 지연 import(작업지시서 #7).
    from ..leaderboard.broadcast import run_exp_snapshot_job

    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(hour=EXP_HOUR, minute=EXP_MINUTE, timezone=KST_ZONE),
        args=["exp_snapshot", run_exp_snapshot_job, bot, deps],
        id="exp_snapshot",
        name="경험치 기록",
        misfire_grace_time=EXP_MISFIRE_GRACE_SAME_DAY,
        coalesce=True,
        max_instances=1,
    )
    # 스케줄러 알리미: 매시 정각 1개 잡이 그 시(hour) per-user 구독을 조회해 DM 발송(ADR-0012
    # 결정 4 — per-minute 디스패처 회피).
    from ..scheduler.broadcast import run_scheduler_reminder_job

    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(minute=SCHEDULER_REMINDER_MINUTE, timezone=KST_ZONE),
        args=["scheduler_reminder", run_scheduler_reminder_job, bot, deps],
        id="scheduler_reminder",
        name="스케줄러 알리미",
        misfire_grace_time=SCHEDULER_REMINDER_MISFIRE_GRACE,
        coalesce=True,
        max_instances=1,
    )
    from ..news.broadcast import run_news_job  # 순환 import 회피

    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(hour=NEWS_HOUR, minute=NEWS_MINUTE, timezone=KST_ZONE),
        args=["news", run_news_job, bot, deps],
        id="news",
        name="서버 소식",
        misfire_grace_time=600,  # 08:00 을 놓치면 밤사이 묶음이 사라진다
        coalesce=True,
        max_instances=1,
    )
    from ..registration.auto_sync import run_account_sync_job  # 순환 import 회피

    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(
            hour=ACCOUNT_SYNC_HOUR, minute=ACCOUNT_SYNC_MINUTE, timezone=KST_ZONE
        ),
        args=["account_sync", run_account_sync_job, bot, deps],
        id="account_sync",
        name="계정 갱신",
        misfire_grace_time=ACCOUNT_SYNC_MISFIRE_GRACE,
        coalesce=True,
        max_instances=1,
    )
    from ..compare import warm  # 순환 import 회피

    scheduler.add_job(
        _run_once,
        trigger=IntervalTrigger(
            seconds=int(warm.EVERY.total_seconds()), timezone=KST_ZONE
        ),
        args=["compare_warm", warm.run_warm_job, bot, deps],
        id="compare_warm",
        name="비교 미리 받기",
        next_run_time=datetime.now(KST) + warm.FIRST,
        coalesce=True,
        max_instances=1,
    )
    from ..cs.answers import run_answers_job

    scheduler.add_job(
        _run_once,
        trigger=IntervalTrigger(
            seconds=int(CS_ANSWERS_EVERY.total_seconds()), timezone=KST_ZONE
        ),
        args=["cs_answers", run_answers_job, bot, deps],
        id="cs_answers",
        name="문의의 답",
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_once,
        trigger=IntervalTrigger(
            seconds=int(CATCH_UP_EVERY.total_seconds()), timezone=KST_ZONE
        ),
        args=["catch_up", run_catch_up_job, bot, deps],
        id="catch_up",
        name="놓친 잡 다시 돌리기",
        next_run_time=datetime.now(KST) + CATCH_UP_FIRST,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(hour=LUCK_HOUR, minute=LUCK_MINUTE, timezone=KST_ZONE),
        args=["luck_backfill", warm.run_luck_job, bot, deps],
        id="luck_backfill",
        name="강화 기록 미리 받기",
        next_run_time=datetime.now(KST) + warm.LUCK_FIRST,
        coalesce=True,
        max_instances=1,
    )
    scheduler.add_job(
        _run_once,
        trigger=IntervalTrigger(
            seconds=int(share.EVERY.total_seconds()), timezone=KST_ZONE
        ),
        args=["share_links", run_share_job, bot, deps],
        id="share_links",
        name="공유 링크 지우기",
        next_run_time=datetime.now(KST) + share.FIRST,
        coalesce=True,
        max_instances=1,
    )
    from ..plan.broadcast import run_plan_job  # 순환 import 회피

    # 일정은 정각과 30분에 시작한다. 매분 0초에 돌아 알림과 시작이 제때 나간다(#413)
    scheduler.add_job(
        _run_once,
        trigger=CronTrigger(minute="*", timezone=KST_ZONE),
        args=["plans", run_plan_job, bot, deps],
        id="plans",
        name="일정 알림",
        misfire_grace_time=30,
        coalesce=True,
        max_instances=1,
    )
    scheduler.start()
    log.info(
        "스케줄러 시작: 썬데이(매일 %02d~%02d시 매시 :%02d)·공지(매 30분)·계정 갱신(%02d:%02d)·경험치(%02d:%02d)·스케줄러 알리미(매시 :%02d) KST 잡 등록",
        SUNDAY_FIRST_HOUR,
        SUNDAY_LAST_HOUR,
        SUNDAY_MINUTE,
        ACCOUNT_SYNC_HOUR,
        ACCOUNT_SYNC_MINUTE,
        EXP_HOUR,
        EXP_MINUTE,
        SCHEDULER_REMINDER_MINUTE,
    )
    return scheduler


async def finish_jobs(scheduler: AsyncIOScheduler) -> None:
    """새 잡을 시작하지 않고 도는 잡을 기다린다. 넘기면 봇이 닫힐 때 끊기고 다음 봇이 놓친 잡으로 본다.

    보내기 전에 표시하는 잡이 많아, 바로 끊으면 표시만 남고 나가지 않는 소식이 생긴다.
    """
    scheduler.pause()
    end = time.monotonic() + STOP_WAIT
    while _running - _RESUMES and time.monotonic() < end:
        await asyncio.sleep(0.1)


def shutdown(scheduler: AsyncIOScheduler) -> None:
    """스케줄러 정지(봇 close 시). 잡 완료를 기다리지 않음."""
    scheduler.shutdown(wait=False)
