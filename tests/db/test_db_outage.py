"""진짜 Postgres 를 껐다 켜고 멈춘다 (#266) — DB 가 꺼진 동안 봇이 다시 떠도 살아남는지.

끄고 켜야 해서 `TEST_DATABASE_URL` 의 서버를 쓰지 않고, 이 컴퓨터의 Postgres 프로그램으로 하나를 따로 띄운다.
"""

from __future__ import annotations

import asyncio
import glob
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet

from maple_mate.database import core, wait

from .helpers import ROOT, fetch, on_db

pytestmark = pytest.mark.db

PASSWORD = "fake-outage-pw"
SETTINGS = {
    "DISCORD_BOT_TOKEN": "x",
    "NEXON_APP_KEY": "x",
    "FERNET_MASTER_KEY": Fernet.generate_key().decode(),
    "OPERATOR_TOKEN": "x",
    "ADMIN_CHANNEL_ID": "1",
}


class Postgres:
    """이 테스트만 쓰는 서버. Postgres 는 root 로 뜨지 않아 root 면 `nobody` 로 띄운다."""

    def __init__(self, home: Path) -> None:
        found = sorted(glob.glob("/usr/lib/postgresql/*/bin/pg_ctl"))
        pg_ctl = shutil.which("pg_ctl") or (found[-1] if found else None)
        if pg_ctl is None:
            pytest.fail("Postgres 서버 프로그램(pg_ctl)이 없다. 건너뛰지 않는다")
        self.pg_ctl, self.home, self.data = pg_ctl, home, home / "data"
        self.as_user = []
        if os.geteuid() == 0:
            shutil.chown(home, "nobody")
            self.as_user = ["runuser", "-u", "nobody", "--"]
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.url = f"postgresql://postgres:{PASSWORD}@127.0.0.1:{self.port}/postgres"
        secret = home / "pw"
        secret.write_text(PASSWORD)
        secret.chmod(0o644)
        self._run(
            *(str(Path(pg_ctl).with_name("initdb")), "-D", self.data),
            *("-U", "postgres", "-A", "scram-sha-256", f"--pwfile={secret}"),
            *("-E", "UTF8", "--locale=C"),
        )

    def _run(self, *args) -> None:
        subprocess.run(
            [*self.as_user, *args], cwd="/", check=True, stdout=subprocess.DEVNULL
        )

    def start(self) -> None:
        options = (
            f"-p {self.port} -k {self.home} -c fsync=off -c listen_addresses=127.0.0.1"
        )
        log = self.home / "log"
        self._run(self.pg_ctl, "-D", self.data, "-o", options, "-l", log, "-w", "start")

    def stop(self) -> None:
        self._run(self.pg_ctl, "-D", self.data, "-m", "immediate", "-w", "stop")

    def signal(self, what: signal.Signals) -> None:
        """서버의 모든 프로세스에. SIGSTOP 이면 연결은 그대로인데 답이 없다."""
        main = (self.data / "postmaster.pid").read_text().split()[0]
        children = subprocess.run(["pgrep", "-P", main], capture_output=True, text=True)
        for pid in [main, *children.stdout.split()]:
            os.kill(int(pid), what)

    def close(self) -> None:
        if (self.data / "postmaster.pid").exists():
            self.signal(signal.SIGCONT)
            self.stop()


@pytest.fixture(scope="module")
def server():
    # pytest 의 임시 폴더는 다른 사용자가 들어가지 못하고, 유닉스 소켓의 경로로는 너무 길다
    with tempfile.TemporaryDirectory(prefix="mate-pg-") as home:
        server = Postgres(Path(home))
        try:
            yield server
        finally:
            server.close()


@pytest.fixture
def postgres(server):
    """켜져 있는 빈 서버."""
    server.close()
    server.start()
    on_db(server.url, lambda conn: conn.execute(sa.text("DROP SCHEMA public CASCADE")))
    on_db(server.url, lambda conn: conn.execute(sa.text("CREATE SCHEMA public")))
    return server


