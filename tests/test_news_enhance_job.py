"""강화 소식 잡 (#125) — 한 번만, 켠 서버에만, 한 메시지로, 호출 한도 안에서.

DB·넥슨·디스코드는 가짜다. 이력을 받는 코드와 캐시 판정은 진짜다. 저장하는 SQL 은
`tests/db/test_news_enhance.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.bot import texts
from maple_mate.compare import data as compare_data
from maple_mate.compare.context import Player
from maple_mate.compare.ids import gear_id
from maple_mate.history import luck, potential_service
from maple_mate.history import service as history
from maple_mate.history.cache import is_cache_fresh
from maple_mate.history.service import HistoryTarget
from maple_mate.news import broadcast, service
from maple_mate.news.rules import Entry
from maple_mate.news.service import Switches
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm, in_realm
from maple_mate.registration.service import Target

from .news_helpers import CONFIG, news_in, nothing_achieved

NIGHT = datetime(2027, 1, 8, 21, 0, tzinfo=KST)
QUARTER = timedelta(minutes=15)
NAMES = {1: "민지", 2: "하늘", 3: "지우"}
BOTH = Switches(enhance=True, destroy=True)
ENHANCE, DESTROY = Switches(True, False), Switches(False, True)
CAPE, WAND = "앱솔랩스 케이프", "아케인셰이드 완드"
LUCK, SETTINGS = "mm:compare:luck:-", "mm:me:home"
SECRET = "live_secret_key"


def _key(uid: int) -> str:
    return f"{SECRET}{uid}"


class _Cipher:
    def decrypt(self, token: str) -> str:
        return token.removeprefix("암호문:")

    def account_key(self, key: str) -> str:
        return f"계정:{key}"


class _Nexon:
    """부른 수를 센다. 이력은 부른 날짜의 것만 준다."""

    def __init__(self) -> None:
        self.level = {"o1": 288.3, "o2": 288.2, "o3": 287.0}
        self.logs: dict[str, list[tuple[int, dict]]] = {
            kind: [] for kind in ("starforce", "cube", "reset")
        }
        self.calls: Counter = Counter()
        self.broken: dict[int, Exception] = {}  # 유저 → 이력이 내는 오류
        self.stuck: set[int] = set()  # 대답이 오지 않는 유저
        self.days: list[tuple[str, int, str]] = []  # 부른 (이력, 유저, 날짜)
        self.lost: dict[str, float | Exception] = {}  # 날짜 → 걸리는 시간이나 오류
        self.gear: dict[str, dict] = {}  # ocid → 장비 응답. 없으면 오류
        self.gear_time = 0.0  # 장비를 받는 데 걸리는 시간

    async def _history(self, kind: str, key: str, day: str) -> list[dict]:
        uid = int(key.removeprefix(SECRET))
        self.calls[kind, uid] += 1
        self.days.append((kind, uid, day))
        if isinstance(lost := self.lost.get(day), Exception):
            raise lost
        await asyncio.sleep(lost or 0)
        if uid in self.stuck:
            await asyncio.sleep(3600)
        if uid in self.broken:
            raise self.broken[uid]
        rows = self.logs[kind]
        return [r for who, r in rows if who == uid and r["date_create"][:10] == day]

    async def starforce_history(self, key, day):
        return await self._history("starforce", key, day)

    async def cube_history(self, key, day):
        return await self._history("cube", key, day)

    async def potential_history(self, key, day):
        return await self._history("reset", key, day)

    async def character_basic(self, ocid, date=None, *, fresh=False):
        self.calls["fresh" if fresh else "basic", ocid] += 1
        if ocid not in self.level:
            raise NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)
        level, rate = divmod(self.level[ocid], 1)
        return {"character_level": int(level), "character_exp_rate": f"{rate * 100}"}

    def forget(self, ocid):
        """기억하는 것이 없다."""

    async def character_item_equipment(self, ocid):
        self.calls["gear", ocid] += 1
        await asyncio.sleep(self.gear_time)
        if ocid not in self.gear:
            raise NexonAPIError("x", "x", error_class=ErrorClass.INVALID_ID)
        return self.gear[ocid]

    async def fetch_image(self, url, **kwargs):
        raise NexonAPIError("x", "x", error_class=ErrorClass.NEXON_API)


class _World:
    """소식 채널을 켠 서버 9와 10. 민지(1)와 하늘(2)이 서버 9에 참여했다."""

    def __init__(self, monkeypatch) -> None:
        self.nexon = _Nexon()
        self.switches = {9: {1: BOTH, 2: BOTH}, 10: {}}
        self.names = {9: NAMES, 10: {uid: f"{name}이" for uid, name in NAMES.items()}}
        self.characters = {
            uid: [Target(None, uid, f"캐릭{uid}", f"o{uid}", "스카니아")]
            for uid in NAMES
        }
        self.unready: set[int] = set()
        self.failing: set[int] = set()  # 발송이 실패하는 서버
        self.sent: dict[int, list[dict]] = {9: [], 10: []}
        self.now = NIGHT
        self.marks: dict[int, dict[str, datetime]] = {}
        self.state: dict = {}
        self.pairs: dict = {}
        self.cache: dict = {}

        async def enabled_channels(sf, guild_id=None):
            return [(guild_id, guild_id) for guild_id in self.switches]

        async def boards(sf):
            return []

        async def prune(sf, guild_id, realm, ocids):
            pass

        async def load_state(sf, guild_id, realm):
            key = guild_id, realm
            return dict(self.state.get(key, {})), dict(self.pairs.get(key, {}))

        async def save_state(sf, guild_id, realm, entries, pairs):
            self.state.setdefault((guild_id, realm), {}).update(entries)
            self.pairs.setdefault((guild_id, realm), {}).update(pairs)

        async def days_led(*args):
            return None

        async def last_daily(sf):
            return None

        async def enhance_switches(sf, guild_id):
            rows = self.switches[guild_id].items()
            return {uid: on for uid, on in rows if on.enhance or on.destroy}

        async def load_marks(sf, user_ids):
            return {u: dict(self.marks[u]) for u in user_ids if u in self.marks}

        async def save_marks(sf, marks):
            for uid, seen in marks.items():
                self.marks.setdefault(uid, {}).update(seen)

        async def prune_marks(sf, starforce, potential):
            self.marks = {
                uid: {
                    kind: at
                    for kind, at in seen.items()
                    if uid in (starforce if kind == "starforce" else potential)
                }
                for uid, seen in self.marks.items()
            }

        async def get_users_history_targets(sf, user_ids):
            return [
                HistoryTarget(None, uid, "대표", f"o{uid}", f"암호문:{_key(uid)}")
                for uid in user_ids
            ]

        async def get_my_character_targets(sf, uid):
            return self.characters[uid]

        async def participant_ids(sf, guild_id):
            return list(self.switches[guild_id])

        async def get_targets(sf, guild_id, user_ids=None, realm=None):
            return [
                next(t for t in self.characters[uid] if in_realm(t.world, realm))
                for uid in user_ids
                if any(in_realm(t.world, realm) for t in self.characters[uid])
            ]

        async def record(*args, **kwargs):
            """error_log 에 적지 않는다."""

        async def cached(sf, account, kind, day, now):
            got = self.cache.get((account, kind, day))
            return got[0] if got and is_cache_fresh(day, got[1], now) else None

        async def store(sf, account, kind, day, rows, now, target):
            self.cache[account, kind, day] = rows, now

        async def star_rows(sf, account, dates, *columns):
            return [
                (day, at, {"starforce": rows})[: 2 + len(columns)]
                for (who, kind, day), (rows, at) in self.cache.items()
                if (who, kind) == (account, "starforce") and day in dates
            ]

        async def store_stars(sf, account, day, rows, now, target):
            await store(sf, account, "starforce", day, rows, now, target)
            return True

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.now

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(potential_service, "_cached", cached)
        monkeypatch.setattr(potential_service, "_store", store)
        monkeypatch.setattr(history, "_rows", star_rows)
        monkeypatch.setattr(history, "_store_records", store_stars)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast, "participant_ids", participant_ids)
        monkeypatch.setattr(broadcast, "datetime", Clock)
        monkeypatch.setattr(compare_data, "datetime", Clock)
        monkeypatch.setattr(compare_data, "_values", {})
        monkeypatch.setattr(compare_data, "_failed", {})
        monkeypatch.setattr(broadcast, "find_achieved", nothing_achieved)
        monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)
        monkeypatch.setattr(registration.error_log, "record", record)

    # ── 디스코드 ──

    def _guild(self, guild_id):
        names = self.names[guild_id]

        async def chunk():
            raise TimeoutError

        def get_member(uid):
            return SimpleNamespace(display_name=names[uid]) if uid in names else None

        ready = guild_id not in self.unready
        return SimpleNamespace(
            id=guild_id, chunked=ready, chunk=chunk, get_member=get_member
        )

    def _channel(self, channel_id):
        async def send(**kwargs):
            if channel_id in self.failing:
                raise OSError("끊김")
            self.sent[channel_id].append(kwargs)

        return SimpleNamespace(id=channel_id, send=send)

    # ── 할 일 ──

    @property
    def deps(self):
        return SimpleNamespace(
            config=CONFIG,
            session_factory=object(),
            nexon=self.nexon,
            cipher=_Cipher(),
        )

    async def run(self, now: datetime) -> dict[int, list[str]]:
        """잡을 한 번 돌리고 이번에 온 소식의 첫 줄을 서버마다 돌려준다."""
        self.now = now
        before = {guild_id: len(sent) for guild_id, sent in self.sent.items()}
        bot = SimpleNamespace(get_guild=self._guild, get_channel=self._channel)
        await broadcast.run_news_job(bot, self.deps)
        return {
            guild_id: [t for m in sent[before[guild_id] :] for t, _ in news_in(m)]
            for guild_id, sent in self.sent.items()
        }

    def star(self, uid, before, after, result="성공", *, at, item=CAPE, who=None):
        row = {
            "before_starforce_count": before,
            "after_starforce_count": after,
            "item_upgrade_result": result,
            "target_item": item,
            "character_name": who or f"캐릭{uid}",
            "date_create": at.isoformat(),
        }
        self.nexon.logs["starforce"].append((uid, row))

    def wear(self, uid, *worn, boss=(), ocid=None) -> None:
        """worn 과 boss = (부위, 이름, 별). 지금 낀 것이 1번 프리셋이고 boss 는 2번이다."""

        def made(items):
            return [
                {"item_equipment_slot": slot, "item_name": name, "starforce": f"{star}"}
                for slot, name, star in items
            ]

        self.nexon.gear[ocid or f"o{uid}"] = {
            "preset_no": 1,
            "item_equipment": made(worn),
            "item_equipment_preset_1": made(worn),
            "item_equipment_preset_2": made(boss),
        }

    async def remember_gear(self, at: datetime) -> None:
        """at 에 미리 받기가 돌아 모두의 장비가 남았다."""
        self.now = at
        for uid in self.switches[9]:
            for target in self.characters[uid]:
                player = Player(**vars(target))
                await compare_data.refresh(self.deps, player, "item")
        self.nexon.calls.clear()

    def legend(self, uid, *, at, item=WAND):
        row = {
            "cube_type": "블랙 큐브",
            "item_upgrade_result": "성공",
            "target_item": item,
            "character_name": f"캐릭{uid}",
            "before_potential_option": [{"grade": "유니크"}],
            "after_potential_option": [{"grade": "레전드리"}],
            "date_create": at.isoformat(),
        }
        self.nexon.logs["cube"].append((uid, row))

    def rolls(self, uid, *ats, item=WAND, who=None, **kinds) -> None:
        """ats 의 때마다 한 번씩 돌려 마지막에 레전드리가 된다. 옵션은 이어진다.

        kinds = 몇 번째에 무엇이 다른지: `start`(에픽에서 유니크가 된 것), `reset`(메소 재설정), `gap`(빠진 기록).
        """
        start, reset, gap = (kinds.get(k) for k in ("start", "reset", "gap"))
        for i, at in enumerate(ats):
            grades = "에픽" if i == start else "유니크", "유니크"
            if i == len(ats) - 1:
                grades = "유니크", "레전드리"
            row = {
                "target_item": item,
                "character_name": who or f"캐릭{uid}",
                "date_create": at.isoformat(),
            }
            for side, grade, n in zip(("before", "after"), grades, (i, i + 1)):
                value = f"{item} {uid} {n}번째 옵션"
                row[f"{side}_potential_option"] = [{"grade": grade, "value": value}]
            if i == gap:
                continue
            if i == reset:
                self.nexon.logs["reset"].append((uid, row | {"potential_type": "잠재"}))
            else:
                self.nexon.logs["cube"].append((uid, row | {"cube_type": "블랙 큐브"}))

    def overtake(self, guild_id=9) -> None:
        """이번 확인에서 하늘이 민지를 앞지른다."""
        self.state[guild_id, Realm.MAIN] = {
            "o1": Entry(288, 288.3),
            "o2": Entry(288, 288.2),
        }
        self.nexon.level["o2"] = 288.4


@pytest.fixture
def world(monkeypatch) -> _World:
    return _World(monkeypatch)


NOTHING = {9: [], 10: []}
STAR = "민지 님이 22성에 성공했어요"


async def _started(world) -> datetime:
    """첫 확인을 마쳤다. 다음 확인의 시각을 돌려준다."""
    assert await world.run(NIGHT) == NOTHING
    return NIGHT + QUARTER


def _buttons(message: dict) -> dict[str, str]:
    return {button.label: button.custom_id for button in message["view"].children}


# ── 일어난 직후 한 번 ───────────────────────────────────────────────────────


async def test_the_first_look_does_not_pour_out_the_past(world):
    for hours in (30, 20, 2):
        world.star(1, 21, 22, at=NIGHT - timedelta(hours=hours), item=f"장비{hours}")
    world.legend(1, at=NIGHT - timedelta(hours=1))
    assert await world.run(NIGHT) == NOTHING
    assert await world.run(NIGHT + QUARTER) == NOTHING


async def test_success_is_sent_at_the_next_check_and_only_once(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    assert await world.run(now) == {9: [STAR], 10: []}
    [message] = world.sent[9]
    [(_, text)] = news_in(message)
    assert text.splitlines()[0] == CAPE
    # 확인한 때가 아니라 넥슨의 기록에 적힌 때다
    when = "2027년 1월 8일 오후 9:05"
    assert message["content"].endswith(f"\n-# {when} · NEXON Open API")
    assert _buttons(message) == {
        "내 것과 비교": gear_id(Realm.MAIN, 1, "s22", "o1", CAPE),
        "비교하기": LUCK,
        "축하하기": "mm:news:cheer",
        "내 설정": SETTINGS,
    }
    assert message["allowed_mentions"].users is False
    assert [f.filename for f in message["files"]] == ["news-main.webp"]
    for step in range(1, 4):
        assert await world.run(now + step * QUARTER) == NOTHING


async def test_a_failed_send_or_a_restart_does_not_repeat_it(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    world.failing = {9}
    assert await world.run(now) == NOTHING
    world.failing = set()
    world.cache.clear()
    assert await world.run(now + QUARTER) == NOTHING


async def test_a_late_cube_is_not_missed(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=14))
    await world.run(now)
    world.legend(1, at=NIGHT + timedelta(minutes=3))  # 넥슨에 늦게 들어왔다
    sent = await world.run(now + QUARTER)
    assert sent == {9: ["민지 님이 레전드리를 띄웠어요"], 10: []}


async def test_night_news_comes_one_by_one_in_time_order(world):
    """새벽을 쉰 8시에 일어난 순서대로, 소리 없이 한 건씩 올린다. 순위는 8시에 확인한 것이라 끝이다."""
    last = NIGHT.replace(hour=0, minute=45) + timedelta(days=1)
    assert await world.run(last) == NOTHING
    world.star(1, 21, 0, "파괴", at=last.replace(hour=2, minute=14), item="해머")
    world.star(2, 21, 22, at=last.replace(minute=50))
    world.star(1, 21, 21, "실패(유지)", at=last.replace(hour=3))
    world.overtake()
    morning = last.replace(hour=8, minute=0)
    sent = await world.run(morning)
    assert sent == {
        9: [
            "하늘 님이 22성에 성공했어요",
            "민지 님의 21성이 파괴됐어요",
            "하늘 님이 민지 님의 경험치를 앞질렀어요",
        ],
        10: [],
    }
    messages = world.sent[9]
    assert [m["silent"] for m in messages] == [True] * 3
    ends = [m["content"].splitlines()[-1] for m in messages]
    day = "-# 2027년 1월 9일 오전"
    assert ends == [
        f"{day} 12:50 · NEXON Open API",
        f"{day} 2:14 · NEXON Open API",
        f"{day} 8:00 확인 · NEXON Open API",
    ]
    cheers = ["축하하기" in _buttons(m) for m in messages]
    assert cheers == [True, False, True]


async def test_midnight_is_not_a_gap(world):
    late = NIGHT.replace(hour=23, minute=45)
    assert await world.run(late) == NOTHING
    world.star(1, 21, 22, at=late.replace(minute=58))
    assert await world.run(late + QUARTER) == {9: [STAR], 10: []}


# ── 서버마다 ────────────────────────────────────────────────────────────────


async def test_one_lookup_and_each_server_uses_its_own_name(world):
    # 서버 10에는 비교할 친구가 없다
    world.switches[10] = {1: BOTH}
    now = await _started(world)
    world.nexon.calls.clear()
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    assert await world.run(now) == {9: [STAR], 10: ["민지이 님이 22성에 성공했어요"]}
    assert world.nexon.calls["starforce", 1] == 1  # 어제 것은 이미 확정됐다


@pytest.mark.parametrize(
    ("nine", "ten"),
    [(ENHANCE, DESTROY), (DESTROY, ENHANCE), (Switches(False, False), BOTH)],
)
async def test_each_server_keeps_its_own_switches(world, nine, ten):
    world.switches = {9: {1: nine}, 10: {1: ten}}
    await world.run(NIGHT)
    at = NIGHT + timedelta(minutes=5)
    world.star(1, 21, 22, at=at)
    world.legend(1, at=at)
    world.star(1, 21, 12, "파괴", at=at, item="파프니르 해머")
    await world.run(NIGHT + QUARTER)
    for guild_id, on in ((9, nine), (10, ten)):
        messages = world.sent[guild_id]
        assert len(messages) == 2 * on.enhance + on.destroy
        text = "".join(str(news_in(m)) for m in messages)
        shown = [word in text for word in ("성공", "레전드리", "파괴")]
        assert shown == [on.enhance, on.enhance, on.destroy]


async def test_nobody_is_asked_when_both_are_off(world):
    """전부터 참여하던 사람은 둘 다 꺼진 채로 옮겨졌다."""
    off = Switches(False, False)
    world.switches[9] = {1: off, 2: off}
    await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    assert await world.run(NIGHT + QUARTER) == NOTHING
    assert not {kind for kind, _ in world.nexon.calls} & {"starforce", "cube", "reset"}
    assert world.marks == {}


@pytest.mark.parametrize("off", [Switches(False, False), DESTROY])
async def test_turning_it_back_on_starts_from_now(world, off):
    now = await _started(world)
    world.switches[9][1] = off
    await world.run(now)
    world.legend(1, at=now + timedelta(minutes=5))
    if off is not DESTROY:
        world.star(1, 21, 22, at=now + timedelta(minutes=5))
    assert await world.run(now + QUARTER) == NOTHING
    world.switches[9][1] = BOTH
    assert await world.run(now + 2 * QUARTER) == NOTHING
    world.star(1, 21, 22, at=now + timedelta(minutes=35))
    assert await world.run(now + 3 * QUARTER) == {9: [STAR], 10: []}


async def test_destroying_an_item_right_after_is_not_a_success(world):
    """파괴 소식을 끈 서버라고 이미 없어진 별을 축하하지 않는다."""
    world.switches[9][1] = ENHANCE
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    world.star(1, 22, 12, "파괴", at=NIGHT + timedelta(minutes=6))
    assert await world.run(now) == NOTHING


async def test_turning_it_off_while_we_look_counts(world, monkeypatch):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    save = service.save_marks

    async def turned_off(sf, marks):
        world.switches[9][1] = DESTROY
        await save(sf, marks)

    monkeypatch.setattr(service, "save_marks", turned_off)
    assert await world.run(now) == NOTHING


async def test_only_friends_who_are_here_and_characters_they_keep(world):
    world.names[9] = {2: "하늘"}  # 민지가 서버를 떠났다
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    world.star(1, 21, 22, at=at)
    world.star(2, 21, 22, at=at, who="뺀캐릭")
    assert await world.run(now) == NOTHING
    assert world.nexon.calls["starforce", 1] == 0


async def test_marks_wait_for_a_server_whose_members_did_not_load(world):
    now = await _started(world)
    world.unready = {9}
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    assert await world.run(now) == NOTHING
    world.unready = set()
    assert await world.run(now + QUARTER) == {9: [STAR], 10: []}


# ── 순위 소식과 함께 ────────────────────────────────────────────────────────


async def test_news_of_one_check_is_a_message_each(world):
    """낮에 여러 건이 겹쳐도 한 건씩이고, 소리는 첫 건만 난다."""
    now = await _started(world)
    world.overtake()
    at = NIGHT + timedelta(minutes=5)
    world.star(1, 21, 12, "파괴", at=at, item="파프니르 해머")
    world.star(1, 21, 22, at=at)
    assert (await world.run(now))[9] == [
        STAR,
        "민지 님의 21성이 파괴됐어요",
        "하늘 님이 민지 님의 경험치를 앞질렀어요",
    ]
    messages = world.sent[9]
    assert [m["silent"] for m in messages] == [False, True, True]
    assert [next(iter(_buttons(m))) for m in messages] == [
        "내 것과 비교",
        "비교하기",
        "비교하기",
    ]


async def test_enhance_news_does_not_wait_for_an_outage(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    level, world.nexon.level = world.nexon.level, {}
    before = dict(world.state)
    assert await world.run(now) == {9: [STAR], 10: []}
    assert world.state == before  # 순위는 복구 뒤에 비교한다
    world.nexon.level = level
    world.overtake()
    [title] = (await world.run(now + QUARTER))[9]
    assert "앞질렀어요" in title


async def test_trouble_with_enhance_news_does_not_stop_the_race(world, monkeypatch):
    now = await _started(world)
    world.overtake()

    async def boom(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(service, "save_marks", boom)
    [title] = (await world.run(now))[9]
    assert "앞질렀어요" in title


async def test_each_world_uses_its_own_character(world):
    chal = Target(None, 2, "예티", "c2", "챌린저스3")
    world.characters[2].append(chal)
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    world.star(2, 19, 20, at=at, who="예티")
    world.star(1, 21, 22, at=at)
    assert (await world.run(now))[9] == [
        STAR,
        "챌린저스 하늘 님이 20성에 성공했어요",
    ]
    main, challengers = world.sent[9]
    names = [f.filename for m in (main, challengers) for f in m["files"]]
    assert names == ["news-main.webp", "news-challengers.webp"]
    assert _buttons(main)["내 것과 비교"].split(":")[2] == "main"
    assert "내 것과 비교" not in _buttons(challengers)  # 그 월드에는 견줄 친구가 없다
    # 이미 조회한 캐릭터의 그림은 다시 묻지 않는다
    assert (world.nexon.calls["basic", "o1"], world.nexon.calls["basic", "c2"]) == (
        0,
        1,
    )


# ── 내 것과 비교 (#292) ─────────────────────────────────────────────────────


@pytest.mark.parametrize("why", ["부캐", "파괴", "혼자", "순위 소식"])
async def test_news_without_a_gear_to_compare_has_no_button(world, why):
    if why == "부캐":
        world.characters[1].append(Target(None, 1, "부캐", "o9", "스카니아"))
    if why == "혼자":
        world.switches[9].pop(2)
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    if why == "순위 소식":
        world.overtake()
    if why == "파괴":
        world.star(1, 21, 0, "파괴", at=at)
    elif why != "순위 소식":
        world.star(1, 21, 22, at=at, who="부캐" if why == "부캐" else None)
    await world.run(now)
    [message] = world.sent[9]
    cheer = [] if why == "파괴" else ["축하하기"]
    assert list(_buttons(message)) == ["비교하기", *cheer, "내 설정"]


async def test_the_button_is_there_while_the_race_rests(world):
    """기본 정보를 하나도 받지 못한 회차. 비교할 친구가 있는 것은 그대로다."""
    now = await _started(world)
    world.nexon.level.clear()
    world.legend(1, at=NIGHT + timedelta(minutes=5))
    await world.run(now)
    [message] = world.sent[9]
    made = gear_id(Realm.MAIN, 1, "p", "o1", WAND)
    assert _buttons(message)["내 것과 비교"] == made


async def test_the_button_costs_no_call(world):
    """부위는 누를 때 찾는다. 보낼 때 장비나 전투력을 묻지 않는다."""
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    world.nexon.calls.clear()
    await world.run(now)
    assert "내 것과 비교" in _buttons(world.sent[9][0])
    kinds = {kind for kind, _ in world.nexon.calls}
    assert kinds == {"fresh", "starforce", "cube", "reset"}


# ── 레전드리가 몇 번 만인지 (#306) ─────────────────────────────────────────

HOUR, DAY = timedelta(hours=1), timedelta(days=1)
LEGEND_NEWS = {9: ["민지 님이 레전드리를 띄웠어요"], 10: []}


def _second(message: dict) -> str:
    """아이템 아래의 말."""
    [(_, text)] = news_in(message)
    return text.splitlines()[1]


def _cheered(message: dict) -> bool:
    return _second(message) in texts.NEWS_LEGEND_CHEERS


async def _legend_calls(world) -> tuple[list[str], int]:
    """(레전드리 회차에 앞 기록을 물은 날짜, 큐브와 재설정을 부른 수)."""
    now = await _started(world)
    world.nexon.days.clear()
    assert await world.run(now) == LEGEND_NEWS
    asked = [day for kind, uid, day in world.nexon.days if kind != "starforce"]
    old = [d for d in asked if d < (NIGHT - DAY).date().isoformat()]
    return sorted(set(old), reverse=True), len(old)


async def test_the_start_within_two_days_costs_no_call(world):
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 25 * HOUR, at - DAY, at - 2 * HOUR, at, start=0, reset=2)
    assert await _legend_calls(world) == ([], 0)
    assert _second(world.sent[9][0]) == "유니크에서 3번 만에 올렸어요"


async def test_we_go_back_a_day_at_a_time_until_the_start(world):
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 4 * DAY, at - 3 * DAY, at - 3 * DAY + HOUR, at, start=0)
    assert await _legend_calls(world) == (["2027-01-06", "2027-01-05", "2027-01-04"], 6)
    assert _second(world.sent[9][0]) == "유니크에서 3번 만에 올렸어요"


@pytest.mark.parametrize("start", [None, 0])
async def test_ten_calls_at_most_and_only_what_seven_days_show(world, start):
    """유니크가 된 것이 이레보다 전이면 있어도 보지 않는다."""
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 7 * DAY, at - 6 * DAY, at - DAY, at, start=start)
    days, calls = await _legend_calls(world)
    assert (days[0], days[-1], calls) == ("2027-01-06", "2027-01-02", 10)
    text = "최근 7일 기록에서 3번 돌린 끝에 올렸어요"
    assert _second(world.sent[9][0]) == text


async def test_a_broken_chain_stops_right_away(world):
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 3 * DAY, at - 2 * DAY, at - DAY, at, start=0, gap=1)
    assert await _legend_calls(world) == (["2027-01-06", "2027-01-05"], 4)
    assert _cheered(world.sent[9][0])


@pytest.mark.parametrize("why", ["오류", "늦음", "키 무효"])
async def test_a_day_we_could_not_get_is_not_counted_around(
    world, why, caplog, monkeypatch
):
    """그제를 못 받으면 그 앞을 알 수 없다. 소식은 응원과 함께 나간다."""
    monkeypatch.setattr(service, "_ROLLS_LIMIT", 0.05)
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 3 * DAY, at - 2 * HOUR, at, start=0)
    world.rolls(2, at - HOUR, at, start=0)
    code = "OPENAPI00005" if why == "키 무효" else "OPENAPI00001"
    error = NexonAPIError(code, f"bad key {_key(1)}")
    world.nexon.lost["2027-01-06"] = 1.0 if why == "늦음" else error
    now = await _started(world)
    mine, other = (await world.run(now))[9]
    assert mine == "민지 님이 레전드리를 띄웠어요"
    assert _cheered(world.sent[9][0])
    # 다른 사람의 것은 그대로다
    assert other == "하늘 님이 레전드리를 띄웠어요"
    assert _second(world.sent[9][1]) == "유니크에서 한 번에 올렸어요"
    assert "레전드리의 앞 기록 조회 실패" in caplog.text
    for word in (SECRET, "암호문:", "계정:", *NAMES.values(), WAND, "옵션", "캐릭1"):
        assert word not in caplog.text
    assert await world.run(now + QUARTER) == NOTHING


async def test_what_was_already_counted_survives_a_failure(world):
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - HOUR, at, start=0)
    world.rolls(1, at - HOUR, at, item="몽환의 벨트")
    world.nexon.lost["2027-01-06"] = NexonAPIError("OPENAPI00001", "x")
    await world.run(await _started(world))
    [(_, text)] = news_in(world.sent[9][0])
    assert text.count("한 번에") == 1 and "기록에서" not in text


async def test_two_servers_share_the_older_days(world):
    world.switches[10] = {1: BOTH}
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 2 * DAY, at, start=0)
    now = await _started(world)
    world.nexon.days.clear()
    await world.run(now)
    assert [_second(world.sent[g][0]) for g in (9, 10)] == [
        "유니크에서 한 번에 올렸어요"
    ] * 2
    assert sorted(d for d in world.nexon.days if d[2] == "2027-01-06") == [
        ("cube", 1, "2027-01-06"),
        ("reset", 1, "2027-01-06"),
    ]


async def test_nobody_else_is_asked_for_older_days(world):
    """레전드리가 없는 사람, 뺀 캐릭터의 레전드리."""
    at = NIGHT + timedelta(minutes=5)
    world.star(1, 21, 22, at=at)
    world.rolls(2, at - HOUR, at, who="뺀캐릭")
    now = await _started(world)
    world.nexon.days.clear()
    assert await world.run(now) == {9: [STAR], 10: []}
    assert {day for *_, day in world.nexon.days} <= {"2027-01-07", "2027-01-08"}


async def test_a_key_changed_while_we_look_is_not_mixed_in(world, monkeypatch):
    """앞 기록을 받는 사이 다른 계정의 키로 바꿨다. 처음 물은 계정의 기록만 본다."""
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 3 * DAY, at - 2 * DAY, at, start=0)
    now = await _started(world)
    targets, asked = service.get_users_history_targets, []

    async def changed(sf, user_ids):
        asked.append(user_ids)
        key = f"암호문:{_key(1 if len(asked) == 1 else 77)}"
        return [replace(t, api_key_encrypted=key) for t in await targets(sf, [1])]

    monkeypatch.setattr(service, "get_users_history_targets", changed)
    world.nexon.days.clear()
    assert await world.run(now) == LEGEND_NEWS
    assert {uid for _, uid, _ in world.nexon.days} == {1}
    assert _second(world.sent[9][0]) == "유니크에서 2번 만에 올렸어요"


async def test_a_new_account_starts_from_its_own_records(world):
    """키를 다른 계정의 것으로 바꾼 뒤. 이전 계정에서 돌린 것은 세지도, 시작으로 보지도 않는다."""
    at = NIGHT + timedelta(minutes=5)
    world.rolls(1, at - 2 * DAY, at - DAY, at, start=0)
    rows = world.nexon.logs["cube"]
    rows[:] = [(77 if i < 2 else uid, row) for i, (uid, row) in enumerate(rows)]
    await _legend_calls(world)
    assert _cheered(world.sent[9][0])


# ── 하나뿐 (#294) ───────────────────────────────────────────────────────────

HAT, OTHER_HAT = "앱솔랩스 헬름", "하이네스 워리어헬름"
AT = NIGHT + timedelta(minutes=5)  # 민지가 22성에 성공한 때
OFF = Switches(enhance=False, destroy=False)
ONLY = "참여한 친구 3명이 낀 모자 중 22성 이상은 이것뿐이에요"


@pytest.fixture
async def hats(world) -> _World:
    """참여자 셋. 민지의 모자가 방금 22성이 됐고 친구들은 21성과 17성이다. 장비 값도 다 있다."""
    world.switches[9][3] = BOTH
    world.wear(1, ("모자", HAT, 21))
    world.wear(2, ("모자", HAT, 21))
    world.wear(3, ("모자", OTHER_HAT, 17))
    await _started(world)
    await world.remember_gear(NIGHT + timedelta(minutes=2))
    world.wear(1, ("모자", HAT, 22))
    world.star(1, 21, 22, at=AT, item=HAT)
    return world


async def _said(world, now=NIGHT + QUARTER) -> str:
    """이번 확인에 나간 민지의 소식에서 아이템 아래의 말. 응원이면 `응원`."""
    sent = len(world.sent[9])
    await world.run(now)
    [message] = [m for m in world.sent[9][sent:] if "민지 님이" in m["content"]]
    second = news_in(message)[0][1].splitlines()[1]
    return "응원" if second in texts.NEWS_STAR_CHEERS else second


def _why(caplog) -> str:
    """로그에 남은 까닭."""
    [line] = [m for m in caplog.messages if m.startswith("하나뿐 문장: ")]
    return line.removeprefix("하나뿐 문장: ")


@pytest.fixture
def logged(caplog):
    caplog.set_level(logging.INFO)
    return caplog


async def test_the_only_one_is_said_with_one_call(hats, logged):
    """모두의 장비 값이 있으면 주인공의 장비만 다시 받는다. 강화 이력을 부르는 수는 그대로다."""
    assert await _said(hats) == ONLY
    gear = {ocid: n for (kind, ocid), n in hats.nexon.calls.items() if kind == "gear"}
    assert gear == {"o1": 1}
    asked = Counter(uid for kind, uid, _ in hats.nexon.days if kind == "starforce")
    assert set(asked.values()) == {3}  # 어제는 한 번, 오늘은 확인마다
    assert _why(logged) == "0=1"
    title, *lines = hats.sent[9][0]["content"].splitlines()
    assert (title, lines[:2]) == (f"**{STAR}**", [HAT, ONLY])
    assert len(lines) == 3  # 줄이 늘지 않는다. 마지막은 기준 줄


async def test_values_we_do_not_have_are_fetched(hats):
    compare_data._values.clear()
    assert await _said(hats) == ONLY
    assert [hats.nexon.calls["gear", f"o{uid}"] for uid in (1, 2, 3)] == [1, 1, 1]


async def _two_of_us(world):
    del world.switches[9][3]


async def _alone(world):
    world.switches[9] = {1: BOTH}


async def _one_has_no_character_here(world):
    world.characters[3] = []


async def _a_side_character(world):
    world.characters[1].append(Target(None, 1, "부캐", "o9", "스카니아"))
    world.wear(1, ("모자", HAT, 22), ocid="o9")
    world.nexon.logs["starforce"].clear()
    world.star(1, 21, 22, at=AT, item=HAT, who="부캐")


async def _a_spare(world):
    """강화한 것은 창고에 있다."""
    world.wear(1, ("모자", OTHER_HAT, 22))


async def _a_spare_of_the_same_name(world):
    """낀 것은 전부터 22성이고 이름이 같은 여벌이 22성이 됐다."""
    compare_data._values.clear()
    await world.remember_gear(NIGHT + timedelta(minutes=2))


async def _not_there_yet(world):
    world.wear(1, ("모자", HAT, 21))


async def _my_gear_is_lost(world):
    del world.nexon.gear["o1"]


async def _a_friend_is_unknown(world):
    """한 번도 받지 못했다."""
    del compare_data._values["item", "o3"], world.nexon.gear["o3"]


async def _a_friend_is_only_an_old_value(world):
    """한 시간 전의 값은 있지만 지금은 받지 못한다."""
    got = compare_data._values["item", "o3"]
    old = got._replace(at=got.at - timedelta(hours=1))
    compare_data._values["item", "o3"] = old
    del world.nexon.gear["o3"]


def _friend(star, name=OTHER_HAT, **more):
    async def change(world):
        world.wear(3, ("모자", name, star), **more)
        compare_data._values.pop(("item", "o3"), None)

    return change


async def _the_boss_preset(world):
    """친구가 사냥 세팅으로 접속을 끊었다."""
    world.wear(3, ("모자", OTHER_HAT, 17), boss=[("모자", HAT, 22)])
    compare_data._values.pop(("item", "o3"))


async def _my_other_preset(world):
    world.wear(1, ("모자", HAT, 22), boss=[("모자", OTHER_HAT, 22)])


async def _together(world):
    """같은 확인에서 하늘도 성공했다. 장비 값은 아직 21성이다."""
    world.star(2, 21, 22, at=AT, item=HAT)


async def _a_friend_made_what_we_do_not_see(world):
    """그 아이템의 부위를 모른다."""
    world.star(3, 21, 22, at=NIGHT - timedelta(hours=3), item="처음 보는 투구")


async def _a_record_without_a_name(world):
    world.star(3, 21, 22, at=NIGHT - timedelta(hours=3), item=OTHER_HAT)
    world.nexon.logs["starforce"][-1][1]["character_name"] = ""


async def _records_are_lost(world):
    world.nexon.broken[3] = NexonAPIError("OPENAPI00005", "x")


@pytest.mark.parametrize(
    ("change", "why"),
    [
        (_two_of_us, 4),
        (_alone, 4),
        (_one_has_no_character_here, 4),
        (_a_side_character, 2),
        (_a_spare, 3),
        (_a_spare_of_the_same_name, 3),
        (_not_there_yet, 3),
        (_my_gear_is_lost, 3),
        (_a_friend_is_unknown, 4),
        (_a_friend_is_only_an_old_value, 4),
        (_friend(22), 5),
        (_friend(23, HAT), 5),
        (_the_boss_preset, 5),
        (_my_other_preset, 5),
        (_together, 6),
        (_a_friend_made_what_we_do_not_see, 6),
        (_a_record_without_a_name, 6),
        (_records_are_lost, 6),
    ],
)
async def test_one_doubt_is_enough_to_cheer_instead(hats, logged, change, why):
    await change(hats)
    assert await _said(hats) == "응원"
    # 함께 해낸 친구도 소식이 된다. 그 친구의 장비는 아직 옛 값이다
    assert _why(logged) == ("3=1 · 6=1" if change is _together else f"{why}=1")


async def test_a_spare_is_noticed_after_other_news_of_the_same_person(hats):
    """먼저 만든 소식이 장비 값을 새로 받아도, 낀 것이 전부터 22성이었던 것을 안다 (PR 382 검토)."""
    hats.wear(1, ("모자", HAT, 22), ("망토", CAPE, 22))
    await _a_spare_of_the_same_name(hats)
    hats.wear(1, ("모자", HAT, 22), ("망토", CAPE, 23))
    hats.star(1, 22, 23, at=AT, item=CAPE)
    await hats.run(NIGHT + QUARTER)
    assert len(hats.sent[9]) == 2
    said = [news_in(m)[0][1].splitlines()[:2] for m in hats.sent[9]]
    assert said[0] == [CAPE, ONLY.replace("모자", "망토").replace("22", "23")]
    assert said[1][0] == HAT and said[1][1] in texts.NEWS_STAR_CHEERS


async def test_both_who_made_it_together_get_a_cheer(hats, logged):
    """장비 값에 둘 다 보이든 아니든 어느 쪽도 하나뿐이 아니다."""
    await _together(hats)
    hats.wear(2, ("모자", HAT, 22))
    assert await _said(hats) == "응원"
    assert "이것뿐" not in str(news_in(hats.sent[9][0]))


async def test_a_friend_whose_news_is_already_out_counts(world):
    """20분 전에 하늘의 22성이 소식으로 나갔고, 장비 조회는 아직 21성이다."""
    world.switches[9][3] = BOTH
    for uid, star in ((1, 21), (2, 21), (3, 17)):
        world.wear(uid, ("모자", HAT, star))
    now = await _started(world)
    world.star(2, 21, 22, at=AT, item=HAT)
    assert await world.run(now) == {9: ["하늘 님이 22성에 성공했어요"], 10: []}
    world.wear(1, ("모자", HAT, 22))
    world.star(1, 21, 22, at=now + timedelta(minutes=10), item=HAT)
    assert await _said(world, now + QUARTER) == "응원"


async def test_other_gear_of_a_friend_does_not_matter(hats):
    """다른 부위, 더 낮은 별, 부캐의 성공은 막지 않는다."""
    hats.characters[2].append(Target(None, 2, "부캐", "o9", "스카니아"))
    hats.wear(2, ("모자", HAT, 21), ("망토", CAPE, 23))
    compare_data._values.pop(("item", "o2"))
    before = NIGHT - timedelta(hours=2)
    hats.star(2, 22, 23, at=before, item=CAPE)
    hats.star(2, 20, 21, at=before, item=HAT)
    hats.star(2, 21, 22, at=before, item=HAT, who="부캐")
    assert await _said(hats) == ONLY


async def test_a_friend_with_both_off_is_seen_by_the_gear(hats):
    hats.switches[9][3] = OFF
    hats.nexon.calls.clear()
    assert await _said(hats) == ONLY
    assert not hats.nexon.calls["starforce", 3]
    # 장비에 22성이 보이면 그 사람도 센다
    hats.star(1, 21, 22, at=AT + QUARTER, item=HAT)
    await _friend(22)(hats)
    assert await _said(hats, NIGHT + 2 * QUARTER) == "응원"


async def test_someone_who_just_came_in_is_not_left_out(hats, logged, monkeypatch):
    """넥슨을 기다리는 사이 들어온 사람의 장비와 이력은 모른다."""
    hats.names[9] = NAMES | {4: "도윤"}
    hats.characters[4] = [Target(None, 4, "캐릭4", "o4", "스카니아")]
    fetch = service.fetch_feats

    async def slow(*args):
        found = await fetch(*args)
        hats.switches[9][4] = BOTH
        return found

    monkeypatch.setattr(service, "fetch_feats", slow)
    assert await _said(hats) == "응원"
    assert _why(logged) == "4=1"


async def test_someone_who_just_left_is_not_counted(hats, monkeypatch):
    hats.names[9] = NAMES | {4: "도윤"}
    hats.characters[4] = [Target(None, 4, "캐릭4", "o4", "스카니아")]
    hats.switches[9][4] = BOTH
    fetch = service.fetch_feats

    async def slow(*args):
        found = await fetch(*args)
        del hats.switches[9][4]
        return found

    monkeypatch.setattr(service, "fetch_feats", slow)
    assert await _said(hats) == ONLY


async def test_night_news_has_the_line_too(hats):
    assert await _said(hats, NIGHT.replace(hour=8) + timedelta(days=1)) == ONLY


async def test_other_news_of_the_same_check_does_not_matter(hats, logged):
    """한 건씩 올리므로 순위 소식이나 파괴가 함께 있어도 적는다."""
    hats.overtake()
    hats.star(2, 21, 0, "파괴", at=AT, item=CAPE)
    assert await _said(hats) == ONLY
    assert "이것뿐" not in "".join(m["content"] for m in hats.sent[9][1:])
    assert _why(logged) == "0=1"


@pytest.mark.parametrize("what", ["파괴", "레전드리"])
async def test_only_a_success_is_judged(hats, logged, what):
    """파괴와 레전드리는 하나뿐인지 묻지 않는다."""
    hats.nexon.logs["starforce"].clear()
    if what == "파괴":
        hats.star(1, 21, 0, what, at=AT, item=HAT)
    else:
        hats.legend(1, at=AT, item=HAT)
    await hats.run(NIGHT + QUARTER)
    [(title, said)] = news_in(hats.sent[9][0])
    assert what in title and "이것뿐" not in said
    assert not hats.nexon.calls["gear", "o1"]
    assert not [m for m in logged.messages if m.startswith("하나뿐")]


@pytest.mark.parametrize("trouble", ["느림", "오류"])
async def test_trouble_with_the_line_does_not_stop_the_news(
    hats, logged, monkeypatch, trouble
):
    monkeypatch.setattr(broadcast, "_ONLY_ONE_LIMIT", 0.05)
    if trouble == "느림":
        hats.nexon.gear_time = 3600
    else:
        monkeypatch.setattr(broadcast.only_one, "blocked", None)
    assert await _said(hats) == "응원"
    assert _why(logged) == "7=1"


async def test_the_slowest_friends_share_one_limit(hats, monkeypatch):
    """사람마다가 아니라 모두 합쳐서 잰다."""
    monkeypatch.setattr(broadcast, "_ONLY_ONE_LIMIT", 0.15)
    compare_data._values.clear()
    hats.nexon.gear_time = 0.1  # 주인공 다음에 친구들. 하나씩은 안에 든다
    assert await _said(hats) == "응원"


async def test_challengers_are_counted_apart(hats, challengers_enabled):
    """챌린저스끼리 센다. 본서버의 22성은 막지 않는다."""
    hats.nexon.logs["starforce"].clear()
    for uid in (1, 2, 3):
        hats.characters[uid].append(
            Target(None, uid, f"챌{uid}", f"c{uid}", "챌린저스")
        )
        hats.wear(uid, ("모자", HAT, 22 if uid == 1 else 20), ocid=f"c{uid}")
    await _friend(23)(hats)
    hats.star(1, 21, 22, at=AT, item=HAT, who="챌1")
    assert await _said(hats) == ONLY


async def test_no_name_and_no_place_in_the_log(hats, logged):
    """누구 때문에 말하지 않았는지도 남기지 않는다."""
    await _records_are_lost(hats)
    await hats.run(NIGHT + QUARTER)
    [line] = [m for m in logged.messages if m.startswith("하나뿐")]
    assert line == "하나뿐 문장: 6=1"


async def test_looking_does_not_change_a_saved_character(hats, monkeypatch):
    """넥슨이 모르는 ocid 라도 소식이 캐릭터를 다시 찾아 바꾸지 않는다."""
    changed = []

    async def refresh_ocid(*args):
        changed.append(args)

    monkeypatch.setattr(registration, "refresh_ocid", refresh_ocid)
    await _a_friend_is_unknown(hats)
    assert await _said(hats) == "응원"
    assert changed == []


# ── 개인 키 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("switches", "most"), [(BOTH, 213), (DESTROY, 71)])
async def test_calls_of_one_key_in_a_day(world, switches, most):
    world.switches = {9: {1: switches}, 10: {1: switches}}
    at = NIGHT.replace(hour=8, minute=0)
    await world.run(at - timedelta(hours=7, minutes=15))  # 어젯밤 00:45
    world.nexon.calls.clear()
    checks = 0
    while at <= NIGHT.replace(hour=0, minute=45) + timedelta(days=1):
        await world.run(at)
        checks, at = checks + 1, at + QUARTER
    calls = sum(world.nexon.calls[kind, 1] for kind in ("starforce", "cube", "reset"))
    assert checks == 68 and calls <= most < 1000


async def test_the_luck_screen_and_the_news_share_what_they_fetched(world):
    now = await _started(world)
    [target] = await service.get_users_history_targets(None, [1])
    account = world.deps.cipher.account_key(_key(1))
    for ago in range(1, 365):  # 지난 기록은 미리 받아 두었다
        world.cache[account, "starforce", now.date() - ago * DAY] = [], now
    await luck.summarize(world.deps, target, now)
    world.nexon.calls.clear()
    await world.run(now + timedelta(minutes=4))
    kinds = {kind for kind, uid in world.nexon.calls if uid == 1}
    assert kinds == {"cube", "reset"}  # 스타포스만 함께 쓴다


async def test_one_broken_key_costs_only_that_person(world, caplog, monkeypatch):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(service, "_HISTORY_LIMIT", 0.05)
    world.switches[9][3] = BOTH
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    for uid in (1, 2, 3):
        world.star(uid, 21, 22, at=at)
    world.nexon.broken[2] = NexonAPIError("OPENAPI00005", f"bad key {_key(2)}")
    world.nexon.stuck = {3}
    assert await world.run(now) == {9: [STAR], 10: []}
    assert "OPENAPI00005" in caplog.text and "TimeoutError" in caplog.text
    # 표시가 그대로라 풀리면 다음 확인에서 나온다
    world.nexon.broken, world.nexon.stuck = {}, set()
    assert (await world.run(now + QUARTER))[9] == [
        "하늘 님이 22성에 성공했어요",
        "지우 님이 22성에 성공했어요",
    ]
    # 키도, 누가 무엇을 했는지도 로그에 없다
    for word in (SECRET, "암호문:", "계정:", *NAMES.values(), CAPE, "캐릭1"):
        assert word not in caplog.text
