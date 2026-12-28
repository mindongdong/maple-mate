"""경험치 리더보드 산출물 빌더 + 매일 기록 잡 (작업지시서 빌드 단위 #5).

`build_payload` 는 `/경험치` 명령의 산출물 빌더(기간 — 기본 30일 — 레벨 추이 그래프 PNG).
`run_exp_snapshot_job` 은 매일 10시에 서버별 멱등 백필 → D-1 적재만 한다. 정기 발송은 없다
(ADR-0034, #129). prune 는 09:00 운영 잡에 편승.
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime

import discord

from ..bot import leaderboard_image
from ..bot.embeds import DATA_SOURCE
from ..character.motion import pose_image
from ..dependencies import Deps
from ..nexon.client import KST
from ..nexon.errors import NexonAPIError
from ..registration.realm import Realm, is_challengers, realm_title
from ..registration.service import Target, get_all_character_targets, get_targets
from . import service

log = logging.getLogger(__name__)

# 표시 임계(작업지시서 Q10 개정, 2026-07-04): 스냅샷 보유 1명이어도 표시 — 1명 = 1라인
# 그래프(어떤 경우에도 조회 가능). 0명(스냅샷 자체 없음)만 발송/표시 생략.
MIN_RANKED = 1

# 첨부 파일명(임베드 image 매칭).
_GRAPH_FILE = "leaderboard_graph.png"


@dataclass(frozen=True)
class LeaderboardPayload:
    """`/경험치`·`/내캐릭터 경험치` 산출물. 기간 레벨 추이 그래프 PNG 원시 바이트 + 임베드 + 기준일.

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
    return f"오늘({now_date:%m/%d}) 현재 · {DATA_SOURCE}"


def _embed_title(realm: Realm) -> str:
    return realm_title("경험치 리더보드", realm)


# 그래프에 나오는 인원 상한. 1위만 환호하고 나머지는 웃는다(ADR-0033).
_TOP_N = 10
_FIRST_POSE = ("A00", "E09")
_POSE = ("A00", "E02")


def _build_embed(
    now_date: date, title: str, *, note: str | None = None
) -> discord.Embed:
    """그래프 임베드. note = 대상 지정 시 '미등록/데이터 없음' 안내."""
    embed = discord.Embed(
        title=title, description=note, color=discord.Color.from_rgb(255, 140, 0)
    )
    embed.set_image(url=f"attachment://{_GRAPH_FILE}")
    embed.set_footer(text=_footer_text(now_date))
    return embed


