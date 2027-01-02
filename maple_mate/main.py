"""Composition root + 단일 asyncio 진입점 (빌드 단위 #1).

.env fail-fast 로딩 → 엔진/세션·넥슨·암호화를 `Deps` 로 조립 → discord 봇 + FastAPI(uvicorn)를
한 이벤트 루프에서 동시 기동. 실행: `uv run python -m maple_mate`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys

import uvicorn
from uvicorn.protocols.http.h11_impl import H11Protocol

from . import switches
from .api.core import create_app
from .bot.core import MapleMateBot
from .compare import luck_fill, luck_wait
from .config import Config, load_or_exit
from .database.core import make_engine, make_session_factory
from .dependencies import Deps
from .error_log import watch
from .nexon.client import NexonClient
from .notification.scheduler import finish_jobs
from .security.crypto import KeyCipher
from .share.storage import Storage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
# 요청마다 찍는 줄에 주소가 통째로 남는다. 캐릭터 이름과 식별자, 공유 링크의 코드가 들어 있다.
logging.getLogger("httpx").setLevel(logging.WARNING)
# 잡이 돌 때마다 두 줄을 찍는다. 일정의 잡은 매분 돈다(#413). 실패는 그대로 남는다
logging.getLogger("apscheduler.executors").setLevel(logging.WARNING)
log = logging.getLogger("maple_mate")

HTTP_HOST = "0.0.0.0"
# 운영(Railway 등)은 $PORT 를 주입한다. 없으면 로컬 기본 8080.
HTTP_PORT = int(os.environ.get("PORT", "8080"))

# 평소의 요청은 헬스 체크와 운영자 호출뿐이다. Railway 입구도 머리글을 32KB까지만 받는다.
MAX_HEADER_BYTES = 32 * 1024
KEEP_ALIVE_S = 5  # 답한 뒤 다음 요청을 기다리는 시간
REQUEST_WAIT_S = 30  # 연결하거나 답한 뒤 다음 요청의 머리글이 끝나기를 기다리는 시간
MIN_TOKEN_LENGTH = 32


def build_deps(config: Config) -> tuple[Deps, object]:
    """Config → Deps + engine(정리용). 봇/HTTP 가 공유할 의존성 컨테이너 구성."""
    engine = make_engine(config.database_url)
    session_factory = make_session_factory(engine)
    nexon = NexonClient(config.nexon_app_key, throttle=config.nexon_throttle)
    cipher = KeyCipher(config.fernet_master_key)
    deps = Deps(
        config=config,
        session_factory=session_factory,
        nexon=nexon,
        cipher=cipher,
        share_storage=Storage(config.share_bucket) if config.share_bucket else None,
    )
    return deps, engine


class _Http(H11Protocol):
    """머리글을 끝내지 않는 연결을 끊는다. uvicorn 은 답한 뒤 아무 글자도 오지 않을 때만 끊는다."""

    _request_wait: asyncio.TimerHandle | None = None

    def connection_made(self, transport: asyncio.Transport) -> None:
        super().connection_made(transport)
        self._wait_for_request()

    def on_response_complete(self) -> None:
        super().on_response_complete()
        self._wait_for_request()

    def connection_lost(self, exc: Exception | None) -> None:
        super().connection_lost(exc)
        # 남겨 두면 타이머가 끊긴 연결의 메모리를 붙든다
        self._stop_waiting()

    def _wait_for_request(self) -> None:
        self._stop_waiting()
        if not self.transport.is_closing():
            self._request_wait = self.loop.call_later(
                REQUEST_WAIT_S, self._close_if_no_request
            )

    def _stop_waiting(self) -> None:
        if self._request_wait is not None:
            self._request_wait.cancel()
            self._request_wait = None

    def _close_if_no_request(self) -> None:
        if self.cycle is None or self.cycle.response_complete:
            self.transport.close()


def make_server(app, port: int) -> uvicorn.Server:
    return uvicorn.Server(
        uvicorn.Config(
            app,
            host=HTTP_HOST,
            port=port,
            log_level="info",
            loop="asyncio",
            http=_Http,
            ws="none",  # 웹소켓 경로가 없다. 켜 두면 위의 기다리는 시간을 지나친다
            proxy_headers=False,  # 접속 주소를 머리글로 바꾸지 않는다 (security/auth.py)
            h11_max_incomplete_event_size=MAX_HEADER_BYTES,
            timeout_keep_alive=KEEP_ALIVE_S,
            server_header=False,
        )
    )


def warn_short_token(config: Config) -> None:
    tokens = {
        "OPERATOR_TOKEN": config.operator_token,
        "SWITCH_TOKEN": config.switch_token,  # 없으면 None
    }
    for name, token in tokens.items():
        if token and len(token) < MIN_TOKEN_LENGTH:
            log.warning(
                "%s 이 %d자보다 짧습니다. 무작위로 만든 긴 값으로 바꾸세요",
                name,
                MIN_TOKEN_LENGTH,
            )


async def serve(config: Config) -> None:
    warn_short_token(config)
    deps, engine = build_deps(config)
    await switches.refresh(deps.session_factory)  # 꺼 둔 기능이 잠깐 켜지지 않게 먼저
    bot = MapleMateBot(deps=deps, dev_guild_id=config.dev_guild_id)
    app = create_app(deps)
    app.state.bot = bot  # 수동 썬데이 HTTP 핸들러가 broadcast 에 쓸 봇 레퍼런스(#1)
    health = app.state.health
    logging.getLogger().addHandler(health.errors)
    server = make_server(app, HTTP_PORT)

    def stop(*_) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)  # 또 와도 정리를 끊지 않는다
        server.should_exit = True

    # 배포가 바뀌면 SIGTERM 이 온다(#365). uvicorn 은 도는 동안 신호를 대신 받아 제 할 일을 끝내고 다시
    # 보내므로, 그대로 두면 아래 finally 가 돌기 전에 죽는다.
    signal.signal(signal.SIGTERM, stop)

    log.info(
        "maple-mate 기동: discord 봇 + uvicorn(%s:%d) 동시 시작", HTTP_HOST, HTTP_PORT
    )
    server_task = asyncio.create_task(server.serve(), name="uvicorn")
    bot_task = asyncio.create_task(
        bot.start(config.discord_bot_token), name="discord-bot"
    )
    watch_task = asyncio.create_task(watch.run(bot, health), name="watch")
    switch_task = asyncio.create_task(
        switches.run(deps.session_factory), name="switches"
    )
    tasks = {server_task, bot_task}
    try:
        # 둘 중 하나라도 끝나거나 실패하면 전체를 종료(한쪽만 살아남는 상태 방지).
        done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if bot_task not in done and bot.scheduler is not None:
            await finish_jobs(bot.scheduler)
    finally:
        server.should_exit = True  # uvicorn graceful stop 신호
        for task in (*tasks, watch_task, switch_task):
            task.cancel()
        await asyncio.gather(*tasks, watch_task, switch_task, return_exceptions=True)
        if not bot.is_closed():
            await bot.close()  # 잡을 먼저 멈춘다. 늦으면 강화 기록 받기를 다시 시작한다
        await luck_wait.stop()
        await luck_fill.stop()
        await deps.nexon.aclose()
        if deps.share_storage is not None:
            await deps.share_storage.aclose()
        await engine.dispose()

    for task in done:
        if not task.cancelled() and task.exception() is not None:
            raise task.exception()  # type: ignore[misc]
    # 0으로 끝나면 Railway 가 다시 켜지 않는다. 배포가 아닌 까닭으로 받은 신호에 꺼진 채 남지 않게 한다
    log.info("종료")
    sys.exit(128 + signal.SIGTERM)


def main() -> None:
    config = load_or_exit()
    try:
        asyncio.run(serve(config))
    except KeyboardInterrupt:
        pass
    log.info("종료")
