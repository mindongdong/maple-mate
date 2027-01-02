"""장애 주입 리허설 (#164) — 봇 강제 종료, 앱 키 오류, DB 단절. 기대는 `docs/fault-rehearsal.md` 의 표다.

봇은 운영과 같은 명령(`Dockerfile` 의 CMD)으로 띄운 진짜 프로세스이고, 밖의 감시는 `ops/watch.py` 그대로다.
디스코드, 넥슨, DB 사이의 통로만 가짜다(`tests/rehearsal`). 기다리는 시간은 줄였다. `REHEARSAL_REAL_TIME=1` 을
주면 봇의 감시가 운영과 같은 1분 간격으로 돌고 DB 를 5분 넘게 끊는다(약 40분).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

from maple_mate.bot import texts
from maple_mate.database import core
from maple_mate.nexon.client import KST
from ops import deploy_guard, incident, watch

from ..permission_table import CHANNEL, FRIEND, GUILD, ME
from ..rehearsal.world import APP_KEY, HOOK, OPS_CHANNEL, WRONG_KEY, Pipe, World
from .helpers import ROOT, fetch, insert, on_db
from .test_accounts import MASTER, add_characters, add_profile, join

pytestmark = [pytest.mark.db, pytest.mark.slow]

REAL_TIME = os.environ.get("REHEARSAL_REAL_TIME") == "1"
SOON = 200 if REAL_TIME else 30
QUIET = 130 if REAL_TIME else 4  # 감시가 두 번은 더 도는 시간
OUTAGE = 330 if REAL_TIME else 4  # 뜰 때 DB 를 기다리는 5분을 넘긴다(database/wait.py)
DEPLOY = json.loads((ROOT / "railway.json").read_text())["deploy"]
# Railway 의 ON_FAILURE 흉내. 실패로 끝나면 다시 켜고, 횟수를 다 쓰면 멈춘다. 쉬는 시간은 모르므로 없다
RAILWAY = """n=0
until "$@"; do
  [ $n -lt "$TIMES" ] || exit 1
  n=$((n + 1)); echo "Railway 흉내: 다시 켬"