async def _face(
    deps: Deps, row: service.LeaderRow, live: dict[str, tuple[int, float | None]]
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


async def build_targets_payload(
    deps: Deps,
    guild_id: int,
    targets: Sequence[Target],
    *,
    labels: dict[str, str],
    title: str,
    min_ranked: int,
    realm: Realm | None = None,
    requested_users: int | None = None,
    period_days: int = service.DEFAULT_PERIOD_DAYS,
) -> LeaderboardPayload | None:
    """Target 리스트 → 최근 스냅샷 게이트 → 라이브 레벨 덮어쓰기 → Top10 기간 추이 그래프.

    서버 리더보드(`build_payload`)와 `/내캐릭터 경험치`가 공유하는 코어(ADR-0018). labels =
    ocid → 표시 라벨. 수집이 등록 전 캐릭터로 확장돼도(결정 5) 스냅샷을 targets 의 (user, ocid)
    쌍으로 필터하므로 표시 대상은 호출측이 정한다. 기준일 = 대상들의 **가장 최근 스냅샷 일자**
    (보통 D-1 — 자정~넥슨 전일 데이터 생성 사이엔 D-2 로 자연 폴백, 특정 시각 가정 없음).
    **표시 레벨은 character/basic 라이브(오늘 현재)** 로 덮어쓰고, 그래프 끝에도 오늘 라이브
    점을 붙여 선 끝과 얼굴 옆 레벨이 모두 '현재'로 일치한다(ADR-0011) — 폴백 시에도 신선도 무손실.
    정렬·게이트·이력은 스냅샷 기반 유지. 렌더는 to_thread(루프 비차단).

    period_days(기본 30) = 그래프 기간. 이력은 달력 앵커 샘플 날짜만 조회·표시하고, 그 빈
    날은 **순위 확정 후 표시 대상(Top10)만** 백필한다 — 순위용 최근 8일 백필(전 캐릭터)과 별개라
    긴 기간이 캐릭터 수 × 기간 콜로 번지지 않는다(작업지시서 D6·D7).

    requested_users(대상 지정 실행에서만 넘김) = 지정된 서로 다른 유저 수. 표시된 유저 수와
    비교해 빠진 인원을 임베드 상단에 '미등록/데이터 없음' 한 줄로 안내한다(무인자 = None → 안내 없음).
    """
    now = datetime.now(KST)
    today = now.date()

    # 기준일 = 가장 최근 스냅샷 일자(≤ D-1). 스냅샷 0건(신규 길드 + 넥슨 미준비)이면 표시 불가.
    ref_date = await service.latest_snapshot_date(
        deps.session_factory, guild_id, list(labels), service.yesterday_kst(now), realm
    )
    if ref_date is None:
        return None

    # 스냅샷은 캐릭터(ocid) 단위로 쌓인다 — 표시 대상 캐릭터의 행만 남긴다.
    pairs = {(t.discord_user_id, t.ocid) for t in targets}

    def _mine(snaps: Sequence) -> list:
        return [s for s in snaps if (s.discord_user_id, s.ocid) in pairs]

    today_snaps = _mine(
        await service.snapshots_on(deps.session_factory, guild_id, ref_date, realm)
    )

    # rows = 기준일 스냅샷 보유 캐릭터의 단일 출처(순위·미준비 제외) — 게이트 + 그래프 순위의 베이스.
    rows, _excluded = service.build_rows(today_snaps, labels=labels)
    if len(rows) < min_ranked:  # 스냅샷 수 미달 → 발송/표시 생략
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
        deps, guild_id, [t for t in targets if t.ocid in top_ocids], dates=dates
    )

    # 그래프: 기간 샘플 이력(스냅샷) + 오늘 라이브 점 → 끝점이 얼굴 순위와 같은 '현재'.
    # 표시 이름은 겹칠 수 있어 캐릭터(ocid)를 키로 쓴다.
    keys = {row.ocid: row.ocid for row in top_rows}
    series = await service.history_progress(
        deps.session_factory, guild_id, keys, dates, realm=realm
    )
    series = service.append_live_point(series, keys, live, today)
    faces = await asyncio.gather(*(_face(deps, row, live) for row in top_rows))
    blank = [(d, None) for d in [*dates, today]]
    # 본서버와 챌린저스가 섞이는 화면(realm=None)에서만 챌린저스를 표시한다.
    challengers = (
        {t.ocid for t in targets if is_challengers(t.world)} if realm is None else set()
    )
    # 순위순 — 1위가 팔레트 선두색. 기간 내내 exp% 가 없는 사람은 선 없이 얼굴·레벨만 나온다.
    entries = [
        leaderboard_image.ExpEntry(
            name=row.nickname,
            level=row.level,
            percent=None if row.exp_rate is None else min(round(row.exp_rate), 99),
            points=series.get(row.ocid, blank),
            face=face,
            challengers=row.ocid in challengers,
        )
        for row, face in zip(top_rows, faces, strict=True)
    ]
    graph_png = await asyncio.to_thread(
        leaderboard_image.render_progress_graph, entries
    )
    # 대상 지정 시: 표시된 유저 수와 요청 수를 비교해 빠진 인원(미등록·데이터 없음)을 한 줄 안내.
    note: str | None = None
    if requested_users is not None:
        by_ocid = {t.ocid: t.discord_user_id for t in targets}
        displayed_users = {by_ocid[r.ocid] for r in display_rows if r.ocid in by_ocid}
        dropped = requested_users - len(displayed_users)
        if dropped > 0:
            note = f"{dropped}명은 미등록/데이터 없음이라 제외했어요."

    return LeaderboardPayload(
        graph_png=graph_png,
        embed=_build_embed(today, title, note=note),
        ref_date=ref_date,
    )


async def build_payload(
    bot: discord.Client,
    deps: Deps,
    guild_id: int,
    realm: Realm = Realm.MAIN,
    period_days: int = service.DEFAULT_PERIOD_DAYS,
) -> LeaderboardPayload | None:
    """서버 리더보드 payload — get_targets(realm) = **대표 캐릭터 행만** 표시(결과 불변, ADR-0018).

    realm 별로 완전 분리(결정 8) — 각각 독립 MIN_RANKED 게이트. 수집은 등록 전 캐릭터로 확장됐지만(결정 5) 표시는 유저당 대표 1캐릭
    유지 — 코어의 (user, ocid) 필터가 나머지 캐릭터 행을 걸러낸다.
    """
    targets = await get_targets(deps.session_factory, guild_id, realm=realm)
    return await build_targets_payload(
        deps,
        guild_id,
        targets,
        labels={t.ocid: t.nickname for t in targets},
        title=_embed_title(realm),
        min_ranked=MIN_RANKED,
        realm=realm,
        period_days=period_days,
    )


