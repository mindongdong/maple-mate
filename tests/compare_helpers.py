"""`/비교` 테스트가 함께 쓰는 가짜 서버, 가짜 넥슨, 가짜 디스코드 클릭 (#112)."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from datetime import time as clock
from types import SimpleNamespace

import discord
import httpx
import pytest
from cryptography.fernet import Fernet

from maple_mate.compare import (
    brag,
    commands,
    data,
    gate,
    limits,
    luck_fill,
    luck_wait,
    people,
    solo,
)
from maple_mate.error_log import service as error_log
from maple_mate.history import luck
from maple_mate.history import service as history_service
from maple_mate.history.service import HistoryTarget
from maple_mate.leaderboard import service as exp
from maple_mate.metrics import service as metrics
from maple_mate.news import service as news
from maple_mate.nexon.client import KST, NexonClient
from maple_mate.notification import service as notification
from maple_mate.registration.key_state import KeyState
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target
from maple_mate.scheduler import service as reminders
from maple_mate.security.crypto import KeyCipher
from maple_mate.settings import notices

from .card_helpers import PICTURE
from .test_combat_power import _GUILD, _item, _materials, _with_power

GUILD_ID = 1
CHANNEL_ID = 500
IMAGE_HOST = "open.api.nexon.com"
_ERRORS = {
    "OPENAPI00001": 500,
    "OPENAPI00003": 400,
    "OPENAPI00004": 400,
    "OPENAPI00005": 400,
    "OPENAPI00009": 400,
    "OPENAPI00010": 503,
    "OPENAPI00011": 503,
}


class FakeNexon:
    """진짜 `NexonClient` 뒤에 서는 가짜 서버. calls = ocid 마다 부른 수(그림은 pictures, 이력은 history)."""

    def __init__(self) -> None:
        self.level: dict[str, float] = {}  # ocid → 레벨 + 경험치
        self.power: dict[str, int] = {}
        self.fail: dict[str, str] = {}  # ocid, 개인 키, 이력의 종류 → 넥슨 오류 코드
        self.worn: dict[str, list[dict]] = {}  # ocid → 아이템 비교가 받을 장비
        self.gear: dict[str, dict] = {}  # ocid → 장비 응답 통째로
        self.world: dict[str, str] = {}  # ocid → 월드. 없으면 스카니아
        self.born: dict[str, str] = {}  # ocid → 캐릭터 생성일
        self.latency = 0.0
        self.picture_latency = 0.0
        self.calls: Counter[str] = Counter()
        self.pictures = 0
        self.running = self.peak = 0
        # 이력은 개인 키마다 다르다
        self.records: dict[tuple[str, str], list[dict]] = {}  # (키, 종류) → 기록
        self.history: list[tuple[str, str, str]] = []  # 부른 (키, 종류, 날짜)

    def client(self, *, throttle: float = 0.0, personal: float = 0.0) -> NexonClient:
        return NexonClient(
            "app_key",
            throttle=throttle,
            personal_throttle=personal,
            retry_wait=0.0,
            transport=httpx.MockTransport(self._answer),
        )

    @property
    def total(self) -> int:
        return self.calls.total()

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/static/"):
            self.pictures += 1
            await asyncio.sleep(self.picture_latency)
            return httpx.Response(
                200, content=PICTURE, headers={"content-type": "image/png"}
            )
        if "/history/" in path:
            return await self._history(request)
        ocid = request.url.params.get("ocid", "guild")
        self.calls[ocid] += 1
        self.running += 1
        self.peak = max(self.peak, self.running)
        try:
            await asyncio.sleep(self.latency)
        finally:
            self.running -= 1
        if code := self.fail.get(ocid):
            error = {"error": {"name": code, "message": "x"}}
            return httpx.Response(_ERRORS[code], json=error)
        body = self._body(path, ocid)
        if path.endswith("/guild/id"):
            body = {"oguild_id": f"id-{request.url.params['guild_name']}"}
        return httpx.Response(200, json=body)

    async def _history(self, request: httpx.Request) -> httpx.Response:
        """그날의 기록만 준다. 앱 키로 부르면 오류다."""
        key, kind = request.headers["x-nxopen-api-key"], request.url.path.split("/")[-1]
        day = request.url.params["date"]
        self.history.append((key, kind, day))
        await asyncio.sleep(self.latency)
        code = (
            "OPENAPI00005"
            if key == "app_key"
            else self.fail.get(key) or self.fail.get(kind)
        )
        if code:
            error = {"error": {"name": code, "message": f"bad {key}"}}
            return httpx.Response(_ERRORS[code], json=error)
        found = [
            r for r in self.records.get((key, kind), []) if day in r["date_create"]
        ]
        return httpx.Response(200, json={f"{kind}_history": found, "next_cursor": None})

    def _body(self, path: str, ocid: str) -> dict:
        # 프리셋이 하나뿐이라 계산값이 전투력과 같다. 공격력은 점검을 통과하는 비율에 맞춘다.
        power = self.power.get(ocid, 0)
        worn = [_item("모자", attack_power=round(power / 61.56))]
        gear = {"preset_no": 1, "item_equipment": worn, "item_equipment_preset_1": worn}
        m = _with_power(_materials(equipment=gear), power)
        level = self.level.get(ocid, 280.0)
        name = path.removeprefix("/maplestory/v1/")
        return {
            "character/basic": {
                "date": None,
                "character_class": "히어로",
                "character_level": int(level),
                "character_exp_rate": f"{level % 1 * 100:.2f}",
                "world_name": self.world.get(ocid, "스카니아"),
                "character_guild_name": f"길드{ocid}",
                "character_image": f"https://{IMAGE_HOST}/static/{ocid}?w=1",
                "character_date_create": self.born.get(ocid, "2015-04-23T00:00+09:00"),
                "access_flag": "true",
            },
            "character/stat": m.stat,
            "character/item-equipment": (
                {"item_equipment": self.worn[ocid]}
                if ocid in self.worn
                else self.gear.get(ocid, m.equipment)
            ),
            "character/set-effect": m.set_effect,
            "character/hyper-stat": m.hyper_stat,
            "character/ability": m.ability,
            "character/hexamatrix-stat": m.hexa_stat,
            "character/symbol-equipment": m.symbol,
            "character/pet-equipment": m.pet,
            "character/skill": m.skill,
            "user/union-raider": m.raider,
            "user/union-artifact": m.artifact,
            "user/union-champion": m.champion,
            "guild/id": {},
            "guild/basic": _GUILD | {"guild_noblesse_skill": []},
        }[name]


class _Guild:
    """가짜 `discord.Guild`."""

    def __init__(self, server: Server) -> None:
        self._server = server
        self.id, self.chunked = GUILD_ID, True

    @property
    def members(self) -> list[SimpleNamespace]:
        bots = self._server.bots
        return [
            SimpleNamespace(id=uid, display_name=name, bot=uid in bots)
            for uid, name in self._server.members.items()
        ]

    def get_member(self, uid: int) -> SimpleNamespace | None:
        return next((m for m in self.members if m.id == uid), None)


class Server:
    """한 디스코드 서버. 참여자는 `join` 으로 넣는다. 전투력은 사람마다 다르다."""

    def __init__(self, nexon: FakeNexon) -> None:
        self.nexon = nexon
        self.client = nexon.client()
        self.cipher = KeyCipher(Fernet.generate_key())
        self.deps = SimpleNamespace(
            nexon=self.client,
            session_factory=None,
            combat_power_cache={},
            cipher=self.cipher,
            config=SimpleNamespace(
                compare_warm=True,
                luck_backfill=True,
                cs=None,
                game_achievements=True,
                card_motion=True,
                share_links="0",
            ),
            share_storage=None,
        )
        self.asked: list[int] = []  # 개인 키를 읽은 유저
        self.errors: list[dict] = []  # error_log 에 남은 줄
        self.targets: dict[Realm, list[Target]] = {realm: [] for realm in Realm}
        self.members: dict[
            int, str
        ] = {}  # 서버에 있는 사람. 참여하지 않은 사람은 직접 넣는다
        self.bots: set[int] = set()  # members 가운데 봇
        self.has_key: set[int] = set()
        self.dead_key: set[int] = set()  # 넥슨이 키를 거절한 유저. has_key 에는 없다
        self.luck_off: set[int] = set()  # 강화 운을 끈 유저
        self.unfilled: set[int] = set()  # 지난 강화 기록을 아직 받지 않은 유저
        # (계정, 날짜) → (받은 시각, 기록). 이 테스트에서 받은 것
        self.stored: dict[tuple[str, date], tuple[datetime, list[dict]]] = {}
        self.reads = 0  # 강화 기록을 DB 에서 읽은 수
        self.outsiders: dict[int, tuple[Realm, Target]] = {}  # 참여 전 유저의 대표
        self.merge_notices: list[list[str]] = []  # 키 통합 안내를 부른 때까지의 답
        self.counted: Counter[str] = Counter()  # 사용 지표(#133)
        self.closed = False  # 소식 채널에 글을 쓸 수 없어 멈췄는지
        self.private = False  # 참여자만 보던 소식이라 멈췄는지
        self.unset = False  # 참여자가 있는데 소식 채널을 고른 적이 없는지
        self.dm_stopped: set[int] = set()  # DM 이 막혀 알림이 멈춘 유저
        self.alerts: dict[int, bool] = {}  # 스케줄러 알림을 저장한 유저 → 켰는지
        self.weekly: float | None = None  # 7일 전 진행도
        # (유저, ocid) → 매일 10시 잡이 적어 둔 진행도
        self.records: dict[tuple[int, str], dict[date, float]] = {}
        self.guild = _Guild(self)

    def join(
        self, user_id: int, power: int, level: float = 280.0, world: Realm = Realm.MAIN
    ) -> str:
        ocid = f"o{user_id}{'c' if world is Realm.CHALLENGERS else ''}"
        self.targets[world].append(
            Target(GUILD_ID, user_id, f"캐릭{user_id}", ocid, world.value)
        )
        self.members[user_id] = f"별명{user_id}"
        self.has_key.add(user_id)
        self.nexon.power[ocid], self.nexon.level[ocid] = power, level
        return ocid

    def strengthen(self, user_id: int, *records: dict, kind: str = "starforce") -> None:
        """이 유저의 개인 키로 보이는 이력."""
        self.nexon.records[personal_key(user_id), kind] = list(records)

    def fill(self, count: int) -> None:
        """1번이 전투력과 레벨 모두 1위, 뒤로 갈수록 낮은 count 명."""
        for uid in range(1, count + 1):
            self.join(uid, 100_000_000 * (count + 1 - uid), 290 - uid * 0.35)


def personal_key(user_id: int) -> str:
    return f"live_secret_{user_id}"


def attempt(
    before: int,
    after: int,
    *,
    item: str = "앱솔랩스 헬름",
    day: str | None = None,
    result: str = "성공",
) -> dict:
    """스타포스 강화 한 번. day 를 비우면 오늘이다."""
    day = day or datetime.now(KST).date().isoformat()
    return {
        "character_name": "캐릭",
        "before_starforce_count": before,
        "after_starforce_count": after,
        "item_upgrade_result": result,
        "target_item": item,
        "date_create": f"{day}T00:00:00+09:00",
    }


# 운이 좋은 사람의 강화 서른 번. 순위에 서는 가장 적은 횟수다. 장비 여섯 개를 한 번에 올렸다.
LUCKY = [attempt(star, star + 1) for _ in range(6) for star in range(15, 20)]


def remember_powers(server: Server) -> None:
    """모두의 전투력을 1번 프리셋으로 계산해 두었다. 없으면 장비가 지금 낀 것이라는 글이 붙는다."""
    now = datetime.now(KST)
    for target in (t for targets in server.targets.values() for t in targets):
        value = server.nexon.power[target.ocid]
        power = data.Power(value, None, None, preset=1, preset_at=now)
        data._values["power", target.ocid] = data.Got(power, now)


def _fake_history(server: Server, monkeypatch) -> None:
    """이력이 쓰는 DB. 날짜마다 받아 둔 기록은 메모리에 둔다.

    지난 날짜는 미리 받아 두었다. `server.unfilled` 에 있는 유저는 아직이다.
    """
    stored = server.stored

    async def get_history_targets(session_factory, guild_id, user_ids=None):
        server.asked += user_ids
        joined = {t.discord_user_id for ts in server.targets.values() for t in ts}
        return [
            HistoryTarget(
                guild_id,
                uid,
                f"캐릭{uid}",
                "anchor",
                server.cipher.encrypt(personal_key(uid)),
            )
            for uid in user_ids
            if uid in joined & server.has_key
        ]

    async def rows(session_factory, account, dates, *columns):
        server.reads += 1
        keys = {server.cipher.account_key(personal_key(u)): u for u in server.members}
        user = keys.get(account)
        filled = {}
        if user is not None and user not in server.unfilled:
            records = server.nexon.records.get((personal_key(user), "starforce"), [])
            for day in dates:
                if day < datetime.now(KST).date():  # 그 다음 날 낮에 받았다
                    at = datetime.combine(day + timedelta(days=1), clock(12), KST)
                    that = [r for r in records if day.isoformat() in r["date_create"]]
                    filled[day] = at, that
        found = filled | {d: one for (who, d), one in stored.items() if who == account}
        return [
            (day, at, {"starforce": page})[: 2 + len(columns)]
            for day, (at, page) in found.items()
            if min(dates) <= day <= max(dates)
        ]

    async def calls_since(deps, target, dates, since):
        account = history_service.account_of(deps, target)
        found = await rows(None, account, dates)
        return sum(at >= since for day, at in found)

    async def write(session_factory, account, day, records, now, target):
        stored[account, day] = now, records
        return True

    async def users_targets(session_factory, user_ids):
        asked = len(server.asked)
        found = await get_history_targets(session_factory, None, user_ids)
        del server.asked[asked:]
        return found

    async def luck_on(session_factory, user_id, api_key_encrypted):
        return user_id in server.has_key - server.luck_off

    async def learned(session_factory):
        return {}

    async def learn(session_factory, levels):
        pass

    async def record(session_factory, **row):
        server.errors.append(row)

    monkeypatch.setattr(data, "get_history_targets", get_history_targets)
    monkeypatch.setattr(history_service, "_rows", rows)
    monkeypatch.setattr(history_service, "_store_records", write)
    monkeypatch.setattr(luck, "calls_since", calls_since)

    async def ready_keys(session_factory, user_ids):
        return {
            uid: server.cipher.encrypt(personal_key(uid))
            for uid in user_ids
            if uid in server.has_key
        }

    async def count_stored_days(session_factory, accounts, dates):
        found = {account: await rows(None, account, dates) for account in accounts}
        return {account: len(days) for account, days in found.items()}

    # `progress` 가 읽는 두 조회. 진짜 조회는 `tests/db/test_history_store.py` 가 본다
    monkeypatch.setattr(people, "ready_keys", ready_keys)
    monkeypatch.setattr(luck_fill, "count_stored_days", count_stored_days)
    monkeypatch.setattr(luck_fill, "get_users_history_targets", users_targets)
    monkeypatch.setattr(luck_fill, "_turn", asyncio.Semaphore(5))
    monkeypatch.setattr(luck_fill, "_AGAIN", ())
    for kept in (
        luck_fill._tasks,
        luck_fill._paused,
        luck_fill._short,
        luck._failures,
        luck.asking,
    ):
        kept.clear()
    monkeypatch.setattr(people, "luck_on", luck_on)
    monkeypatch.setattr(luck, "_turn", asyncio.Semaphore(2))  # 이벤트 루프에 묶인다
    monkeypatch.setattr(luck, "load_learned_levels", learned)
    monkeypatch.setattr(luck, "learn_equipment_levels", learn)
    monkeypatch.setattr(error_log, "record", record)


def forget_limits() -> None:
    """누른 수를 처음부터 센다."""
    limits._cooldowns.clear()
    for cooldown in (*limits._ACTIONS, *limits._ITEM_ACTIONS, *limits._POSTS):
        cooldown._buckets.clear()


@pytest.fixture
async def server(monkeypatch):
    nexon = FakeNexon()
    server = Server(nexon)
    data._values.clear()
    data._failed.clear()
    data._locks.clear()  # 앞 테스트의 이벤트 루프에 묶인 잠금이 남는다
    forget_limits()
    limits._busy.clear()
    solo._invited.clear()
    brag._posted.clear()
    notices._told.clear()
    metrics._followed.clear()

    async def participants(session_factory, guild_id):
        return {world: list(targets) for world, targets in server.targets.items()}

    async def luck_off(session_factory, guild_id):
        return server.luck_off

    async def standing(session_factory, guild_id, user_id):
        if user_id not in server.has_key:
            return people.Standing.NO_KEY
        joined = any(
            t.discord_user_id == user_id for ts in server.targets.values() for t in ts
        )
        return people.Standing.READY if joined else people.Standing.NOT_JOINED

    async def key_state(session_factory, user_id):
        if user_id in server.dead_key:
            return KeyState.INVALID
        return KeyState.READY if user_id in server.has_key else KeyState.NONE

    async def show_merge_notice(deps, interaction):
        server.merge_notices.append(interaction.steps)

    async def count(session_factory, item, n=1):
        server.counted[item.value] += n

    async def is_stopped(session_factory, guild_id):
        return server.closed and guild_id == GUILD_ID

    async def needs_channel(session_factory, guild_id):
        return server.private and guild_id == GUILD_ID

    async def channel_unset(session_factory, guild_id):
        return server.unset and guild_id == GUILD_ID

    async def get_subscription(session_factory, user_id):
        on = server.alerts.get(user_id)
        return None if on is None else SimpleNamespace(enabled=on)

    async def dm_stopped(session_factory, user_id):
        return user_id in server.dm_stopped

    async def my_character(session_factory, user_id):
        return server.outsiders.get(user_id)

    async def progress_on(session_factory, target, day):
        return server.weekly

    async def history_of(session_factory, whose, dates):
        return {
            key: [(day, server.records.get(key, {}).get(day)) for day in dates]
            for key in whose
        }

    monkeypatch.setattr(exp, "history_of", history_of)
    monkeypatch.setattr(people, "participants", participants)
    monkeypatch.setattr(people, "luck_off", luck_off)
    monkeypatch.setattr(people, "standing", standing)
    monkeypatch.setattr(gate, "key_state", key_state)
    monkeypatch.setattr(commands, "show_merge_notice", show_merge_notice)
    monkeypatch.setattr(metrics, "count", count)
    monkeypatch.setattr(news, "is_stopped", is_stopped)
    monkeypatch.setattr(news, "needs_channel", needs_channel)
    monkeypatch.setattr(news, "channel_unset", channel_unset)
    monkeypatch.setattr(reminders, "get_subscription", get_subscription)
    monkeypatch.setattr(notification, "dm_stopped", dm_stopped)
    monkeypatch.setattr(people, "my_character", my_character)
    monkeypatch.setattr(people, "progress_on", progress_on)
    _fake_history(server, monkeypatch)
    yield server
    await luck_wait.stop()
    for task in luck_fill._tasks.values():  # 화면이 뒤에서 시작한 것
        task.cancel()
    await server.client.aclose()


# ── 디스코드 ────────────────────────────────────────────────────────────────

_CLOCK = 1_000_000.0  # 0 은 Cooldown 이 지금 시각으로 바꿔 쓴다


class Click:
    """가짜 Interaction. log 에 디스코드로 나간 일을 차례대로 (이름, 인자) 로 남긴다."""

    def __init__(
        self,
        server: Server,
        user_id: int,
        custom_id: str | None = None,
        *,
        opened_by: int | None = None,
        ephemeral: bool = False,
        message_id: int = 77,
        at: float = 0.0,
        channel_id: int = CHANNEL_ID,
        manager: bool = False,
        posted: float = 1.0,
        writes: bool = True,
        waited: float = 0.0,
    ) -> None:
        """posted = 누른 메시지가 올라온 지 몇 분 지났는지, writes = 이 채널에 글을 쓸 수 있는지, waited = 누른 지 몇 초 지났는지."""
        self.log: list[tuple[str, dict]] = []
        self.times: list[float] = []
        self.guild, self.guild_id = server.guild, GUILD_ID
        self.channel_id = channel_id
        self.channel = None  # 스레드가 아닌 채널
        self.extras: dict = {}
        self.permissions = discord.Permissions(
            manage_guild=manager, send_messages=writes
        )
        self.user = SimpleNamespace(
            id=user_id, display_name=server.members.get(user_id, f"별명{user_id}")
        )
        self.client = SimpleNamespace(deps=server.deps)
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
        self.expires_at = datetime.now(timezone.utc) + timedelta(seconds=900 - waited)
        self.data = {"custom_id": custom_id} if custom_id else {"name": "비교"}
        self.type = (
            discord.InteractionType.component
            if custom_id
            else discord.InteractionType.application_command
        )
        self.message = None
        if custom_id:
            opener = SimpleNamespace(user=SimpleNamespace(id=opened_by))
            self.message = SimpleNamespace(
                id=message_id,
                flags=SimpleNamespace(ephemeral=ephemeral),
                interaction_metadata=opener if opened_by else None,
                created_at=datetime.now(timezone.utc) - timedelta(minutes=posted),
            )
        self.response = SimpleNamespace(
            send_message=self._record("send"), defer=self._record("defer")
        )
        # 보내거나 고친 메시지. 뒤에 `edit` 로 고치면 log 에 `again` 으로 남는다
        self.sent = SimpleNamespace(
            id=message_id if ephemeral else id(self), edit=self._record("again")
        )
        self.followup = SimpleNamespace(send=self._record("followup"))
        self.edit_original_response = self._record("edit")
        self.delete_original_response = self._record("delete")

    def _record(self, name: str):
        async def call(**kwargs) -> SimpleNamespace:
            self.log.append((name, kwargs))
            self.times.append(time.monotonic())
            return self.sent

        return call

    @property
    def steps(self) -> list[str]:
        return [name for name, _ in self.log]

    @property
    def result(self) -> dict:
        """마지막으로 내용을 보낸 호출의 인자."""
        return [kwargs for name, kwargs in self.log if "embed" in kwargs][-1]


def labels(message: dict, row: int | None = None) -> list[str]:
    buttons = message["view"].children
    return [b.label for b in buttons if row is None or b.row == row]


def custom_ids(message: dict) -> dict[str, str]:
    """선택 메뉴의 이름은 `메뉴` 다."""
    return {getattr(b, "label", "메뉴"): b.custom_id for b in message["view"].children}


def files(message: dict) -> list[discord.File]:
    return message.get("files") or message.get("attachments") or []


def _thread(locked: bool = False) -> discord.Thread:
    thread = object.__new__(discord.Thread)
    thread.locked = locked
    return thread


# 이름 → (누른 스레드, 누른 사람의 권한, 채널에 글을 올릴 수 있는지)
WRITERS = {
    "채널": (None, {"send_messages": True}, True),
    "읽기 채널": (None, {"send_messages_in_threads": True}, False),
    "스레드": (_thread(), {"send_messages_in_threads": True}, True),
    "읽기 스레드": (_thread(), {"send_messages": True}, False),
    "잠긴 스레드": (_thread(True), {"send_messages_in_threads": True}, False),
    "스레드 관리자": (
        _thread(True),
        {"send_messages_in_threads": True, "manage_threads": True},
        True,
    ),
}
