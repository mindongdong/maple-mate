"""봇의 HTTP 서버 설정 — 연결과 머리글의 한도, 실행 로그, 시작할 때의 경고 (#251)."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import logging
import resource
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
async def _serving(app=_app):
    """실제 포트에 띄운다. 포트는 운영체제가 고른다."""
    server = main.make_server(app, port=0)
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


async def test_connection_that_stops_in_the_next_request_is_closed(monkeypatch):
    monkeypatch.setattr(main, "REQUEST_WAIT_S", 0.3)
    async with _serving() as port:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        for _ in range(4):  # 이어서 요청하는 동안에는 끊지 않는다
            writer.write(GET + b"\r\n")
            answer = await asyncio.wait_for(reader.readuntil(b"0\r\n\r\n"), 5)
            assert answer.startswith(b"HTTP/1.1 200")
            await asyncio.sleep(0.15)
        writer.write(GET)  # 머리글이 끝나지 않았다
        assert await asyncio.wait_for(reader.read(), 2) == b""
        writer.close()


async def test_slow_answer_is_not_cut(monkeypatch):
    monkeypatch.setattr(main, "REQUEST_WAIT_S", 0.1)

    async def slow(scope, receive, send):
        if scope["type"] == "http":
            await asyncio.sleep(0.3)
        await _app(scope, receive, send)

    async with _serving(slow) as port:
        answer = await _send(port, GET + b"Connection: close\r\n\r\n")
    assert answer.startswith(b"HTTP/1.1 200")


UPGRADE = b"Connection: Upgrade\r\nUpgrade: websocket\r\n"


@pytest.mark.parametrize(
    "data",
    [b"", GET, GET + b"\r\n", GET + UPGRADE + b"\r\n"],
    ids=["nothing", "half", "answered", "upgrade"],
)
async def test_closed_connection_is_released_at_once(data):
    def kept():
        gc.collect()
        return sum(type(o) is main._Http for o in gc.get_objects())

    async with _serving() as port:
        for _ in range(3):
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(data)
            if data.endswith(b"\r\n\r\n"):
                await asyncio.wait_for(reader.read(1), 5)
            await asyncio.sleep(0.05)
            writer.close()
        await asyncio.sleep(0.2)
        assert kept() == 0


async def test_many_open_connections_do_not_stop_answers():
    # 양쪽 소켓이 한 프로세스에 있어 열린 파일이 1,200개를 넘는다.
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if hard != resource.RLIM_INFINITY and hard < 2048:
        pytest.skip("열린 파일 한도가 낮다")
    if soft != resource.RLIM_INFINITY and soft < 2048:
        resource.setrlimit(resource.RLIMIT_NOFILE, (2048, hard))
    async with _serving() as port:
        waiting = [await asyncio.open_connection("127.0.0.1", port) for _ in range(600)]
        answer = await _send(port, GET + b"Connection: close\r\n\r\n")
        for _, writer in waiting:
            writer.close()
    assert answer.startswith(b"HTTP/1.1 200")


async def test_client_address_is_the_connection():
    seen = []

    async def app(scope, receive, send):
        if scope["type"] == "http":
            seen.append(scope["client"][0])
        await _app(scope, receive, send)

    async with _serving(app) as port:
        extra = b"X-Forwarded-For: 192.0.2.1\r\nConnection: close\r\n\r\n"
        await _send(port, GET + extra)
    assert seen == ["127.0.0.1"]


async def test_outgoing_requests_are_not_logged(caplog):
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    with caplog.at_level(logging.INFO):
        async with httpx.AsyncClient(transport=transport) as client:
            await client.get("https://example.com/?character=someone")
    assert "someone" not in caplog.text


@pytest.mark.parametrize(("length", "warned"), [(31, True), (32, False)])
def test_short_operator_token_is_warned_without_its_value(caplog, length, warned):
    token = "t" * length
    main.warn_short_token(SimpleNamespace(operator_token=token, switch_token=None))
    assert ("OPERATOR_TOKEN" in caplog.text) is warned
    assert token not in caplog.text and "SWITCH_TOKEN" not in caplog.text


@pytest.mark.parametrize(("length", "warned"), [(31, True), (32, False)])
def test_short_switch_token_is_warned_too(caplog, length, warned):
    token = "s" * length
    main.warn_short_token(SimpleNamespace(operator_token="t" * 32, switch_token=token))
    assert ("SWITCH_TOKEN" in caplog.text) is warned
    assert token not in caplog.text


async def test_start_checks_the_operator_token(monkeypatch, caplog):
    def stop(_config):
        raise RuntimeError("여기까지만")

    monkeypatch.setattr(main, "build_deps", stop)
    with pytest.raises(RuntimeError):
        await main.serve(SimpleNamespace(operator_token="short", switch_token=None))
    assert "OPERATOR_TOKEN" in caplog.text