async def build_specified_payload(
    deps: Deps,
    guild_id: int,
    user_ids: Sequence[int],
    realm: Realm = Realm.MAIN,
    period_days: int = service.DEFAULT_PERIOD_DAYS,
) -> LeaderboardPayload | None:
    """대상 지정 `/경험치` payload — 지정 유저들의 **대표 캐릭터만** 그래프(정렬 (레벨, exp%) 유지).

    무인자 리더보드(`build_payload`)와 달리 Top-10 상한이 무의미(≤5명)하다. 미등록·데이터 없는 지정 유저는 빼고 표시하고 빠진 인원을 임베드에 안내한다. 전원 불가면
    None(호출자가 안내). 온디맨드 백필(ensure_guild_data)은 호출자가 무인자와 동일하게 선행한다.
    """
    targets = await get_targets(
        deps.session_factory, guild_id, user_ids=user_ids, realm=realm
    )
    if not targets:
        return None
    return await build_targets_payload(
        deps,
        guild_id,
        targets,
        labels={t.ocid: t.nickname for t in targets},
        title=_embed_title(realm),
        min_ranked=MIN_RANKED,
        realm=realm,
        requested_users=len({uid for uid in user_ids}),
        period_days=period_days,
    )


async def refresh_guild(
    deps: Deps,
    guild_id: int,
    targets: Sequence[Target],
    ref_date: date,
) -> int:
    """길드 1개의 빈 과거일 백필 → D-1 적재 공통 블록. 스킵 카운트 반환.

    `backfill` 은 멱등(이미 있는 날만 건너뜀)이라 매 실행 호출한다 — 봇 미가동일이나 뒤늦게
    추가된 realm(챌린저스)의 공백이 매 잡마다 자가복구된다(정상 상태 넥슨 0콜). 이어 D-1 을
    무조건 재적재해 어제 마감값을 신선화한다.
    """
    await service.backfill(
        deps, guild_id, targets
    )  # 빈 과거일 채움(멱등 — 정상 상태 0콜)
    return await service.fetch_and_store(deps, guild_id, targets, ref_date.isoformat())


async def ensure_guild_data(
    deps: Deps, guild_id: int, realm: Realm = Realm.MAIN
) -> None:
    """`/경험치` 온디맨드: 그 realm **등록 전 캐릭터**의 빈 과거일 백필(그래프 이력 공백 메움).

    수집 대상 = 등록 전 캐릭터(ADR-0018 결정 5 — `/내캐릭터 경험치`의 캐릭별 추이 재료).
    표시 레벨은 build_payload 가 character/basic(무지정=최신)으로 **라이브** 조회하므로 명령 시점
    '현재 갱신'은 그쪽이 담당한다 — 여기선 `backfill`(멱등)로 순위용 최근 8일 공백(봇 미가동일·
    뒤늦게 등록된 캐릭터)만 채운다(정상 상태 넥슨 0콜). 긴 기간 그래프 이력은 표시 대상만
    build_targets_payload 가 채운다(D7). 그 realm 캐릭터가 없으면 no-op.
    """
    targets = await get_all_character_targets(deps.session_factory, guild_id, realm)
    if targets:
        await service.backfill(deps, guild_id, targets)


async def run_exp_snapshot_job(bot: discord.Client, deps: Deps) -> None:
    """매일 10시 잡: 봇이 있는 서버마다 등록 캐릭터 전부의 경험치를 기록한다. 발송은 없다.

    기록은 `/경험치` 그래프와 소식의 `며칠 만에 바뀐 순위`(news.service.days_led)가 읽는다.
    """
    ref_date = service.yesterday_kst(datetime.now(KST))
    guilds = collected = missed = 0
    for guild in bot.guilds:
        try:
            # 수집 = 등록 전 캐릭터(realm 무관 — 각 캐릭터가 자기 realm 으로 저장됨, ADR-0018 결정 5).
            targets = await get_all_character_targets(deps.session_factory, guild.id)
            if not targets:
                continue
            missed += await refresh_guild(deps, guild.id, targets, ref_date)
        except Exception:  # 한 서버의 오류가 다음 서버의 기록을 막지 않는다
            log.exception("경험치 기록 실패 (guild=%s)", guild.id)
            continue
        guilds += 1
        collected += len(targets)
    log.info("경험치 기록: 서버 %d · 캐릭터 %d (미준비 %d)", guilds, collected, missed)
