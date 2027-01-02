"""진짜 봇을 가짜 세상에 띄운다 (#164): `python -m tests.rehearsal.bot`.

환경 변수는 `world.py` 가 채운다. `.env` 는 읽지 않는다.
"""

from __future__ import annotations

import asyncio
import os
import sys
from datetime import datetime, timedelta

LOCAL = ("127.0.0.1", "localhost", "::1")


def stay_local() -> None:
    """이 프로세스가 이 컴퓨터 밖으로 연결하지 못하게 한다. 되돌리는 길은 없다."""

    def check(event: str, args: tuple) -> None:
        if event == "socket.getaddrinfo":
            host = args[0]
        elif event in ("socket.connect", "socket.sendto"):
            host = args[1][0] if isinstance(args[1], tuple) else "127.0.0.1"
        else:
            return
        host = host.decode() if isinstance(host, bytes) else host
        if host is not None and host not in LOCAL:
            raise ConnectionRefusedError(f"리허설에서는 밖으로 연결하지 않는다: {host}")

    sys.addaudithook(check)


def refuse_railway() -> None:
    """Railway 는 돌리는 모든 컨테이너에 RAILWAY_ 로 시작하는 변수를 넣는다."""
    if any(name.startswith("RAILWAY_") for name in os.environ):
        sys.exit("[리허설 거부] Railway 에서는 돌리지 않는다")


def _after_ready(run):
    """감시가 1초마다 돌면 뜨는 중인 것도 고장으로 알린다. 운영에서는 첫 확인이 1분 뒤다."""

    async def after_ready(bot, health) -> None:
        while not bot.is_ready():
            await asyncio.sleep(0.1)
        await run(bot, health)

    return after_ready


def main() -> None:
    refuse_railway()
    stay_local()
    discord_url = os.environ["REHEARSAL_DISCORD"]
    nexon_url = os.environ["REHEARSAL_NEXON"]

    import yarl
    from discord.gateway import DiscordWebSocket
    from discord.http import Route

    from maple_mate import main as entry
    from maple_mate.api import health
    from maple_mate.compare import data
    from maple_mate.config import Config
    from maple_mate.error_log import watch
    from maple_mate.nexon import client as nexon
    from maple_mate.notification import scheduler

    Route.BASE = f"{discord_url}/api/v10"
    DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(discord_url).with_path("/gateway")
    nexon.BASE_URL = nexon_url
    entry.HTTP_HOST = "127.0.0.1"
    entry.load_or_exit = lambda: Config.from_env(os.environ)

    # 경험치 기록의 예정을 5분 전으로 옮긴다. 언제 돌려도 "꺼진 동안 놓친 잡"이 하나 있다
    due = datetime.now(nexon.KST) - timedelta(minutes=5)
    scheduler.EXP_HOUR, scheduler.EXP_MINUTE = due.hour, due.minute
    if os.environ.get("REHEARSAL_REAL_TIME") != "1":
        watch.EVERY, health.CACHE_SECONDS = 1.0, 0.2
        watch.run = _after_ready(watch.run)
        scheduler.CATCH_UP_FIRST = timedelta(seconds=3)
        scheduler.STOP_WAIT = 2.0
        data.FAILED_FOR = timedelta(seconds=1)
    entry.main()


if __name__ == "__main__":
    main()