done"""


class Rehearsal:
    """봇 하나와 그 세상. `log` 에 일어난 일을 차례로 적는다."""

    def __init__(self, url: str, tmp_path: Path, monkeypatch, capsys) -> None:
        self.db = sa.make_url(url)
        self.url, self.tmp, self.capsys = url, tmp_path, capsys
        self.world = World(self.db.host, self.db.port or 5432)
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.health_url = f"http://127.0.0.1:{self.port}/health"
        self.shell: subprocess.Popen | None = None
        self.output = tmp_path / "out"
        self.output.touch()
        self.began, self.log = time.monotonic(), []
        monkeypatch.setattr(watch, "WAIT", 0.2)
        monkeypatch.setattr(deploy_guard, "WAIT", 0.05)

    # ── 봇 ──────────────────────────────────────────────────────────

    def start(self, app_key: str = APP_KEY, *, railway: bool = False) -> None:
        """운영 이미지의 명령 그대로. 마지막 모듈만 가짜 세상으로 가는 입구로 바꾼다.

        railway 가 참이면 끝난 봇을 `railway.json` 대로 다시 켠다.
        """
        line = re.search(r"^CMD (\[.*\])$", (ROOT / "Dockerfile").read_text(), re.M)
        *shell, command = json.loads(line[1])
        bot = " -m maple_mate"
        assert command.endswith(bot)
        command = [*shell, command.removesuffix(bot) + " -m tests.rehearsal.bot"]
        if railway:
            assert DEPLOY["restartPolicyType"] == "ON_FAILURE"
            command = ["sh", "-c", RAILWAY, "railway", *command]
        keep = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG")}
        through = self.db.set(host="127.0.0.1", port=self.world.db.port)
        env = keep | {
            "DISCORD_BOT_TOKEN": "fake.discord.token",
            "NEXON_APP_KEY": app_key,
            "NEXON_THROTTLE": "0.02",
            "FERNET_MASTER_KEY": MASTER,
            "OPERATOR_TOKEN": "fake-operator-token",
            "ADMIN_CHANNEL_ID": str(OPS_CHANNEL),
            "DATABASE_URL": through.render_as_string(hide_password=False),
            "COMPARE_WARM": "0",
            "PORT": str(self.port),
            "TIMES": str(DEPLOY["restartPolicyMaxRetries"]),
            "REHEARSAL_DISCORD": self.world.url,
            "REHEARSAL_NEXON": self.world.url,
            "REHEARSAL_REAL_TIME": "1" if REAL_TIME else "0",
        }
        self.bot_log = open(self.tmp / "bot.log", "ab")
        self.shell = subprocess.Popen(
            command,
            cwd=ROOT,
            env=env,
            stdout=self.bot_log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self.note("봇을 띄움")

    def up(self, app_key: str = APP_KEY, *, railway: bool = False) -> dict:
        self.start(app_key, railway=railway)
        return self.sees("ok")

    def pid(self) -> int:
        """봇의 파이썬 프로세스. 셸과 uv 는 그 부모다."""
        for line in _ps("pid=,pgid=,args="):
            pid, group, args = line.split(None, 2)
            if int(group) == self.shell.pid and "python" in args.split()[0]:
                return int(pid)
        raise AssertionError("봇 프로세스가 없다")

    def kill(self) -> None:
        """봇 프로세스만 강제로 끝낸다."""
        os.kill(self.pid(), signal.SIGKILL)
        self.note("봇 강제 종료")

    def kill_all(self) -> None:
        """Railway 가 답 없는 봇을 끈 것처럼 컨테이너의 프로세스를 모두 끝낸다. 흉내 내는 셸만 남긴다."""
        for line in _ps("pid=,pgid="):
            pid, group = map(int, line.split())
            if group == self.shell.pid != pid:
                with contextlib.suppress(ProcessLookupError):  # 그사이 스스로 끝났다
                    os.kill(pid, signal.SIGKILL)

    def stop(self) -> None:
        """배포로 이전 봇을 끄는 신호. 컨테이너의 첫 프로세스만 받는다."""
        self.shell.terminate()
        self.note("끄라는 신호")

    def restarts(self) -> int:
        """Railway 흉내가 다시 켠 횟수."""
        return self.bot_said("Railway 흉내: 다시 켬")

    def exit_code(self) -> int:
        """컨테이너가 끝나는 코드(셸의 종료 코드)."""
        code = self.shell.wait(60)
        self.note(f"컨테이너가 코드 {code}로 끝남")
        return code

    def health(self) -> dict | None:
        try:
            with urllib.request.urlopen(self.health_url, timeout=10) as got:
                return json.load(got)
        except OSError:
            return None

    def sees(self, status: str) -> dict:
        """`/health` 가 이 상태를 말할 때까지 기다린다. 그때의 본문을 돌려준다."""

        def body() -> dict | None:
            got = self.health()
            return got if got and got["status"] == status else None

        return self.until(body, f"/health: {status}")

    # ── 보기 ────────────────────────────────────────────────────────

    def note(self, what: str) -> None:
        self.log.append((time.monotonic(), what))

    def until(self, ready: Callable[[], object], what: str, within: float = SOON):
        """될 때까지 기다린다. 안 되면 그때까지의 일을 보여 주고 실패한다."""
        end = time.monotonic() + within
        while time.monotonic() < end:
            if got := ready():
                self.note(what)
                return got
            time.sleep(0.1)
        pytest.fail(f"{within}초 안에 안 됨: {what}\n{self.story()}")

    def alerts(self, who: int | str) -> list[str]:
        return [post.text for post in self.world.posts if post.channel == who]

    def told(self, text: str) -> None:
        """봇이 장애 채널에 이 글을 올릴 때까지 기다린다."""
        self.until(lambda: text in "\n".join(self.alerts(OPS_CHANNEL)), f"봇: {text}")

    def watch(self) -> str:
        """`Watch` 워크플로의 실행 한 번. 새로 올린 글을 돌려준다."""
        before = len(self.alerts("watch"))
        env = {"OPS_HEALTH_URL": self.health_url, "GITHUB_OUTPUT": str(self.output)}
        env["OPS_DISCORD_WEBHOOK"] = self.world.url + HOOK
        assert watch.main([str(self.tmp / "state.json")], env) == 0
        self.capsys.readouterr()
        new = "\n".join(self.alerts("watch")[before:])
        self.note(f"Watch 실행: {new or '글 없음'}")
        return new

    def outage(self) -> None:
        """고장 난 채로 둔다. 이미 알린 고장이라 `Watch` 는 되풀이하지 않는다."""
        end = time.monotonic() + OUTAGE
        while time.monotonic() < end:
            time.sleep(60 if REAL_TIME else 2)
            assert self.watch() == ""

    def restarts_asked(self) -> int:
        """`Watch` 가 다시 켜기를 부른 횟수."""
        return self.output.read_text().count("restart=true")

    def compare(self, user: int = ME):
        """`/비교` 를 부르고 답이 끝날 때까지 기다린다."""
        asked = self.world.compare(user)
        self.until(lambda: asked.done, "/비교의 답")
        return asked

    def story(self) -> str:
        """시각표와 봇 로그의 끝."""
        posts = [(p.at, f"채널 {p.channel}: {p.text}") for p in self.world.posts]
        rows = [
            f"{at - self.began:7.1f}초  {what.replace(chr(10), ' / ')}"
            for at, what in sorted(self.log + posts)
        ]
        lines = (self.tmp / "bot.log").read_text(errors="replace").splitlines()
        return "\n".join([*rows, "── 봇 로그의 끝", *lines[-40:]])

    def bot_said(self, words: str) -> int:
        """봇 로그에 이 말이 있는 줄의 수."""
        return (self.tmp / "bot.log").read_text(errors="replace").count(words)

    def close(self) -> None:
        if self.shell is not None:
            # 셸이 먼저 끝나도 그 아래의 봇이 남아 있을 수 있다
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.shell.pid, signal.SIGKILL)
            self.shell.wait(10)
        self.world.close()


def _ps(columns: str) -> list[str]:
    done = subprocess.run(["ps", "-eo", columns], capture_output=True, text=True)
    return done.stdout.splitlines()


@pytest.fixture
def stage(user_db, tmp_path, monkeypatch, capsys):
    """참여자 둘이 있는 서버. 장애 채널의 글은 끝날 때 한 번 더 훑는다."""
    for user in (FRIEND, ME):
        add_profile(user_db, user)
        add_characters(user_db, user, f"a{user}")
    join(user_db, (GUILD, FRIEND), (GUILD, ME))
    insert(user_db, "channel_settings", [{"guild_id": GUILD, "channel_id": CHANNEL}])
    ran = {"category": "job:exp_snapshot", "updated_at": datetime.now(KST)}
    insert(user_db, "notice_state", [ran])
    stage = Rehearsal(user_db, tmp_path, monkeypatch, capsys)
    try:
        yield stage
        told = "\n".join(stage.alerts(OPS_CHANNEL) + stage.alerts("watch"))
        for private in ("닉a", "별명", str(ME), str(FRIEND), "app_key", "127.0.0.1"):
            assert private not in told
    finally:
        stage.close()
        with capsys.disabled():
            if os.environ.get("REHEARSAL_STORY"):
                print(f"\n{stage.story()}", file=sys.stderr)


def test_killed_bot(stage):
    stage.up()
    assert stage.watch() == ""

    stage.kill()
    assert stage.exit_code() != 0  # Railway 는 실패로 끝난 컨테이너만 다시 켠다
    assert stage.watch() == "**문제 발생**\n- 봇: 응답 없음"
    assert incident.look(stage.health_url) == {"response": "silent"}
    assert (stage.watch(), stage.restarts_asked()) == ("", 0)
    assert (stage.watch(), stage.restarts_asked()) == ("", 1)
    assert (stage.watch(), stage.restarts_asked()) == ("", 1)

    # 꺼진 동안 경험치 기록의 예정이 지났다
    run_sql(stage.url, "UPDATE notice_state SET updated_at = now() - interval '1 day'")
    stage.up()
    assert stage.watch() == ""
    assert stage.watch() == "**복구됨**\n- 봇"
    stage.until(lambda: ran_lately(stage.url, "exp_snapshot"), "놓친 잡이 다시 돎")
    assert stage.compare().public
    time.sleep(QUIET)
    assert stage.alerts(OPS_CHANNEL) == []
    assert stage.bot_said("놓친 잡을 다시 돌림: exp_snapshot") == 1


def test_rejected_app_key(stage):
    stage.up()
    pid = stage.pid()
    stage.world.app_key_error = "OPENAPI00005"
    stage.note("앱 키가 거절되기 시작")

    asked = stage.compare()
    assert asked.public == []
    assert asked.private.text == texts.COMPARE_UNAVAILABLE
    assert texts.RETRY in asked.private.buttons
    health = stage.sees("degraded")
    assert health["nexon"]["state"] == "rejected"
    stage.told("**문제 발생**\n- 넥슨: 앱 키 거절")
    # 봇이 스스로 알리는 고장이다. 다시 켜거나 배포를 되돌리지 않는다
    assert (stage.watch(), deploy_guard.watch(stage.health_url)[0]) == ("", "")
    assert incident.look(stage.health_url) == {"nexon": "rejected"}
    assert fetch(stage.url, "SELECT key_invalid_at FROM user_profile") == [(None,)] * 2

    stage.world.app_key_error = None
    stage.note("앱 키가 다시 됨")
    time.sleep(31 if REAL_TIME else 1)  # 실패한 사람은 30초 뒤에 다시 묻는다
    assert stage.compare(FRIEND).public
    stage.told("**복구됨**\n- 넥슨")
    time.sleep(QUIET)
    assert len(stage.alerts(OPS_CHANNEL)) == 2
    assert stage.pid() == pid


def test_wrong_app_key_from_the_start(stage):
    """앱 키를 잘못 넣고 배포했다가 고쳐서 다시 배포한다. 앞의 봇이 잊혀 복구 글은 없다."""
    assert stage.up(WRONG_KEY)["nexon"]["state"] == "unknown"
    asked = stage.compare()
    assert (asked.public, asked.private.text) == ([], texts.COMPARE_UNAVAILABLE)
    assert stage.sees("degraded")["nexon"]["state"] == "rejected"
    stage.told("**문제 발생**\n- 넥슨: 앱 키 거절")
    assert (stage.watch(), deploy_guard.watch(stage.health_url)[0]) == ("", "")

    stage.kill()
    stage.exit_code()
    stage.up()
    assert stage.compare().public
    stage.until(lambda: stage.health()["nexon"]["state"] == "ok", "nexon: ok")
    time.sleep(QUIET)
    assert len(stage.alerts(OPS_CHANNEL)) == 1
    assert fetch(stage.url, "SELECT key_invalid_at FROM user_profile") == [(None,)] * 2


def test_db_refuses(stage):
    stage.up()
    pid = stage.pid()
    stage.world.call(stage.world.db.cut)
    stage.note("DB 가 꺼짐")

    asked = stage.compare()
    assert (asked.public, asked.private.text) == ([], texts.BROKEN)
    assert texts.RETRY in asked.private.buttons
    assert stage.sees("down")["db"] == "error"
    stage.told("**문제 발생**\n- DB: 조회 실패")
    assert stage.watch() == "**문제 발생**\n- DB: 조회 실패"
    assert deploy_guard.watch(stage.health_url)[0] == ""
    assert incident.look(stage.health_url)["db"] == "error"
    stage.outage()

    stage.world.call(stage.world.db.start)
    stage.note("DB 가 다시 켜짐")
    stage.told("**복구됨**\n- DB")
    assert [stage.watch(), stage.watch()] == ["", "**복구됨**\n- DB"]
    assert stage.compare().public
    assert stage.pid() == pid
    assert sum("- DB" in text for text in stage.alerts(OPS_CHANNEL)) == 2


@pytest.mark.parametrize("old", [True, False], ids=["same", "moved"])
def test_db_hangs(stage, old):
    """old 가 거짓이면 멈춘 연결은 버려지고 DB 가 다른 곳에서 다시 뜬다."""
    stage.up()
    pid = stage.pid()
    assert stage.compare().public
    stage.world.call(stage.world.db.freeze)
    stage.note("DB 가 멈춤")
    asked = stage.world.compare(FRIEND)
    stage.told("**문제 발생**\n- DB: 답이 늦음")
    assert stage.watch() == "**문제 발생**\n- DB: 답이 늦음"
    stage.until(lambda: asked.done, "멈춘 동안 부른 /비교의 답")
    assert (asked.public, asked.private.text) == ([], texts.BROKEN)

    stage.world.call(lambda: stage.world.db.thaw(old=old))
    stage.note("DB 가 다시 답함")
    stage.told("**복구됨**\n- DB")
    assert stage.compare().public
    assert stage.pid() == pid


@pytest.mark.parametrize("then", ["SELECT 1", "COMMIT"])
def test_a_silent_db_is_given_up(user_db, monkeypatch, then):
    """쓰던 연결이 멈춰도 끝난다. 시간 제한만 두면 asyncpg 가 연결을 닫다가 끝없이 기다린다."""
    monkeypatch.setattr(core, "DB_WAIT", 1.0)
    db = sa.make_url(user_db)

    async def go() -> float:
        pipe = Pipe(db.host, db.port or 5432)
        await pipe.start()
        engine = core.make_engine(
            db.set(port=pipe.port).render_as_string(hide_password=False)
        )
        async with asyncio.timeout(20):
            with pytest.raises(TimeoutError):
                async with core.make_session_factory(engine)() as session:
                    await session.execute(sa.text("SELECT 1"))
                    pipe.freeze()
                    began = time.monotonic()
                    await session.execute(sa.text(then))
            took = time.monotonic() - began
            pipe.thaw(old=False)
            async with core.make_session_factory(engine)() as session:
                assert await session.scalar(sa.text("SELECT 1")) == 1
        await engine.dispose()
        pipe.cut()
        return took

    assert asyncio.run(go()) < 5


def test_railway_restarts_the_bot(stage):
    """끝난 봇이 저절로 다시 뜬다. DB 가 꺼진 동안 끝나도 기다리다가 이어서 떠 재시작 횟수를 아낀다(#266)."""
    stage.up(railway=True)
    stage.kill()
    stage.sees("ok")
    assert (stage.restarts(), stage.watch()) == (1, "")

    stage.world.call(stage.world.db.cut)
    stage.note("DB 가 꺼짐")
    stage.kill()
    waiting = "DB에 붙지 못함(ConnectionRefusedError)"
    stage.until(lambda: stage.bot_said(waiting) >= 2, "봇이 DB 를 기다림")
    assert stage.watch() == "**문제 발생**\n- 봇: 응답 없음"
    stage.outage()
    used = stage.restarts()
    assert used == (3 if REAL_TIME else 2)  # 5분을 넘길 때마다 한 번 더 쓴다

    # Railway 가 답 없는 봇을 1분마다 다시 켜면서 두 시간이 지난다 (#365)
    while stage.restarts() < used + 120:
        assert stage.shell.poll() is None, "재시작 횟수를 다 썼다"
        stage.kill_all()
        time.sleep(0.03)
    before = stage.bot_said(waiting)
    stage.until(lambda: stage.bot_said(waiting) > before, "120번 더 켜져 또 기다림")
    used = stage.restarts()

    stage.world.call(stage.world.db.start)
    stage.note("DB 가 다시 켜짐")
    stage.sees("ok")
    assert stage.restarts() == used
    assert [stage.watch(), stage.watch()] == ["", "**복구됨**\n- 봇"]
    assert stage.compare().public


def test_told_to_stop_during_a_job(stage):
    """배포로 끄는 신호를 받으면 도는 잡을 기다렸다가 연결을 닫고 끝난다 (#365)."""
    nexon, call = stage.world.nexon_answers, stage.world.call
    run_sql(stage.url, "UPDATE notice_state SET updated_at = now() - interval '1 day'")

    def stop_during_the_job(times: int) -> None:
        call(nexon.clear)
        stage.up()
        told = "놓친 잡을 다시 돌림: exp_snapshot"
        stage.until(lambda: stage.bot_said(told) == times, "경험치 기록이 도는 중")
        time.sleep(0.5)
        stage.stop()

    # 오래 걸리는 잡은 끊는다. 0으로 끝나면 Railway 가 다른 까닭으로 끈 봇을 다시 켜지 않는다
    stop_during_the_job(1)
    assert stage.exit_code() == 143
    call(nexon.set)
    assert not ran_lately(stage.url, "exp_snapshot")

    # 다음 봇이 다시 돌린다. 이번에는 기다리는 사이에 끝난다
    stop_during_the_job(2)
    time.sleep(0.5)
    call(nexon.set)
    assert stage.exit_code() == 143
    assert ran_lately(stage.url, "exp_snapshot")
    assert stage.world.closed == [1000, 1000]


def test_told_to_stop_while_filling_luck(stage):
    """강화 기록을 받는 몇 분을 기다리지 않고 끝나고, 다음 봇이 뜨자마자 이어 받는다 (#400)."""

    def days() -> int:
        [(count,)] = fetch(stage.url, "SELECT count(*) FROM history_cache")
        return count

    stage.up()
    stage.until(lambda: days() > 5, "강화 기록을 받는 중")
    stage.stop()
    assert stage.exit_code() == 143
    before = days()
    stage.up()
    stage.until(lambda: days() > before, "이어서 받는 중")
    assert stage.watch() == "" and stage.alerts(OPS_CHANNEL) == []


def run_sql(url: str, sql: str) -> None:
    on_db(url, lambda conn: conn.execute(sa.text(sql)))


def ran_lately(url: str, job_id: str) -> bool:
    sql = "SELECT updated_at FROM notice_state WHERE category = 'job:{}'"
    [(at,)] = fetch(url, sql.format(job_id))
    return datetime.now(KST) - at < timedelta(minutes=2)
