"""스케줄러 알리미 비즈니스 로직 (전달-무관: 순수 + DB). discord/넥슨 타입 비의존.

- 순수: `parse_homework`(응답 → DTO, registration_flag 필터)·카테고리 파생·집계·필터.
- DB: 구독 토글/조회(user_scheduler_subscription)·`resolve_self_characters`(키 + 등록 캐릭터 전부).
DB 함수는 pg_insert/update 통합 영역이라 단위테스트에서 제외한다(작업지시서 #5, 기존 방침).
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ..bot import texts
from ..history.service import get_my_history_target
from ..notification.models import NoticeState, UserDmBlock
from ..registration.key_state import KeyState, key_state
from ..registration.models import UserProfile
from ..registration.service import CharacterInfo, get_characters
from . import category_filter
from .category_filter import BUCKET_BOSS, BUCKET_DAILY, BUCKET_GUILD, BUCKET_WEEKLY
from .models import ALERTED_KEY, UserSchedulerSubscription

log = logging.getLogger(__name__)

# 기본 발송 시각(KST 시 단위). 앱이 켜기 upsert 마다 명시 → 모델/DB 에 default 없음(ADR-0012 결정 4).
DEFAULT_HOUR = 21
MAX_CHARACTERS = 25  # 디스코드 선택 메뉴의 상한

# ── DTO (순수 파싱 산출) ─────────────────────────────────────────────────────


# 콘텐츠 카테고리 — 이름 특수케이스 없이 필드+구조프리픽스로 파생(ADR-0013, 라이브 9캐릭 조사).
# quest=완료/미완료(quest_state), [길드]프리픽스=길드 콘텐츠(점수제, 이번 주 점수가 있으면 완료),
# max>1=회수형(몬스터파크), 그 외(max 0/1)=완료/미완료(에픽던전·무릉 포함, done=now>0).
CAT_QUEST = "quest"
CAT_GUILD = "guild"
CAT_BINARY = "binary"
CAT_COUNT = "count"

# 길드 콘텐츠 식별 — 콘텐츠명 `[길드]` 구조 프리픽스(주간 미션 포인트·플래그 레이스·지하 수로).
# 특정 이름이 아니라 NEXON 카테고리 프리픽스라 신규 길드 콘텐츠도 자동 분류(strip_prefix 와 동류).
_GUILD_PREFIX_RE = re.compile(r"^\s*\[길드\]")

# 보스 cycle(라이브 실측: bossDaily/bossWeekly/bossMonthly 3종뿐 — "시즌 보스"도 bossWeekly).
CYCLE_WEEKLY = "bossWeekly"
CYCLE_DAILY = "bossDaily"
CYCLE_MONTHLY = "bossMonthly"

# 보스 난이도 영문 enum → 한글(라이브: easy/normal/hard/chaos; extreme 대비).
_DIFFICULTY_KO = {
    "easy": "이지",
    "normal": "노멀",
    "hard": "하드",
    "chaos": "카오스",
    "extreme": "익스트림",
}


def difficulty_ko(difficulty: str) -> str:
    """보스 난이도 영문 → 한글(미상은 원문 유지). 순수."""
    return _DIFFICULTY_KO.get(difficulty.lower(), difficulty)


@dataclass(frozen=True)
class ContentItem:
    """일일/주간 콘텐츠 1건. type/quest_state/now/max 로 카테고리·완료를 파생(ADR-0013)."""

    name: str
    now_count: int
    max_count: int
    type: str = "contents"  # "contents" | "quest"
    quest_state: str = ""  # 퀘스트일 때 "0"기타 / "1"진행중(미완료) / "2"완료

    @property
    def category(self) -> str:
        if self.type == "quest":
            return CAT_QUEST
        if _GUILD_PREFIX_RE.match(self.name):
            return CAT_GUILD
        if self.max_count > 1:
            return CAT_COUNT
        return CAT_BINARY  # max 0/1 → 완료/미완료(에픽던전·무릉·에르다 등)

    @property
    def excluded(self) -> bool:
        """qs=0(기타: 미해금 엔드게임 일퀘 등)은 실행 불가 → 표시·집계 제외."""
        return self.type == "quest" and self.quest_state == "0"

    @property
    def done(self) -> bool:
        """완료 판정 — 퀘스트=quest_state '2', 회수형=now>=max,
        그 외=now>0(상한 없는 에픽던전·무릉, 점수제인 길드 포함)."""
        if self.category == CAT_QUEST:
            return self.quest_state == "2"
        if self.category == CAT_COUNT:
            return self.now_count >= self.max_count
        return self.now_count > 0


@dataclass(frozen=True)
class BossItem:
    """보스 콘텐츠 1건. 완료는 complete_flag, 분류는 cycle(bossDaily/Weekly/Monthly)."""

    name: str
    difficulty: str
    done: bool
    cycle: str = ""


@dataclass(frozen=True)
class Homework:
    """한 캐릭터의 등록 숙제 묶음(registration_flag=='true' 필터 후)."""

    character_name: str
    world_name: str
    character_level: int
    daily: list[ContentItem]
    weekly: list[ContentItem]
    boss: list[BossItem]
    weekly_boss_clear_count: int
    weekly_boss_clear_limit: int
    # 그 캐릭터로 접속해 값이 온 날인지, 주인지(#191). 아니면 안 한 것이 아니라 기록이 없는 것이다
    daily_seen: bool = True
    weekly_seen: bool = True

    @property
    def is_empty(self) -> bool:
        """등록된 숙제가 하나도 없음 → 빈 DM 금지(결정 7b)·온디맨드 안내."""
        return not (self.daily or self.weekly or self.boss)

    @property
    def remaining_total(self) -> tuple[int, int]:
        """(완료, 집계대상 총) — qs0 제외, 보스는 전부 집계. 부제/상태색 신호용."""
        return visible_remaining(self, frozenset())


# ── 파싱 (순수) ───────────────────────────────────────────────────────────────


def _to_int(value: object) -> int:
    """넥슨 정수 필드(가끔 문자열/None) → int. 실패는 0."""
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _is_registered(raw: dict) -> bool:
    """인게임 스케줄러에 직접 등록한 항목인지(registration_flag 는 문자열 'true')."""
    return str(raw.get("registration_flag")) == "true"


def _parse_contents(raw_list: object) -> list[ContentItem]:
    items: list[ContentItem] = []
    for raw in raw_list or []:  # type: ignore[union-attr]
        if not isinstance(raw, dict) or not _is_registered(raw):
            continue
        items.append(
            ContentItem(
                name=str(raw.get("content_name", "")),
                now_count=_to_int(raw.get("now_count")),
                max_count=_to_int(raw.get("max_count")),
                type=str(raw.get("type") or "contents"),
                quest_state=str(raw.get("quest_state") or ""),
            )
        )
    return items


def _parse_bosses(raw_list: object) -> list[BossItem]:
    items: list[tuple[int, BossItem]] = []
    for raw in raw_list or []:  # type: ignore[union-attr]
        if not isinstance(raw, dict) or not _is_registered(raw):
            continue
        items.append(
            (
                _to_int(raw.get("list_order_no")),
                BossItem(
                    name=str(raw.get("content_name", "")),
                    difficulty=str(raw.get("difficulty") or ""),
                    done=str(raw.get("complete_flag")) == "true",
                    cycle=str(raw.get("cycle") or ""),
                ),
            )
        )
    # 리스트 순서(list_order_no) 오름차순 — 응답 순서가 흔들려도 안정 표시.
    items.sort(key=lambda pair: pair[0])
    return [boss for _, boss in items]


def _seen(data: dict) -> tuple[bool, bool]:
    """(그날의 기록, 그 주의 기록)이 있는지. 등록하지 않은 항목까지 본다. 순수.

    넥슨은 접속하지 않은 날짜에도 200 으로 답하고, 계정이 함께 쓰는 항목만 준다(2027-01-02 실측). 캐릭터마다 있는
    것은 일일의 퀘스트와 일간 보스, 주간의 보스와 처치 한도다. 이름으로 가르지 않는다(ADR-0013).
    """
    daily = [raw for raw in data.get("daily_contents") or [] if isinstance(raw, dict)]
    bosses = [raw for raw in data.get("boss_contents") or [] if isinstance(raw, dict)]
    cycles = {raw.get("cycle") for raw in bosses}
    quests = any(raw.get("type") == CAT_QUEST for raw in daily)
    return (
        bool(daily) and (quests or CYCLE_DAILY in cycles),
        CYCLE_WEEKLY in cycles
        or _to_int(data.get("weekly_boss_clear_limit_count")) > 0,
    )


def parse_homework(data: dict) -> Homework:
    """넥슨 scheduler/character-state 응답 → Homework(등록 항목만). 순수 — 단위테스트 대상."""
    daily_seen, weekly_seen = _seen(data)
    return Homework(
        character_name=str(data.get("character_name", "")),
        world_name=str(data.get("world_name") or ""),
        character_level=_to_int(data.get("character_level")),
        daily=_parse_contents(data.get("daily_contents")),
        weekly=_parse_contents(data.get("weekly_contents")),
        boss=_parse_bosses(data.get("boss_contents")),
        weekly_boss_clear_count=_to_int(data.get("weekly_boss_clear_count")),
        weekly_boss_clear_limit=_to_int(data.get("weekly_boss_clear_limit_count")),
        daily_seen=daily_seen,
        weekly_seen=weekly_seen,
    )


# ── 표시 이름 정규화 (순수 — 렌더러가 픽셀 폭 말줄임 전 프리픽스 제거) ─────────
#
# 콘텐츠명 앞 `[..]` 구조 프리픽스(`[일일 퀘스트]`·`[길드]`)를 떼어 표시명만 남긴다. 실제 말줄임·
# 정렬·todo-first 는 표현 매체(카드 렌더러)가 담당한다(ADR-0013 매체 전환).

_PREFIX_RE = re.compile(r"^\s*\[[^\]]*\]\s*")  # 선두 `[..]` 한 그룹


def strip_prefix(name: str) -> str:
    """콘텐츠명 앞 `[...]` 프리픽스 제거(없으면 그대로). 순수."""
    return _PREFIX_RE.sub("", name, count=1).strip()


# ── 카테고리 필터 재집계(순수, ADR-0014) ──────────────────────────────────────


def by_bucket(
    hw: Homework, excluded: frozenset[str]
) -> dict[str, list[ContentItem | BossItem]]:
    """보이는 묶음 → 셀 항목(qs0 제외). 일일·주간 목록에 있어도 `[길드]` 항목은 길드 묶음이다. 순수."""
    daily = [c for c in hw.daily if not c.excluded]
    weekly = [c for c in hw.weekly if not c.excluded]
    buckets = {
        BUCKET_DAILY: [c for c in daily if c.category != CAT_GUILD],
        BUCKET_WEEKLY: [c for c in weekly if c.category != CAT_GUILD],
        BUCKET_BOSS: list(hw.boss),
        BUCKET_GUILD: [c for c in (*daily, *weekly) if c.category == CAT_GUILD],
    }
    return {name: items for name, items in buckets.items() if name not in excluded}


def visible_remaining(hw: Homework, excluded: frozenset[str]) -> tuple[int, int]:
    """보이는 묶음만 (완료, 집계대상 총) 재집계 — 화면과 헤드라인이 일치한다(ADR-0014 결정 3). 순수."""
    items = [item for kept in by_bucket(hw, excluded).values() for item in kept]
    return sum(1 for item in items if item.done), len(items)


# ── 홈의 줄(순수, ADR-0036 결정 4) ───────────────────────────────────────────


def due_today(bucket: str, item: ContentItem | BossItem, day: date) -> bool:
    """day 가 그 항목의 마지막 날인지. 순수.

    초기화는 일일과 일간 보스가 매일 0시, 주간 보스가 목요일 0시, 월간 보스가 매월 1일 0시다. 주간과 길드,
    모르는 주기의 보스는 넥슨이 초기화 요일을 주지 않아 어느 날도 아니다.
    """
    if bucket == BUCKET_BOSS:
        tomorrow = day + timedelta(days=1)
        resets = {
            CYCLE_DAILY: True,
            CYCLE_WEEKLY: tomorrow.weekday() == 3,
            CYCLE_MONTHLY: tomorrow.day == 1,
        }
        return resets.get(item.cycle, False)
    return bucket == BUCKET_DAILY


@dataclass(frozen=True)
class HomeRow:
    """홈에서 캐릭터 하나. 남은 수는 마감이 오늘인 today 와 그 밖의 later 로 나눈다."""

    ocid: str
    name: str
    today: int
    later: int
    done: int

    @property
    def left(self) -> int:
        return self.today + self.later


def home_rows(
    characters: Iterable[tuple[str, Homework]], excluded: frozenset[str], day: date
) -> list[HomeRow]:
    """(ocid, 받은 값)들 → 마감이 오늘인 것, 그 밖의 것이 많은 순서의 줄. day = 값을 받은 날.

    수가 같으면 받은 순서, 보여 줄 것이 없으면 뺀다. 순수.
    """
    rows = []
    for ocid, hw in characters:
        done, total = visible_remaining(hw, excluded)
        if not total:
            continue
        today = sum(
            due_today(bucket, item, day)
            for bucket, items in by_bucket(hw, excluded).items()
            for item in items
            if not item.done
        )
        later = total - done - today
        rows.append(HomeRow(ocid, hw.character_name, today, later, done))
    return sorted(rows, key=lambda row: (-row.today, -row.later))


def bosses_due(
    characters: Iterable[Homework], excluded: frozenset[str], day: date
) -> tuple[int, int]:
    """모든 캐릭터의 남은 것 가운데 day 가 마지막 날인 (주간 보스, 월간 보스)의 수. 순수."""
    cycles = [
        boss.cycle
        for hw in characters
        for boss in by_bucket(hw, excluded).get(BUCKET_BOSS, [])
        if not boss.done and due_today(BUCKET_BOSS, boss, day)
    ]
    return cycles.count(CYCLE_WEEKLY), cycles.count(CYCLE_MONTHLY)


# ── 구독(DB) ─────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Subscription:
    """구독 1건(전달/잡 공유). 유저에 하나다. excluded 는 숨김 묶음 집합(ADR-0014)."""

    discord_user_id: int
    hour: int
    excluded: frozenset[str] = frozenset()
    enabled: bool = True


def _to_subscription(row: UserSchedulerSubscription) -> Subscription:
    return Subscription(
        discord_user_id=row.discord_user_id,
        hour=row.hour,
        excluded=category_filter.from_csv(row.excluded_categories),
        enabled=row.enabled,
    )


async def get_subscription(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> Subscription | None:
    """저장된 알림 설정. 꺼져 있어도 시각과 묶음이 남아 있다. 켠 적이 없으면 None."""
    async with session_factory() as session:
        row = await session.get(UserSchedulerSubscription, discord_user_id)
    return _to_subscription(row) if row is not None else None


async def set_subscription(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    discord_user_id: int,
    hour: int,
    excluded: frozenset[str] = frozenset(),
) -> None:
    """알림 켜기 upsert — 시각·제외집합 저장(재호출 = 갱신)."""
    values = {
        "hour": hour,
        "excluded_categories": category_filter.to_csv(excluded),
        "enabled": True,
    }
    async with session_factory() as session:
        await session.execute(
            pg_insert(UserSchedulerSubscription)
            .values(discord_user_id=discord_user_id, **values)
            .on_conflict_do_update(index_elements=["discord_user_id"], set_=values)
        )
        await session.commit()


async def turn_on(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> None:
    """알림만 켠다. 저장된 시각(없으면 21시)과 끈 묶음은 그대로 둔다(ADR-0036 결정 9)."""
    saved = await get_subscription(session_factory, discord_user_id)
    await set_subscription(
        session_factory,
        discord_user_id=discord_user_id,
        hour=saved.hour if saved else DEFAULT_HOUR,
        excluded=saved.excluded if saved else frozenset(),
    )


async def _keep(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int, **values
) -> None:
    """준 열만 바꾼다. 행이 없으면 꺼진 채로 만든다 — 고르기만 해서는 알림이 켜지지 않는다."""
    new = {"hour": DEFAULT_HOUR, "enabled": False, **values}
    async with session_factory() as session:
        await session.execute(
            pg_insert(UserSchedulerSubscription)
            .values(discord_user_id=discord_user_id, **new)
            .on_conflict_do_update(index_elements=["discord_user_id"], set_=values)
        )
        await session.commit()


async def set_hour(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int, hour: int
) -> None:
    """알림 시각만 바꾼다."""
    await _keep(session_factory, discord_user_id, hour=hour)


async def set_excluded(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    excluded: frozenset[str],
) -> None:
    """숨길 묶음만 바꾼다. 알림과 화면에 함께 적용된다(ADR-0036 결정 10)."""
    csv = category_filter.to_csv(excluded)
    await _keep(session_factory, discord_user_id, excluded_categories=csv)


async def clear_subscription(
    session_factory: async_sessionmaker[AsyncSession], *, discord_user_id: int
) -> bool:
    """알림 끄기 — 시각과 묶음은 남긴다. 켜져 있었으면 True(아니면 False → 안내 분기)."""
    async with session_factory() as session:
        result = await session.execute(
            update(UserSchedulerSubscription)
            .where(
                UserSchedulerSubscription.discord_user_id == discord_user_id,
                UserSchedulerSubscription.enabled.is_(True),
            )
            .values(enabled=False)
        )
        await session.commit()
    return (result.rowcount or 0) > 0


async def subscriptions_at_hour(
    session_factory: async_sessionmaker[AsyncSession], hour: int
) -> list[Subscription]:
    """그 시각(hour)에 받을 구독 전체(cron 디스패치 조회). 유저별 1행. 키가 없거나 무효이거나 DM 이 막힌 동안은 쉰다.

    오늘 이미 보낸 사람은 뺀다 — 화면을 받느라 넥슨을 다시 부르지 않는다. 지난 날의 표시는 먼저 지워 둔다.
    """
    ready = select(UserProfile.discord_user_id).where(
        UserProfile.api_key_encrypted.is_not(None),
        UserProfile.key_invalid_at.is_(None),
    )
    user_id = UserSchedulerSubscription.discord_user_id
    alerted = exists().where(NoticeState.category == func.concat(ALERTED_KEY, user_id))
    async with session_factory() as session:
        rows = await session.execute(
            select(UserSchedulerSubscription).where(
                UserSchedulerSubscription.hour == hour,
                UserSchedulerSubscription.enabled.is_(True),
                user_id.in_(ready),
                user_id.not_in(select(UserDmBlock.discord_user_id)),
                ~alerted,
            )
        )
        return [_to_subscription(row) for row in rows.scalars()]


async def forget_alerted(
    session_factory: async_sessionmaker[AsyncSession], now: datetime
) -> None:
    """오늘(KST) 보낸 것이 아닌 표시를 지운다."""
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    async with session_factory() as session:
        await session.execute(
            delete(NoticeState).where(
                NoticeState.category.startswith(ALERTED_KEY),
                NoticeState.updated_at < today,
            )
        )
        await session.commit()


async def mark_alerted(
    session_factory: async_sessionmaker[AsyncSession],
    discord_user_id: int,
    now: datetime,
) -> bool:
    """오늘 알림을 보낸다고 적는다. 이미 적혀 있거나, 그 사이 알림을 껐거나 키를 지웠으면 False."""
    async with session_factory() as session:
        saved = await session.get(UserSchedulerSubscription, discord_user_id)
        if saved is None or not saved.enabled:
            return False
        marked = await session.scalar(
            pg_insert(NoticeState)
            .values(category=f"{ALERTED_KEY}{discord_user_id}", updated_at=now)
            .on_conflict_do_nothing()
            .returning(NoticeState.category)
        )
        await session.commit()
    return marked is not None


# ── 본인 키 + 등록 캐릭터 전체 해석 (DB) ──────────────


def in_scheduler(
    mine: Sequence[CharacterInfo],
) -> tuple[Sequence[CharacterInfo], Sequence[CharacterInfo]]:
    """레벨이 높은 순의 캐릭터 → (고를 수 있는 25개, 그 가운데 스케줄러에 나오는 것). 순수.

    숨겨서 자리가 나도 26번째는 올리지 않는다. 남긴 캐릭터가 지워지거나 비교에서도 빠져 숨긴 것만 남았으면 모두
    나온다 — 하나뿐이면 메뉴가 없어 되돌릴 길이 없다.
    """
    top = mine[:MAX_CHARACTERS]
    return top, [c for c in top if not c.scheduler_hidden] or top


async def resolve_self_characters(
    session_factory: async_sessionmaker[AsyncSession], discord_user_id: int
) -> tuple[str | None, list[tuple[str, str]], str | None, int]:
    """(개인 키 암호문, [(ocid, 닉네임) … 스케줄러에 나올 캐릭터], 에러 메시지, 스케줄러에서만 뺀 수).

    성공이면 에러 None, 실패면 앞 둘이 None/빈 리스트. 개인 키는 계정 단위, 캐릭터는 등록한
    것(본+챌, realm 무관 — ADR-0017, 레벨 내림차순) 가운데 `in_scheduler` 가 남긴 것이다. 가드 순서: 캐릭터 0개 → 키 미등록
    (fail fast 구독 가드·온디맨드 공통, 결정 7).
    """
    target = await get_my_history_target(session_factory, discord_user_id)
    if target is None:
        return None, [], texts.ME_CHARACTER_EMPTY, 0
    if target.api_key_encrypted is None:
        if await key_state(session_factory, discord_user_id) is KeyState.INVALID:
            return None, [], texts.KEY_DEAD, 0
        return None, [], texts.ME_ALERT_NEEDS_KEY, 0
    top, shown = in_scheduler(await get_characters(session_factory, discord_user_id))
    characters = [(c.ocid, c.nickname) for c in shown]
    return target.api_key_encrypted, characters, None, len(top) - len(shown)
