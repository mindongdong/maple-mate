"""내 캐릭터 레벨 그래프 + 매일 기록 잡 + 주간 경험치 그래프 (작업지시서 빌드 단위 #5, #269).

`build_targets_payload` 는 기간(기본 30일) 경험치 그래프 PNG 를 만든다.
`run_exp_snapshot_job` 은 매일 10시에 캐릭터별 멱등 백필 → D-1 적재를 하고, 이번 주의 그래프를 아직 끝내지
않은 서버가 있으면 소식 채널에 올린다(보통 월요일, ADR-0034 결정 14). prune 는 09:00 운영 잡에 편승.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

import discord

from .. import switches
from ..bot import drawing, leaderboard_image, texts
from ..bot.canvas import NEUTRAL
from ..bot.embeds import append_source, format_footer, make_embed
from ..character.motion import pose_image
from ..compare.ids import compare_id, graph_id
from ..dependencies import Deps
from ..news import broadcast as news
from ..news.messages import Message
from ..news.service import end_graph_week, graph_state, graph_week
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm, is_challengers, realm_title
from ..registration.service import (
    Target,
    get_all_character_targets,
    get_representatives,
)
from . import service

log = logging.getLogger(__name__)


_GRAPH_FILE = "exp_graph.png"


@dataclass(frozen=True)
class LeaderboardPayload:
    """`내 캐릭터 레벨` 산출물. 기간 경험치 그래프 PNG 원시 바이트 + 그 밑의 임베드 + 기준일.

    `discord.File` 은 `BytesIO` 를 소비하므로 채널당 신규 파일 객체가 필요하다.
    `to_files()` 로 매 발송마다 fresh `discord.File` 을 생성한다.
    """

    graph_png: bytes
    embed: discord.Embed
    ref_date: date

    def to_files(self) -> list[discord.File]:
        """발송용 `discord.File` 을 새로 만든다(BytesIO 소비 방지)."""
        return [discord.File(io.BytesIO(self.graph_png), filename=_GRAPH_FILE)]


def _footer_text(now_date: date) -> str:
    """기준일 라벨 — 표시 레벨이 character/basic 라이브(오늘 현재)임을 명시 + 넥슨 출처표시(ADR-0011)."""
    return append_source(f"오늘({now_date:%m/%d}) 현재")


# 그래프에 나오는 인원 상한. 1위만 환호하고 나머지는 웃는다(ADR-0033).
_TOP_N = 10
_FIRST_POSE = ("A00", "E09")
_POSE = ("A00", "E02")


def _build_embed(footer: str) -> discord.Embed:
    """그림 밑의 기준 시각. 그림은 임베드에 넣으면 400×300까지 줄어 첨부로 보낸다."""
    return make_embed(color=discord.Color.from_rgb(*NEUTRAL), footer=footer)


async def _face(
    deps: Deps, row: service.LeaderRow, live: Mapping[str, tuple[int, float | None]]
) -> bytes | None:
    """얼굴로 쓸 캐릭터 그림. 라이브 레벨 조회가 이미 받은 basic 을 캐시에서 다시 읽는다."""
    if row.ocid not in live:  # 방금 실패한 조회를 되풀이하지 않는다
        return None
    try:
        basic = await deps.nexon.character_basic(row.ocid)
    except NexonAPIError:
        return None
    pose = _FIRST_POSE if row.rank == 1 else _POSE
    return await pose_image(deps.nexon, basic.get("character_image"), *pose)


async def _entries(
    deps: Deps,
    rows: Sequence[service.LeaderRow],
    live: Mapping[str, tuple[int, float | None]],
    dates: Sequence[date],
    today: date,
    *,
    challengers: Collection[str] = (),
    characters: Mapping[str, str] | None = None,
) -> list[leaderboard_image.ExpEntry]:
    """순위를 매긴 모두(rows) → 그래프에 나오는 상위 _TOP_N 의 줄. challengers = `챌` 을 붙일 캐릭터.
    characters = ocid → 별명을 그릴 수 없을 때 대신 쓸 캐릭터 이름.

    기간 이력(스냅샷)에 오늘 라이브 점을 붙여 끝점이 적힌 레벨과 같은 '현재'다. 오른 순위는 10위 밖까지
    모두를 세야 맞아서 이력은 전원의 것을 읽는다. 표시 이름은 겹칠 수 있어 캐릭터(ocid)를 키로 쓴다.
    """
    keys = {row.ocid: row.ocid for row in rows}
    series = await service.history_progress(deps.session_factory, keys, dates)
    series = service.append_live_point(series, keys, live, today)
    blank = [(d, None) for d in [*dates, today]]
    points = [series.get(row.ocid, blank) for row in rows]
    ranks = [row.rank for row in rows]
    climbed = service.climbs(points, ranks)
    top_rows = rows[:_TOP_N]
    faces = await asyncio.gather(*(_face(deps, row, live) for row in top_rows))
    return [
        leaderboard_image.ExpEntry(
            name=row.nickname,
            level=row.level,
            percent=None if row.exp_rate is None else min(int(row.exp_rate), 99),
            rank=row.rank,
            points=points[i],
            face=face,
            tied=ranks.count(row.rank) > 1,
            climbed=climbed[i],
            challengers=row.ocid in challengers,
            character=(characters or {}).get(row.ocid, ""),
        )
        for i, (row, face) in enumerate(zip(top_rows, faces, strict=True))
    ]


async def build_targets_payload(
    deps: Deps,
    targets: Sequence[Target],
    *,
    labels: dict[str, str],
    period_days: int = service.DEFAULT_PERIOD_DAYS,
) -> LeaderboardPayload | None:
    """Target 리스트 → 최근 스냅샷 게이트 → 라이브 레벨 덮어쓰기 → Top10 경험치 그래프.

    내 설정의 `내 캐릭터 레벨`이 쓴다. 본서버와 챌린저스를 섞는다(ADR-0018 결정 7). labels =
    ocid → 표시 라벨. 수집이 등록 전 캐릭터로 확장돼도(결정 5) 스냅샷을 targets 의 (user, ocid)
    쌍으로 필터하므로 표시 대상은 호출측이 정한다. 기준일 = 대상들의 **가장 최근 스냅샷 일자**
    (보통 D-1 — 자정~넥슨 전일 데이터 생성 사이엔 D-2 로 자연 폴백, 특정 시각 가정 없음).
    **표시 레벨은 character/basic 라이브(오늘 현재)** 로 덮어쓰고, 그래프 끝에도 오늘 라이브
    점을 붙여 선 끝과 적힌 레벨이 모두 '현재'로 일치한다(ADR-0011). 라이브 조회에 하나라도 실패하면
    그 캐릭터는 스냅샷 값이라 `지금 값이 아니에요` 를 표시하고 기준일을 적는다.
    정렬·게이트·이력은 스냅샷 기반 유지. 렌더는 스레드(루프 비차단).

    period_days(기본 30) = 그래프 기간. 이력은 달력 앵커 샘플 날짜만 조회·표시하고, 그 빈
    날은 **순위 확정 후 표시 대상(Top10)만** 백필한다 — 순위용 최근 8일 백필(전 캐릭터)과 별개라
    긴 기간이 캐릭터 수 × 기간 콜로 번지지 않는다(작업지시서 D6·D7).
    """
    now = datetime.now(KST)
    today = now.date()

    # 기준일 = 가장 최근 스냅샷 일자(≤ D-1). 스냅샷 0건(신규 길드 + 넥슨 미준비)이면 표시 불가.
    ref_date = await service.latest_snapshot_date(
        deps.session_factory, list(labels), service.yesterday_kst(now)
    )
    if ref_date is None:
        return None

    # 스냅샷은 캐릭터(ocid) 단위로 쌓인다 — 표시 대상 캐릭터의 행만 남긴다.
    pairs = {(t.discord_user_id, t.ocid) for t in targets}

    def _mine(snaps: Sequence) -> list:
        return [s for s in snaps if (s.discord_user_id, s.ocid) in pairs]

    today_snaps = _mine(
        await service.snapshots_on(deps.session_factory, list(labels), ref_date)
    )

    # rows = 기준일 스냅샷 보유 캐릭터의 단일 출처(순위·미준비 제외) — 게이트 + 그래프 순위의 베이스.
    rows, _excluded = service.build_rows(today_snaps, labels=labels)
    if not rows:
        return None

    # 표시 레벨을 라이브로(character/basic 무지정=최신). 실패 대상은 D-1 스냅샷 폴백.
    ranked_ocids = {r.ocid for r in rows}
    live = await service.live_levels(
        deps, [t for t in targets if t.ocid in ranked_ocids]
    )
    display_rows = service.with_live_levels(rows, live)

    # 그래프에 나오는 상위 _TOP_N 만 기간 이력을 채운다.
    top_rows = display_rows[:_TOP_N]
    top_ocids = {r.ocid for r in top_rows}
    dates = service.sample_dates(ref_date, period_days)
    await service.backfill(
        deps, [t for t in targets if t.ocid in top_ocids], dates=dates, pressed=True
    )

    challengers = {t.ocid for t in targets if is_challengers(t.world)}
    entries = await _entries(
        deps, display_rows, live, dates, today, challengers=challengers
    )
    stale = any(row.ocid not in live for row in top_rows)
    graph_png = await drawing.draw(
        leaderboard_image.render_progress_graph,
        entries,
        period=period_days,
        stale=stale,
    )
    footer = (
        append_source(format_footer(ref_date, now)) if stale else _footer_text(today)
    )

    return LeaderboardPayload(
        graph_png=graph_png,
        embed=_build_embed(footer),
        ref_date=ref_date,
    )


async def refresh(deps: Deps, targets: Sequence[Target], ref_date: date) -> int:
    """빈 과거일 백필 → D-1 적재 공통 블록. 스킵 카운트 반환.

    `backfill` 은 멱등(이미 있는 날만 건너뜀)이라 매 실행 호출한다 — 봇 미가동일이나 뒤늦게
    추가된 캐릭터의 공백이 매 잡마다 자가복구된다(정상 상태 넥슨 0콜). 이어 D-1 을
    무조건 재적재해 어제 마감값을 신선화한다.
    """
    await service.backfill(deps, targets)  # 빈 과거일 채움(멱등 — 정상 상태 0콜)
    return await service.fetch_and_store(deps, targets, ref_date.isoformat())


async def run_exp_snapshot_job(bot: discord.Client, deps: Deps) -> None:
    """매일 10시 잡: 저장된 캐릭터 전부의 경험치를 기록하고, 이어서 주간 경험치 그래프를 올린다.

    여러 서버에 참여한 유저도 한 번만 조회한다. 기록은 `내 캐릭터 레벨` 그래프와 소식의 `며칠 만에 바뀐 순위`
    (news.service.days_led)가 읽는다. 수집 = realm 무관 전 캐릭터(ADR-0018 결정 5).
    """
    ref_date = service.yesterday_kst(datetime.now(KST))
    collected = missed = 0
    for target in await get_all_character_targets(deps.session_factory):
        try:
            missed += await refresh(deps, [target], ref_date)
        except Exception:  # 한 캐릭터의 오류가 다음 캐릭터의 기록을 막지 않는다
            log.exception("경험치 기록 실패 (user=%s)", target.discord_user_id)
            continue
        collected += 1
    log.info("경험치 기록: 캐릭터 %d (미준비 %d)", collected, missed)
    await send_weekly(bot, deps)
    await _fill_month(deps, ref_date)


async def _fill_month(deps: Deps, ref_date: date) -> None:
    """참여자의 대표 캐릭터마다 30일 그래프에 나올 날을 채운다. 새 참여자만 처음에 8번,
    그 뒤 3주 동안은 기간의 첫날을 받느라 하루 1번까지 부른다.

    `/비교` 의 경험치 그래프를 열 때 채우면 몇 초씩 기다린다(#270). 주간 그래프가 늦어지지 않게 그 뒤에 한다.
    비교를 꺼 두었으면 쓰는 화면이 없어 쉰다. 비운 날은 다시 켠 뒤의 첫 잡이 채운다.
    """
    if switches.is_off("compare"):
        return
    dates = service.sample_dates(ref_date, service.DEFAULT_PERIOD_DAYS)
    for target in await get_representatives(deps.session_factory):
        try:
            await service.backfill(deps, [target], dates=dates)
        except Exception:  # 한 사람의 오류가 다음 사람을 막지 않는다
            log.exception("30일 기록 채우기 실패 (user=%s)", target.discord_user_id)


# ── 주간 경험치 그래프 (#269) ───────────────────────────────────────────────

_WEEK = 7
_LATEST = timedelta(days=2)  # 못 올린 주를 월요일 뒤로 이만큼만 다시 본다


async def send_weekly(bot: discord.Client, deps: Deps) -> None:
    """이번 주를 아직 끝내지 않은 서버마다 지난 7일의 그래프를 소식 채널에 올린다.

    월요일에 끝내고, 그날 잡이 돌지 않았거나 어제 기록이 아무도 없으면 다음 날 잡이 다시 본다(`_LATEST`).
    소식을 꺼 둔 날도 같다. 기록하는 잡은 끄지 않아 여기서 본다.
    """
    if switches.is_off("news"):
        log.info("주간 경험치 그래프 스킵: 꺼진 기능")
        return
    now = datetime.now(KST)
    sent = 0
    for guild_id, channels in (await news._channels(deps)).items():
        try:
            sent += await _send_week(bot, deps, guild_id, channels, now)
        except Exception:  # 한 서버의 오류가 다른 서버의 발송을 막지 않는다
            log.exception("주간 경험치 그래프 실패 (guild=%s)", guild_id)
    log.info("주간 경험치 그래프: 발송 %d", sent)


async def _send_week(
    bot: discord.Client,
    deps: Deps,
    guild_id: int,
    channels: Sequence[tuple[int, int]],
    now: datetime,
) -> int:
    """한 서버의 이번 주를 끝낸다. 보낸 수."""
    week = graph_week(now)
    on, done = await graph_state(deps.session_factory, guild_id)
    if done is None:  # 처음 보는 서버. 주 중간이면 다음 월요일부터다
        done = week if now.date() > week else week - timedelta(days=_WEEK)
        await end_graph_week(deps.session_factory, guild_id, done)
    if done == week or now.date() > week + _LATEST:
        return 0
    messages: list[Message] = []
    if on:
        guild = bot.get_guild(guild_id)
        if guild is None or not await news._members_ready(guild):
            return 0  # 누가 있는지 모른다. 다음 날 다시 본다
        found = await _weekly_messages(deps, guild, now)
        if found is None:
            log.info("주간 경험치 그래프 미룸: 어제 기록이 없음 (guild=%s)", guild_id)
            return 0
        messages = found
    # 보내기 전에 적는다. 보내다 실패하거나 봇이 다시 떠도 같은 주에 두 번 올리지 않는다.
    if not await end_graph_week(deps.session_factory, guild_id, week):
        return 0  # 그리는 사이에 껐다
    # 그림 둘을 한 메시지에 붙이면 나란히 놓여 작아진다
    return sum([await news._send(bot, deps, channels, [m]) for m in messages])


async def _weekly_messages(
    deps: Deps, guild: discord.Guild, now: datetime
) -> list[Message] | None:
    """월드마다 하나. 쉬는 주면 비어 있고, 어제 기록이 아무도 없으면 None."""
    comparable = recorded = False
    messages = []
    for realm in Realm:
        targets, names = await news.member_targets(deps, guild, realm)
        if len(names) < news.MIN_MEMBERS:
            continue
        comparable = True
        yesterday = service.yesterday_kst(now)
        if not await service.snapshots_on(deps.session_factory, [*names], yesterday):
            continue
        recorded = True
        live = await service.live_levels(deps, targets)
        # 넥슨을 기다리는 사이 참여를 취소했거나 서버를 떠난 사람은 그리지 않는다
        targets, names = await news.member_targets(deps, guild, realm)
        characters = {t.ocid: t.nickname for t in targets}
        message = await _weekly_message(deps, realm, names, characters, live, now)
        if message is not None:
            messages.append(message)
    return messages if recorded or not comparable else None


async def _weekly_message(
    deps: Deps,
    realm: Realm,
    names: dict[str, str],
    characters: Mapping[str, str],
    live: Mapping[str, tuple[int, float | None]],
    now: datetime,
) -> Message | None:
    """한 월드의 그래프. 둘이 안 되거나 그림에 나오는 사람이 아무도 오르지 않았으면 None."""
    yesterday, today = service.yesterday_kst(now), now.date()
    snaps = await service.snapshots_on(deps.session_factory, [*names], yesterday)
    closed = {snap.ocid: snap for snap in snaps}  # 두 사람이 같은 캐릭터일 수 있다
    rows, _ = service.build_rows([*closed.values()], labels=names)
    rows += [  # 어제 기록만 빠진 사람도 지금 레벨로 선다
        service.LeaderRow(ocid, 0, name, *live[ocid])
        for ocid, name in names.items()
        if ocid in live and ocid not in closed
    ]
    rows = service.with_live_levels(rows, live)
    if len(rows) < news.MIN_MEMBERS:
        return None
    dates = service.sample_dates(yesterday, _WEEK)
    stale = any(row.ocid not in live for row in rows[:_TOP_N])
    graph = leaderboard_image.Graph(
        await _entries(deps, rows, live, dates, today, characters=characters),
        period=_WEEK,
        challengers=realm is Realm.CHALLENGERS,
        stale=stale,
    )
    if not graph.rose:
        return None
    motion = deps.config.card_motion
    with drawing.patient():
        picture = await drawing.draw(graph.picture, motion=motion)
    kind = "gif" if picture.startswith(b"GIF") else "png"
    crowded = len(rows) > _TOP_N
    return Message(
        realm_title(texts.GRAPH_WEEKLY, realm),
        (texts.GRAPH_WEEKLY_TOP.format(count=_TOP_N),) if crowded else (),
        # 받지 못한 사람이 있으면 어제 마감 값이 섞인다
        datetime.combine(today, time(), KST) if stale else now,
        ((f"exp_graph.{kind}", picture),),
        compare_id("level", realm),
        silent=True,
        graph=graph_id(realm, service.DEFAULT_PERIOD_DAYS, 0, news=True),
    )
