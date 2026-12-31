"""봇의 HTTP 서버 설정 — 연결과 머리글의 한도, 실행 로그, 시작할 때의 경고 (#251)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from types import SimpleNamespace

import httpx
import pytest

from maple_mate import main

GET = b"GET /health HTTP/1.1\r\nHost: test\r\n"


async def _app(scope, receive, send):
    if scope["type"] != "http":
        return
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"ok"})


@contextlib.asynccontextmanager
async def _serving():
    """실제 포트에 띄운다. 포트는 운영체제가 고른다."""
    server = main.make_server(_app, port=0)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await task


async def _send(port: int, data: bytes) -> bytes:
    """보내고, 서버가 끊을 때까지 받는다."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(data)
        return await asyncio.wait_for(reader.read(), 5)
    finally:
        writer.close()


async def test_ordinary_request_is_answered_without_a_server_header():
    async with _serving() as port:
        answer = await _send(port, GET + b"Connection: close\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 200")
    assert b"\r\nserver:" not in answer.lower()


async def test_header_size_has_a_limit():
    big = b"X-Big: " + b"a" * main.MAX_HEADER_BYTES
    async with _serving() as port:
        ok = b"X-Big: " + b"a" * 20_000 + b"\r\nConnection: close\r\n\r\n"
        assert (await _send(port, GET + ok)).startswith(b"HTTP/1.1 200")
        assert (await _send(port, GET + big)).startswith(b"HTTP/1.1 400")


async def test_connection_without_a_request_is_closed(monkeypatch):
    monkeypatch.setattr(main, "REQUEST_WAIT_S", 0.1)
    async with _serving() as port:
        assert await _send(port, b"") == b""
        assert await _send(port, GET) == b""  # 머리글이 끝나지 않았다


async def test_busy_server_says_so(monkeypatch):
    monkeypatch.setattr(main, "MAX_CONNECTIONS", 3)
    close = GET + b"Connection: close\r\n\r\n"
    async with _serving() as port:
        waiting = [await asyncio.open_connection("127.0.0.1", port) for _ in range(2)]
        await asyncio.sleep(0.05)
        assert (await _send(port, close)).startswith(b"HTTP/1.1 503")
        for _, writer in waiting:
            writer.close()
        await asyncio.sleep(0.05)
        assert (await _send(port, close)).startswith(b"HTTP/1.1 200")


async def test_outgoing_requests_are_not_logged(caplog):
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    with caplog.at_level(logging.INFO):
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://example.com/?character=someone")
    assert "someone" not in caplog.text


@pytest.mark.parametrize(("length", "warned"), [(31, True), (32, False)])
def test_short_operator_token_is_warned_without_its_value(caplog, length, warned):
    token = "t" * length
    main.warn_short_token(SimpleNamespace(operator_token=token))
    assert ("OPERATOR_TOKEN" in caplog.text) is warned
    assert token not in caplog.text
