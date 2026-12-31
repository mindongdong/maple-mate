"""고장을 내는 도구(`tests/rehearsal`)가 운영에서 돌지 않게 막는 확인 (#164)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KEEP = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}


def _python(*args: str, **env: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, *args]
    return subprocess.run(
        command, cwd=ROOT, env=KEEP | env, capture_output=True, text=True, timeout=60
    )


def test_does_not_start_on_railway():
    run = _python("-m", "tests.rehearsal.bot", RAILWAY_ENVIRONMENT_NAME="production")
    assert run.returncode == 1
    assert run.stderr.strip() == "[리허설 거부] Railway 에서는 돌리지 않는다"


# 192.0.2.1 과 .invalid 는 어디에도 없는 주소다
@pytest.mark.parametrize(
    "connect",
    [
        "socket.create_connection(('192.0.2.1', 80), 5)",
        "asyncio.run(asyncpg.connect(host='db.invalid', user='u', timeout=5))",
        "asyncio.run(asyncpg.connect(host='192.0.2.1', user='u', timeout=5))",
        "httpx.get('https://discord.invalid')",
    ],
)
def test_cannot_connect_outside_this_computer(connect):
    code = "import asyncio, asyncpg, httpx, socket\n"
    code += "from tests.rehearsal.bot import stay_local\n"
    run = _python("-c", f"{code}stay_local()\n{connect}")
    assert run.returncode == 1
    assert "리허설에서는 밖으로 연결하지 않는다" in run.stderr


def test_is_not_in_the_production_image():
    assert "tests/" in (ROOT / ".dockerignore").read_text().splitlines()
