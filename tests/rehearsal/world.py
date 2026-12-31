"""가짜 디스코드와 넥슨, 봇과 DB 사이의 통로 (#164). 모두 127.0.0.1 에만 연다.

디스코드는 봇이 뜨고, 명령에 답하고, 채널에 올리는 데 쓰는 만큼만 흉내 낸다. 디스코드가 그린 모습은 보지 않는다.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx
from aiohttp import WSMsgType, web

from ..db.test_permissions import Nexon
from ..permission_table import CHANNEL, FRIEND, GUILD, ME

APP, BOT, OPS_CHANNEL = 900, 901, 902
APP_KEY, WRONG_KEY = "app_key", "wrong_app_key"
HOOK = "/hook/secret-token"
_ALL = str((1 << 50) - 1)
_NOW = "2026-12-29T00:00:00+00:00"
_EPHEMERAL = 64  # 메시지 flags 의 `본인만 보기`


@dataclass
class Post:
    """채널이나 DM 에 올라간 글."""

    at: float
    channel: int | str  # 웹후크는 "watch"
    body: dict

    @property
    def text(self) -> str:
        embeds = self.body.get("embeds") or []
        lines = [self.body.get("content")] + [e.get("description") for e in embeds]
        return "\n".join(line for line in lines if line)

    @property
    def buttons(self) -> list[str]:
        rows = self.body.get("components") or []
        return [b["label"] for row in rows for b in row["components"] if "label" in b]


@dataclass
class Asked:
    """`/비교` 한 번과 그 답."""

    public: list[Post] = field(default_factory=list)
    private: Post | None = None  # 본인만 보는 메시지의 지금 모습
    notes: list[Post] = field(default_factory=list)  # 그 뒤에 본인에게만 더 온 안내
    closed: bool = False  # 본인만 보는 메시지를 지웠는지

    @property
    def done(self) -> bool:
        return self.closed or bool(self.private and self.private.buttons)


class Pipe:
    """봇과 DB 사이의 통로. DB 서버는 그대로 두고 통로만 끊는다."""

    def __init__(self, host: str, port: int) -> None:
        self._to = host, port
        self._server: asyncio.Server | None = None
        self._open: dict[asyncio.StreamWriter, asyncio.Event] = {}  # 연결 → 흐르는지
        self._frozen = False
        self.port = 0

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", self.port)
        self.port = self._server.sockets[0].getsockname()[1]

    def cut(self) -> None:
        """DB 서버가 꺼진 것처럼. 연결이 모두 끊기고 새 연결은 거절된다."""
        self._server.close()
        self.drop()

    def drop(self) -> None:
        """지금의 연결만 모두 끊는다."""
        for writer in list(self._open):
            writer.transport.abort()

    def freeze(self) -> None:
        """DB 가 멈춘 것처럼. 연결은 되지만 답이 없다."""
        self._frozen = True
        for flowing in self._open.values():
            flowing.clear()

    def thaw(self, *, old: bool = True) -> None:
        """다시 흐른다. old 가 거짓이면 멈춘 연결은 끝까지 답이 없다. DB 가 다른 곳에서 다시 뜬 것과 같다."""
        self._frozen = False
        if old:
            for flowing in self._open.values():
                flowing.set()

    async def _serve(self, reader, writer) -> None:
        flowing = self._open[writer] = asyncio.Event()
        if not self._frozen:
            flowing.set()
        there = None
        try:
            await flowing.wait()
            back, there = await asyncio.open_connection(*self._to)
            both = _carry(reader, there, flowing), _carry(back, writer, flowing)
            await asyncio.gather(*both)
        except OSError:
            pass
        finally:
            del self._open[writer]
            writer.close()
            if there is not None:
                there.close()


async def _carry(reader, writer, flowing: asyncio.Event) -> None:
    while data := await reader.read(65536):
        await flowing.wait()
        writer.write(data)
        await writer.drain()
    writer.close()


class World:
    def __init__(self, db_host: str, db_port: int) -> None:
        self.nexon = Nexon()
        self.app_key_error: str | None = None  # 앱 키로 부르면 줄 넥슨 오류 코드
        self.posts: list[Post] = []
        self.asked: dict[str, Asked] = {}
        self.nexon_calls: list[tuple[str, int]] = []  # (키, 응답 코드)
        self.nexon_answers = asyncio.Event()  # 내리면 넥슨이 답하지 않고 기다린다
        self.nexon_answers.set()
        self.closed: list[
            int | None
        ] = []  # 봇이 디스코드 연결을 닫은 코드. 끊긴 것은 1006
        self._ids = itertools.count(10_000)
        self._sockets: set[web.WebSocketResponse] = set()
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True)
        self._thread.start()
        self.db: Pipe = self.call(self._make_pipe, db_host, db_port)
        self.call(self._start)

    def call[T](self, work: Callable[..., T], *args) -> T:
        """가짜 세상의 루프에서 실행한다."""

        async def go():
            result = work(*args)
            return await result if asyncio.iscoroutine(result) else result

        return asyncio.run_coroutine_threadsafe(go(), self._loop).result(10)

    def close(self) -> None:
        self.call(self.db.thaw)
        self.call(self.db.cut)
        self.call(self._runner.cleanup)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(5)

    async def _make_pipe(self, host: str, port: int) -> Pipe:
        pipe = Pipe(host, port)
        await pipe.start()
        return pipe

    async def _start(self) -> None:
        app = web.Application()
        app.router.add_get("/gateway", self._gateway)
        app.router.add_route("*", "/api/v10/{path:.*}", self._rest)
        app.router.add_post(HOOK, self._hook)
        app.router.add_get("/{path:.*}", self._nexon)
        self._runner = web.AppRunner(app, shutdown_timeout=1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"

    # ── 넥슨 ────────────────────────────────────────────────────────

    async def _nexon(self, request: web.Request) -> web.Response:
        await self.nexon_answers.wait()
        key = request.headers.get("x-nxopen-api-key", "")
        code = "OPENAPI00005" if key == WRONG_KEY else self.app_key_error
        if code and key in (APP_KEY, WRONG_KEY):
            body = {"error": {"name": code, "message": f"bad {key}"}}
            self.nexon_calls.append((key, 400))
            return _json(body, status=400)
        sent = httpx.Request("GET", str(request.url), headers=dict(request.headers))
        got = await self.nexon._answer(sent)
        self.nexon_calls.append((key, got.status_code))
        kind = got.headers.get("content-type", "application/json")
        return web.Response(body=got.content, status=got.status_code, content_type=kind)

    # ── 디스코드 ────────────────────────────────────────────────────

    async def _hook(self, request: web.Request) -> web.Response:
        self._post("watch", await request.json())
        return web.Response(status=204)

    def _post(self, channel: int | str, body: dict) -> Post:
        post = Post(time.monotonic(), channel, body)
        self.posts.append(post)
        return post

    async def _rest(self, request: web.Request) -> web.Response:
        path, body = request.match_info["path"], {}
        if request.content_type == "multipart/form-data":
            body = json.loads((await request.post())["payload_json"])
        elif request.can_read_body:
            body = await request.json()
        match request.method, path.split("/"):
            case "GET", ["users", "@me"]:
                return _json(_user(BOT) | {"bot": True})
            case "GET", ["oauth2", "applications", "@me"]:
                owner = _user(FRIEND)
                info = {"id": str(APP), "name": "메이트", "icon": None, "owner": owner}
                info |= {"description": "", "bot_public": True, "verify_key": "0"}
                info |= {"bot_require_code_grant": False, "flags": 0}
                return _json(info)
            case "PUT", ["applications", _, "commands"]:
                return _json([self._command(c) for c in body])
            case "GET", ["applications", _, "emojis"]:
                return _json({"items": []})
            case "POST", ["applications", _, "emojis"]:
                made = {"id": str(next(self._ids)), "name": body["name"]}
                made |= {"animated": True, "managed": False, "roles": []}
                made |= {"require_colons": True, "available": True}
                return _json(made)
            case "POST", ["users", "@me", "channels"]:
                user = int(body["recipient_id"])
                dm = {"id": str(user), "type": 1, "recipients": [_user(user)]}
                return _json(dm)
            case "POST", ["channels", channel, "messages"]:
                self._post(int(channel), body)
                return _json(self._message(int(channel), body))
            case "POST", ["interactions", _, token, "callback"]:
                asked = self.asked[token]
                data = body.get("data") or {}
                asked.private = Post(time.monotonic(), CHANNEL, data)
                resource = {"type": body["type"], "message": self._message(CHANNEL, {})}
                interaction = {"id": str(next(self._ids)), "type": 2}
                answer = {"interaction": interaction, "resource": resource}
                return _json(answer)
            case "POST", ["webhooks", _, token]:
                post = Post(time.monotonic(), CHANNEL, body)
                asked = self.asked[token]
                mine = body.get("flags", 0) & _EPHEMERAL
                (asked.notes if mine else asked.public).append(post)
                return _json(self._message(CHANNEL, {}))
            case "PATCH", ["webhooks", _, token, "messages", _]:
                self.asked[token].private = Post(time.monotonic(), CHANNEL, body)
                return _json(self._message(CHANNEL, {}))
            case "DELETE", ["webhooks", _, token, "messages", _]:
                self.asked[token].closed = True
                return web.Response(status=204)
        missing = {"message": f"가짜에 없음: {request.method} {path}", "code": 0}
        return _json(missing, status=404)

    def _command(self, command: dict) -> dict:
        ids = {"id": str(next(self._ids)), "application_id": str(APP), "version": "1"}
        return {"default_member_permissions": None, "description": ""} | command | ids

    def _message(self, channel: int, body: dict) -> dict:
        lists = ("mentions", "mention_roles", "attachments", "embeds", "components")
        return dict.fromkeys(lists, []) | {
            "id": str(next(self._ids)),
            "channel_id": str(channel),
            "author": _user(BOT) | {"bot": True},
            "content": body.get("content") or "",
            "timestamp": _NOW,
            "edited_timestamp": None,
            "tts": False,
            "mention_everyone": False,
            "pinned": False,
            "type": 0,
            "flags": 0,
        }

    async def _gateway(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        self._sockets.add(ws)
        await ws.send_json({"op": 10, "d": {"heartbeat_interval": 41_250}})
        try:
            async for message in ws:
                if message.type is not WSMsgType.TEXT:
                    continue
                asked = json.loads(message.data)
                match asked["op"]:
                    case 1:
                        await ws.send_json({"op": 11, "d": None})
                    case 2:
                        await self._ready(ws)
                    case 8:
                        await self._members(ws, asked["d"])
        finally:
            self._sockets.discard(ws)
            self.closed.append(ws.close_code)
        return ws

    async def _dispatch(self, ws, event: str, data: dict) -> None:
        await ws.send_json({"op": 0, "s": next(self._ids), "t": event, "d": data})

    async def _ready(self, ws) -> None:
        gateway = self.url.replace("http", "ws") + "/gateway"
        ready = {"v": 10, "user": _user(BOT) | {"bot": True}, "session_id": "s"}
        ready |= {"guilds": [{"id": str(GUILD), "unavailable": True}]}
        ready |= {"application": {"id": str(APP), "flags": 0}}
        await self._dispatch(ws, "READY", ready | {"resume_gateway_url": gateway})
        channels = [
            {"id": str(id), "type": 0, "name": name, "position": 0}
            | {"permission_overwrites": [], "nsfw": False, "parent_id": None}
            for id, name in ((CHANNEL, "소식"), (OPS_CHANNEL, "장애"))
        ]
        everyone = {"id": str(GUILD), "name": "@everyone", "permissions": _ALL}
        everyone |= {"position": 0, "color": 0, "hoist": False, "managed": False}
        guild = {"id": str(GUILD), "name": "서버", "owner_id": str(FRIEND)}
        guild |= {"roles": [everyone | {"mentionable": False}], "channels": channels}
        guild |= {"members": [_member(BOT)], "member_count": 3, "large": False}
        guild |= dict.fromkeys(("emojis", "features", "threads", "stickers"), [])
        guild |= {"verification_level": 0, "default_message_notifications": 0}
        guild |= {"explicit_content_filter": 0, "mfa_level": 0, "nsfw_level": 0}
        guild |= {"premium_tier": 0, "preferred_locale": "ko", "afk_timeout": 300}
        await self._dispatch(ws, "GUILD_CREATE", guild)

    async def _members(self, ws, asked: dict) -> None:
        members = [_member(user) for user in (BOT, FRIEND, ME)]
        chunk = {"guild_id": str(GUILD), "members": members, "nonce": asked["nonce"]}
        chunk |= {"chunk_index": 0, "chunk_count": 1, "not_found": []}
        await self._dispatch(ws, "GUILD_MEMBERS_CHUNK", chunk)

    def compare(self, user: int) -> Asked:
        """`/비교` 를 부른다. 답은 돌려준 `Asked` 에 쌓인다."""
        token = f"token-{next(self._ids)}"
        asked = self.asked[token] = Asked()
        data = {"id": "1", "name": "비교", "type": 1}
        event = {"id": str(_snowflake()), "application_id": str(APP), "type": 2}
        event |= {"token": token, "version": 1, "data": data, "locale": "ko"}
        event |= {"guild_id": str(GUILD), "guild_locale": "ko", "entitlements": []}
        event |= {"channel_id": str(CHANNEL), "context": 0, "app_permissions": _ALL}
        event |= {"channel": {"id": str(CHANNEL), "type": 0, "name": "소식"}}
        event |= {"member": _member(user) | {"permissions": _ALL}}
        event |= {"authorizing_integration_owners": {"0": str(GUILD)}}
        event |= {"attachment_size_limit": 10_000_000}
        [ws] = [ws for ws in self._sockets if not ws.closed]
        self.call(self._dispatch, ws, "INTERACTION_CREATE", event)
        return asked


def _json(body: object, status: int = 200) -> web.Response:
    """디스코드는 charset 을 붙이지 않고, discord.py 는 글자 그대로 견준다."""
    data = json.dumps(body).encode()
    return web.Response(body=data, status=status, content_type="application/json")


def _snowflake() -> int:
    """지금 만든 디스코드 ID. 봇이 이걸로 명령의 시각을 안다."""
    return (int(time.time() * 1000) - 1_420_070_400_000) << 22


def _user(user: int) -> dict:
    names = {"username": f"user{user}", "global_name": f"별명{user}"}
    return {"id": str(user), "discriminator": "0", "avatar": None} | names


def _member(user: int) -> dict:
    kept = {"roles": [], "joined_at": _NOW, "deaf": False, "mute": False, "flags": 0}
    return {"user": _user(user), "nick": None} | kept