@pytest.fixture
def boot(tmp_path):
    """운영 이미지의 시작 명령에서 봇을 띄우는 끝 토막만 뺀 것을 돌린다."""
    line = re.search(r"^CMD (\[.*\])$", (ROOT / "Dockerfile").read_text(), re.M)
    *shell, command = json.loads(line[1])
    command, bot = command.rsplit(" && ", 1)
    assert bot == "exec uv run --no-sync python -m maple_mate"
    running = []

    def start(url: str, **changed: str) -> tuple[subprocess.Popen, Path]:
        said = tmp_path / "log"
        keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
        with open(said, "wb") as out:
            process = subprocess.Popen(
                [*shell, command],
                cwd=ROOT,
                env=keep
                | SETTINGS
                | {"DATABASE_URL": url, "PYTHONUNBUFFERED": "1"}
                | changed
                # 레포의 `.venv` 가 아니라 지금 환경의 파이썬으로
                | {"UV_PROJECT_ENVIRONMENT": sys.prefix},
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        running.append(process)
        return process, said

    yield start
    for process in running:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(10)


def test_the_bot_waits_until_the_db_is_back(postgres, boot):
    postgres.stop()
    process, said = boot(postgres.url)
    end = time.monotonic() + 30
    while said.read_text().count("DB에 붙지 못함") < 2:
        assert process.poll() is None, said.read_text()
        assert time.monotonic() < end, said.read_text()
        time.sleep(0.1)

    postgres.start()
    assert process.wait(30) == 0, said.read_text()
    assert len(fetch(postgres.url, "SELECT version_num FROM alembic_version")) == 1
    for private in (PASSWORD, "127.0.0.1", str(postgres.port)):
        assert private not in said.read_text()


@pytest.mark.parametrize(
    ("wrong", "why"),
    [
        ({"password": "fake-wrong-pw"}, "InvalidPasswordError"),
        ({"database": "nowhere"}, "InvalidCatalogNameError"),
    ],
)
def test_a_wrong_login_fails_at_once(postgres, boot, wrong, why):
    url = sa.make_url(postgres.url).set(**wrong).render_as_string(hide_password=False)
    process, said = boot(url)
    assert process.wait(20) == 1
    assert said.read_text().splitlines() == [f"DB에 붙을 수 없어 끝냄({why})"]


@pytest.mark.parametrize(
    ("wrong", "names"),
    [
        ({"SHARE_BUCKET_NAME": "fake-bucket"}, ["SHARE_BUCKET_ENDPOINT"]),
        ({"SHARE_LINKS": "fake-on"}, ["SHARE_LINKS"]),
        ({"FERNET_MASTER_KEY": "fake-master"}, ["FERNET_MASTER_KEY"]),
    ],
)
def test_a_wrong_setting_stops_before_the_db_changes(postgres, boot, wrong, names):
    """마이그레이션이 끝난 뒤에 드러나면, 새 봇은 뜨지 않고 옛 봇은 다시 켜질 때 뜨지 못한다."""
    process, said = boot(postgres.url, **wrong)
    assert process.wait(20) == 1
    said = said.read_text()
    assert "기동 거부" in said and all(name in said for name in names)
    assert not any(value in said for value in wrong.values())
    tables = "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"
    assert fetch(postgres.url, tables) == [(0,)]


def test_a_broken_migration_fails_at_once(postgres, boot):
    on_db(
        postgres.url,
        lambda conn: conn.execute(
            sa.text("CREATE TABLE alembic_version AS SELECT 'nowhere' AS version_num")
        ),
    )
    process, said = boot(postgres.url)
    assert process.wait(20) != 0
    assert "Can't locate revision" in said.read_text()
    assert "DB에 붙지 못함" not in said.read_text()


def test_a_silent_db_is_waited_for(postgres, monkeypatch, capsys):
    monkeypatch.setattr(core, "DB_WAIT", 0.5)

    async def go() -> None:
        waiting = asyncio.create_task(wait.wait_for_db(postgres.url))
        await asyncio.sleep(1)
        assert not waiting.done()
        postgres.signal(signal.SIGCONT)
        await asyncio.wait_for(waiting, 20)

    postgres.signal(signal.SIGSTOP)
    asyncio.run(go())
    assert "TimeoutError" in capsys.readouterr().err


def test_the_running_bot_survives_a_restart(postgres):
    async def go() -> None:
        engine = core.make_engine(postgres.url)
        async with core.make_session_factory(engine)() as session:
            assert await session.scalar(sa.text("SELECT 1")) == 1
        postgres.stop()
        with pytest.raises(OSError):
            async with core.make_session_factory(engine)() as session:
                await session.scalar(sa.text("SELECT 1"))
        postgres.start()
        async with core.make_session_factory(engine)() as session:
            assert await session.scalar(sa.text("SELECT 1")) == 1
        await engine.dispose()

    asyncio.run(go())


@pytest.mark.parametrize("then", ["SELECT 1", "COMMIT"])
def test_a_silent_db_is_given_up(postgres, monkeypatch, then):
    """쓰던 연결이 멈춰도 끝난다. 시간 제한만 두면 asyncpg 가 연결을 닫다가 끝없이 기다린다."""
    monkeypatch.setattr(core, "DB_WAIT", 0.5)

    async def go() -> float:
        engine = core.make_engine(postgres.url)
        async with asyncio.timeout(15):
            with pytest.raises(TimeoutError):
                async with core.make_session_factory(engine)() as session:
                    await session.execute(sa.text("SELECT 1"))
                    postgres.signal(signal.SIGSTOP)
                    began = time.monotonic()
                    await session.execute(sa.text(then))
            took = time.monotonic() - began
        postgres.signal(signal.SIGCONT)
        async with core.make_session_factory(engine)() as session:
            assert await session.scalar(sa.text("SELECT 1")) == 1
        await engine.dispose()
        return took

    assert asyncio.run(go()) < 5


def test_a_long_migration_is_not_cut(postgres, tmp_path):
    """SQL 상한은 봇의 연결에만 있다. 상한을 0.5초로 줄여도 2초짜리 마이그레이션이 끝난다."""
    shutil.copy(ROOT / "maple_mate/alembic/env.py", tmp_path)
    (tmp_path / "versions").mkdir()
    (tmp_path / "versions/slow.py").write_text(
        "from alembic import op\n"
        "revision, down_revision = 'slow', None\n"
        "def upgrade():\n    op.execute('SELECT pg_sleep(2)')\n"
    )
    ours = (ROOT / "alembic.ini").read_text(encoding="utf-8")
    ini = tmp_path / "alembic.ini"
    ini.write_text(ours.replace("maple_mate/alembic", str(tmp_path)), encoding="utf-8")
    code = (
        "import sys; from alembic.config import main; from maple_mate.database import core;"
        "core.DB_WAIT = 0.5; main(['-c', sys.argv[1], 'upgrade', 'head'])"
    )
    keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
    run = subprocess.run(
        [sys.executable, "-c", code, str(ini)],
        cwd=ROOT,
        env=keep | {"DATABASE_URL": postgres.url},
        capture_output=True,
        text=True,
    )
    assert run.returncode == 0, run.stderr
    assert fetch(postgres.url, "SELECT version_num FROM alembic_version") == [("slow",)]
