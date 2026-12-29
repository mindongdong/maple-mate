"""`/비교` 테스트가 함께 쓰는 가짜 서버, 가짜 넥슨, 가짜 디스코드 클릭 (#112)."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import httpx
import pytest

from maple_mate.compare import data, limits, people, solo
from maple_mate.nexon.client import NexonClient
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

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
}


class FakeNexon:
    """진짜 `NexonClient` 뒤에 서는 가짜 서버. calls = ocid 마다 부른 수(그림은 pictures)."""

    def __init__(self) -> None:
        self.level: dict[str, float] = {}  # ocid → 레벨 + 경험치
        self.power: dict[str, int] = {}
        self.fail: dict[str, str] = {}  # ocid → 넥슨 오류 코드
        self.worn: dict[str, list[dict]] = {}  # ocid → 아이템 비교가 받을 장비
        self.latency = 0.0
        self.picture_latency = 0.0
        self.calls: Counter[str] = Counter()
        self.pictures = 0
        self.running = self.peak = 0

    def client(self, *, throttle: float = 0.0) -> NexonClient:
        return NexonClient(
            "app_key",
            throttle=throttle,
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
                "world_name": "스카니아",
                "character_guild_name": f"길드{ocid}",
                "character_image": f"https://{IMAGE_HOST}/static/{ocid}?w=1",
                "access_flag": "true",
            },
            "character/stat": m.stat,
            "character/item-equipment": (
                {"item_equipment": self.worn[ocid]} if self.worn else m.equipment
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


class Server:
    """한 디스코드 서버. 참여자는 `join` 으로 넣는다. 전투력은 사람마다 다르다."""

    def __init__(self, nexon: FakeNexon) -> None:
        self.nexon = nexon
        self.client = nexon.client()
        self.deps = SimpleNamespace(
            nexon=self.client, session_factory=None, combat_power_cache={}
        )
        self.targets: dict[Realm, list[Target]] = {realm: [] for realm in Realm}
        self.members: dict[int, str] = {}
        self.has_key: set[int] = set()
        self.weekly: float | None = None  # 7일 전 진행도
        self.guild = SimpleNamespace(
            id=GUILD_ID,
            chunked=True,
            get_member=lambda uid: (
                SimpleNamespace(display_name=self.members[uid])
                if uid in self.members
                else None
            ),
        )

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

    def fill(self, count: int) -> None:
        """1번이 전투력과 레벨 모두 1위, 뒤로 갈수록 낮은 count 명."""
        for uid in range(1, count + 1):
            self.join(uid, 100_000_000 * (count + 1 - uid), 290 - uid * 0.35)


@pytest.fixture
async def server(monkeypatch):
    nexon = FakeNexon()
    server = Server(nexon)
    data._values.clear()
    data._failed.clear()
    limits._cooldowns.clear()
    limits._busy.clear()
    solo._invited.clear()

    async def participants(session_factory, guild_id):
        return {world: list(targets) for world, targets in server.targets.items()}

    async def standing(session_factory, guild_id, user_id):
        if user_id not in server.has_key:
            return people.Standing.NO_KEY
        joined = any(
            t.discord_user_id == user_id for ts in server.targets.values() for t in ts
        )
        return people.Standing.READY if joined else people.Standing.NOT_JOINED

    async def progress_on(session_factory, target, day):
        return server.weekly

    monkeypatch.setattr(people, "participants", participants)
    monkeypatch.setattr(people, "standing", standing)
    monkeypatch.setattr(people, "progress_on", progress_on)
    yield server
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
    ) -> None:
        self.log: list[tuple[str, dict]] = []
        self.times: list[float] = []
        self.guild, self.guild_id = server.guild, GUILD_ID
        self.channel_id = channel_id
        self.extras: dict = {}
        self.user = SimpleNamespace(
            id=user_id, display_name=server.members.get(user_id, f"별명{user_id}")
        )
        self.client = SimpleNamespace(deps=server.deps)
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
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
            )
        self.response = SimpleNamespace(
            send_message=self._record("send"), defer=self._record("defer")
        )
        self.followup = SimpleNamespace(send=self._record("followup"))
        self.edit_original_response = self._record("edit")
        self.delete_original_response = self._record("delete")

    def _record(self, name: str):
        async def call(**kwargs) -> None:
            self.log.append((name, kwargs))
            self.times.append(time.monotonic())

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
    return {b.label: b.custom_id for b in message["view"].children}


def files(message: dict) -> list[discord.File]:
    return message.get("files") or message.get("attachments") or []
