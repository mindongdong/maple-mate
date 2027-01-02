"""서버 퇴장 테스트의 봇 — 디스코드의 답만 정해 주고 신호는 라이브러리에 그대로 넣는다 (#149)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import discord

from maple_mate.bot.core import MapleMateBot

BOT = 900000000000000001
OTHER_BOT = 900000000000000002


def refusal(status: int, code: int | None = None) -> discord.HTTPException:
    """디스코드의 거절. code 가 없으면 본문이 비어 온 것이다."""
    kind = {403: discord.Forbidden, 404: discord.NotFound}.get(
        status, discord.HTTPException if status < 500 else discord.DiscordServerError
    )
    body = "" if code is None else {"code": code, "message": "-"}
    return kind(SimpleNamespace(status=status, reason="-"), body)


UNKNOWN_GUILD = refusal(404, 10004)
MISSING_ACCESS = refusal(403, 50001)
NOT_GONE = {
    "조회됨": None,
    "5xx": refusal(503),
    "코드가 있는 5xx": refusal(500, 10004),
    "시간 초과": TimeoutError(),
    "연결 끊김": OSError(),
    "코드 없는 403": refusal(403),
    "다른 404": refusal(404),
    "토큰 오류": refusal(401, 0),
}


class Bot(MapleMateBot):
    """asked = REST 로 물어본 서버. answer 가 예외면 그 답을, None 이면 서버를 준다."""

    async def start_in(self, *guild_ids: int, down: tuple[int, ...] = ()) -> None:
        """READY 를 받은 것처럼 서버를 채운다. down = 장애 중인 서버."""
        await self._async_setup_hook()
        self.asked: list[int] = []
        self.answer: Exception | None = UNKNOWN_GUILD
        self.meanwhile = lambda: None  # 디스코드가 답하는 사이에 생긴 일
        self.http.get_guild = self._get_guild
        for guild_id in (*guild_ids, *down):
            self.invite(guild_id, unavailable=guild_id in down)
        self._ready.set()

    async def _get_guild(self, guild_id: int, *, with_counts: bool = True) -> dict:
        self.asked.append(guild_id)
        self.meanwhile()
        if self.answer is not None:
            raise self.answer
        return {"id": str(guild_id), "name": "서버"}

    def invite(self, guild_id: int, *, unavailable: bool = False) -> None:
        """서버가 캐시에 들어온다."""
        self._connection._add_guild_from_data(
            {"id": str(guild_id), "unavailable": unavailable}
        )

    async def gateway_delete(self, guild_id: int, **data) -> None:
        """GUILD_DELETE 를 라이브러리에 넣고 봇의 처리가 끝나기를 기다린다."""
        before = asyncio.all_tasks()
        self._connection.parse_guild_delete({"id": str(guild_id), **data})
        for task in asyncio.all_tasks() - before:
            await task


def make_bot(session_factory, bot_id: int = BOT) -> Bot:
    config = SimpleNamespace(cs=None, luck_backfill=False)
    deps = SimpleNamespace(session_factory=session_factory, config=config)
    bot = Bot(deps=deps, dev_guild_id=None)
    bot._connection.user = SimpleNamespace(id=bot_id)
    return bot
