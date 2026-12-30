"""강화 소식 잡 (#125) — 한 번만, 켠 서버에만, 한 메시지로, 호출 한도 안에서.

DB·넥슨·디스코드는 가짜다. 이력을 받는 코드와 캐시 판정은 진짜다. 저장하는 SQL 은
`tests/db/test_news_enhance.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest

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
        self.logs: dict[str, list[tuple[int, dict]]] = {"starforce": [], "cube": []}
        self.calls: Counter = Counter()
        self.broken: dict[int, Exception] = {}  # 유저 → 이력이 내는 오류
        self.stuck: set[int] = set()  # 대답이 오지 않는 유저

    async def _history(self, kind: str, key: str, day: str) -> list[dict]:
        uid = int(key.removeprefix(SECRET))
        self.calls[kind, uid] += 1
        if uid in self.stuck:
            await asyncio.sleep(3600)
        if uid in self.broken:
            raise self.broken[uid]
        rows = self.logs.get(kind, [])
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

        async def store(sf, account, kind, day, rows, now):
            self.cache[account, kind, day] = rows, now

        async def cached_stars(sf, account, day, now):
            return await cached(sf, account, "starforce", day, now)

        async def store_stars(sf, account, day, rows, now):
            await store(sf, account, "starforce", day, rows, now)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return self.now

        for name, fake in list(locals().items()):
            if callable(fake) and hasattr(service, name):
                monkeypatch.setattr(service, name, fake)
        monkeypatch.setattr(potential_service, "_cached", cached)
        monkeypatch.setattr(potential_service, "_store", store)
        monkeypatch.setattr(history, "_cached_records", cached_stars)
        monkeypatch.setattr(history, "_store_records", store_stars)
        monkeypatch.setattr(broadcast, "get_targets", get_targets)
        monkeypatch.setattr(broadcast, "participant_ids", participant_ids)
        monkeypatch.setattr(broadcast, "datetime", Clock)
        monkeypatch.setattr(broadcast, "find_achieved", nothing_achieved)
        monkeypatch.setattr(broadcast.daily, "due", lambda now, last: False)
        monkeypatch.setattr(registration.error_log, "record", record)
        broadcast._outages.clear()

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
    assert _buttons(message) == {
        "내 것과 비교": gear_id(Realm.MAIN, 1, "s22", "o1", CAPE),
        "비교하기": LUCK,
        "내 설정": SETTINGS,
    }
    assert message["allowed_mentions"].users is False
    assert [f.filename for f in message["files"]] == ["news-main.png"]
    for step in range(1, 4):
        assert await world.run(now + step * QUARTER) == NOTHING


async def test_a_failed_send_or_a_restart_does_not_repeat_it(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=5))
    world.failing = {9}
    assert await world.run(now) == NOTHING
    world.failing = set()
    broadcast._outages.clear()
    world.cache.clear()
    assert await world.run(now + QUARTER) == NOTHING


async def test_a_late_cube_is_not_missed(world):
    now = await _started(world)
    world.star(1, 21, 22, at=NIGHT + timedelta(minutes=14))
    await world.run(now)
    world.legend(1, at=NIGHT + timedelta(minutes=3))  # 넥슨에 늦게 들어왔다
    sent = await world.run(now + QUARTER)
    assert sent == {9: ["민지 님이 레전드리를 띄웠어요"], 10: []}


async def test_night_is_one_message(world):
    last = NIGHT.replace(hour=0, minute=45) + timedelta(days=1)
    assert await world.run(last) == NOTHING
    for minute, uid in ((50, 1), (55, 2)):
        world.star(uid, 21, 22, at=last.replace(minute=minute))
    world.star(1, 21, 21, "실패(유지)", at=last.replace(hour=3))
    morning = last.replace(hour=8, minute=0)
    assert await world.run(morning) == {9: ["밤사이 소식 2건"], 10: []}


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
        assert len(messages) == int(on.enhance or on.destroy)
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


async def test_an_overtake_is_the_card_and_the_rest_are_lines(world):
    now = await _started(world)
    world.overtake()
    at = NIGHT + timedelta(minutes=5)
    world.star(1, 21, 12, "파괴", at=at, item="파프니르 해머")
    world.star(1, 21, 22, at=at)
    [title] = (await world.run(now))[9]
    assert title == "하늘 님이 민지 님의 경험치를 앞질렀어요"
    [message] = world.sent[9]
    [(_, text)] = news_in(message)
    assert text.splitlines()[-2:] == [
        f"**22성 성공** 민지 님 {CAPE}",
        "**21성 파괴** 민지 님 파프니르 해머",
    ]
    ids = [b.custom_id for b in message["view"].children]
    assert ids == ["mm:compare:level:main", SETTINGS]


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


async def test_both_worlds_are_one_message_with_the_right_character(world):
    chal = Target(None, 2, "예티", "c2", "챌린저스3")
    world.characters[2].append(chal)
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    world.star(2, 19, 20, at=at, who="예티")
    world.star(1, 21, 22, at=at)
    assert (await world.run(now))[9] == [
        STAR,
        "🏆 챌린저스 하늘 님이 20성에 성공했어요",
    ]
    [message] = world.sent[9]
    names = [f.filename for f in message["files"]]
    assert names == ["news-main.png", "news-challengers.png"]
    # 버튼은 맨 앞 소식의 것이다
    [_, _, world_code, *_] = _buttons(message)["내 것과 비교"].split(":")
    assert world_code == "main"
    # 이미 조회한 캐릭터의 그림은 다시 묻지 않는다
    assert (world.nexon.calls["basic", "o1"], world.nexon.calls["basic", "c2"]) == (
        0,
        1,
    )


# ── 내 것과 비교 (#292) ─────────────────────────────────────────────────────


@pytest.mark.parametrize("why", ["부캐", "파괴", "혼자", "순위 소식", "뒤의 소식"])
async def test_news_without_a_gear_to_compare_has_no_button(world, why):
    if why == "부캐":
        world.characters[1].append(Target(None, 1, "부캐", "o9", "스카니아"))
    if why == "혼자":
        world.switches[9].pop(2)
    now = await _started(world)
    at = NIGHT + timedelta(minutes=5)
    if why in ("순위 소식", "뒤의 소식"):
        world.overtake()
    if why == "파괴":
        world.star(1, 21, 0, "파괴", at=at)
    elif why != "순위 소식":
        world.star(1, 21, 22, at=at, who="부캐" if why == "부캐" else None)
    await world.run(now)
    [message] = world.sent[9]
    assert list(_buttons(message)) == ["비교하기", "내 설정"]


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
    [title] = (await world.run(now + QUARTER))[9]
    assert title == "하늘 님이 22성에 성공했어요"
    [(_, text)] = news_in(world.sent[9][-1])
    assert "**22성 성공** 지우 님" in text
    # 키도, 누가 무엇을 했는지도 로그에 없다
    for word in (SECRET, "암호문:", "계정:", *NAMES.values(), CAPE, "캐릭1"):
        assert word not in caplog.text
