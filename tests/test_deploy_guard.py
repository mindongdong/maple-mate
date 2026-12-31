"""배포 뒤의 자동 복구 (#157) — 진짜 git 저장소와 가짜 GitHub·봇·디스코드로 main에 무엇이 올라가는지 본다."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml

from ops import deploy_guard

ROOT = Path(__file__).resolve().parents[1]
ENVIRONMENT = "adequate-eagerness / production"
OK = {
    "status": "ok",
    "db": "ok",
    "discord": "ok",
    "nexon": {"state": "ok", "checked_at": None},
    "jobs": {},
    "errors": "ok",
    "ops_channel": "ok",
}
CRASHED = (502, "Application failed to respond")  # 봇이 꺼져 Railway의 입구가 답했다
BROKEN = (500, "Internal Server Error")  # 봇이 스스로 답했다
NOW = datetime.now(UTC).replace(microsecond=0)
REVISION = "maple_mate/alembic/versions/abc_add.py"
FINE = {"told": [], "turning": {}, "silent": 0}  # `Watch` 가 정상으로 본 상태


class _World:
    def __init__(self, folder: Path, monkeypatch, capsys):
        self.origin, self.here = folder / "origin", folder / "here"
        self.output, self._capsys = folder / "output", capsys
        self.watched = folder / "state.json"
        self.watched.write_text(json.dumps(FINE))
        self.hook_code = 204
        self.health: list[tuple[int, object]] = [(200, OK)]
        self.asked, self.texts, self.records = 0, [], []
        self._git(folder, "init", "-q", "--bare", "-b", "main", str(self.origin))
        self._git(folder, "clone", "-q", str(self.origin), str(self.here))
        monkeypatch.chdir(self.here)
        world = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                url = urlsplit(self.path)
                if url.path == "/health":
                    code, body = world.health[min(world.asked, len(world.health) - 1)]
                    world.asked += 1
                else:
                    assert self.headers["Authorization"] == "Bearer token"
                    code, body = 200, world.api(url.path, parse_qs(url.query))
                self._reply(code, body)

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                if world.hook_code == 204:
                    world.texts.append(json.loads(data)["content"])
                self._reply(world.hook_code, "")

            def _reply(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        serve = threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        )
        serve.start()
        base = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {
            "GITHUB_API_URL": base,
            "GITHUB_REPOSITORY": "o/r",
            "GITHUB_TOKEN": "token",
            "GITHUB_OUTPUT": str(self.output),
            "OPS_ENVIRONMENT": ENVIRONMENT,
            "OPS_HEALTH_URL": f"{base}/health",
            "OPS_DISCORD_WEBHOOK": f"{base}/hook/secret-token",
            "OPS_AUTO_RESTORE": "on",
            "OPS_WATCH_STATE": str(self.watched),
        }

    def _git(self, cwd: Path, *args: str, **env: str) -> str:
        who = ("-c", "user.name=t", "-c", "user.email=t@t")
        done = subprocess.run(
            ["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    def git(self, *args: str) -> str:
        return self._git(self.here, *args)

    def merge(self, files: dict[str, str | None], message: str = "일") -> str:
        """main에 커밋 하나. 값이 None이면 지운다."""
        self.git("fetch", "-q", "origin")
        if self.git("branch", "-r"):
            self.git("reset", "-q", "--hard", "origin/main")
        for name, text in files.items():
            path = self.here / name
            if text is None:
                path.unlink()
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        self.git("push", "-q", "origin", "HEAD:main")
        return self.git("rev-parse", "HEAD")

    def deployed(self, sha: str, *ago: float, state: str = "success") -> str:
        """Railway가 GitHub에 남긴 기록. ago = 뜬 때(몇 시간 전)."""
        self.records.append((sha, [(state, NOW - timedelta(hours=h)) for h in ago]))
        return sha

    def api(self, path: str, query: dict):
        assert path.startswith("/repos/o/r/deployments")
        if path.endswith("/statuses"):
            _, statuses = self.records[int(path.split("/")[-2])]
            times = [{"state": s, "created_at": f"{at:%FT%TZ}"} for s, at in statuses]
            return [*times, {"state": "in_progress", "created_at": f"{NOW:%FT%TZ}"}]
        assert query["environment"] == [ENVIRONMENT]
        return [{"id": i, "sha": sha} for i, (sha, _) in enumerate(self.records)][::-1]

    def run(self, command: str, code: int = 0, **env: str) -> str:
        """워크플로의 잡 하나. 장애 채널에 올린 글을 돌려준다."""
        self.asked, before = 0, len(self.texts)
        assert deploy_guard.main([command], self.env | env) == code
        printed = "".join(self._capsys.readouterr())
        assert "127.0.0.1" not in printed and "token" not in printed
        return "".join(self.texts[before:])

    def gave_up(self) -> None:
        """Railway가 마지막 배포를 실패로 남긴다."""
        self.records[-1][1].append(("failure", NOW + timedelta(minutes=5)))

    def fail(self, sha: str, code: int = 0, answer=BROKEN, **env: str) -> str:
        """나쁜 배포. check가 고르면 restore까지 돌린다."""
        self.health = [answer]
        self.output.write_text("")
        text = self.run("check", code, OPS_SHA=sha, **env)
        if picked := re.fullmatch(r"previous=(\w+)\n", self.output.read_text()):
            self.run("restore", OPS_SHA=sha, OPS_PREVIOUS=picked[1])
        return text

    @property
    def head(self) -> str:
        return self._git(self.origin, "rev-parse", "main")

    def files(self, commit: str) -> dict[str, str]:
        lines = self._git(self.origin, "ls-tree", "-r", commit).splitlines()
        return {line.split("\t")[1]: line.split()[2] for line in lines}


@pytest.fixture
def world(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(deploy_guard, "WAIT", 0)
    world = _World(tmp_path, monkeypatch, capsys)
    world.good = world.deployed(
        world.merge(
            {
                "maple_mate/bot.py": "1",
                "maple_mate/old.py": "1",
                "maple_mate/alembic/env.py": "1",
                "alembic.ini": "1",
                ".github/workflows/ci.yml": "1",
                "ops/watch.py": "1",
            }
        ),
        30,
    )
    yield world
    world.server.shutdown()
    world.server.server_close()


def _code_only(world) -> str:
    changed = {"maple_mate/bot.py": "2", "maple_mate/old.py": None, "new.py": "2"}
    return world.deployed(world.merge(changed), 0)


# ── 되돌리기 ────────────────────────────────────────────────────────


def test_bad_deploy_puts_the_previous_content_on_top_of_main(world):
    bad = _code_only(world)
    text = world.fail(bad)
    assert text == (
        f"**배포 뒤 문제 발생**\n- `{bad[:7]}` 봇: 응답 코드 500\n"
        f"- `{world.good[:7]}`로 되돌리는 중"
    )
    assert world.files("main") == world.files(world.good)
    # 기록은 지우지 않고 커밋 하나를 더한다
    assert world.git("ls-remote", "origin", "main").split()[0] == world.head
    world.git("fetch", "-q", "origin")
    assert world.git("rev-parse", "origin/main^") == bad


def test_workflows_and_ops_stay_as_they_are(world):
    """GitHub은 워크플로 파일을 바꾸는 커밋을 Actions의 토큰으로 받지 않는다."""
    changed = {
        ".github/workflows/ci.yml": "2",
        ".github/workflows/new.yml": "2",
        "ops/watch.py": "2",
        "maple_mate/bot.py": "2",
    }
    bad = world.deployed(world.merge(changed), 0)
    world.fail(bad)
    now, before, after = map(world.files, (bad, world.good, "main"))
    for name in now:
        kept = name.startswith((".github/", "ops/"))
        assert after[name] == (now if kept else before)[name], name


RUN = "import sys; from ops import {0} as m; m.WAIT = 0; sys.exit(m.main(sys.argv[1:], m.os.environ))"


def test_what_is_left_still_runs_on_the_restored_main(world, tmp_path):
    """되돌리면 `maple_mate` 는 옛것이고 `ops` 는 지금 것이다. 감시와 자동 복구가 이어서 돌아야 한다."""
    mine = {
        f"ops/{path.name}": path.read_text(encoding="utf-8")
        for path in (ROOT / "ops").glob("*.py")
    }
    now = mine | {"maple_mate/bot.py": "2", "maple_mate/error_log/watch.py": "2"}
    world.fail(world.deployed(world.merge(now), 0))
    restored = world.deployed(world.head, 0)
    assert "maple_mate/error_log/watch.py" not in world.files(restored)

    there = tmp_path / "there"
    world._git(tmp_path, "clone", "-q", str(world.origin), str(there))
    before = len(world.texts)

    def run(module: str, *args: str) -> None:
        got = subprocess.run(
            [sys.executable, "-S", "-c", RUN.format(module), *args],
            cwd=there,
            env=world.env
            | {
                "PATH": os.environ["PATH"],
                "OPS_SHA": restored,
                "OPS_BOT_ERROR": "true",
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        assert (got.returncode, got.stderr) == (0, ""), module

    run("watch", str(tmp_path / "new.json"))
    world.health = [(200, OK)]
    run("deploy_guard", "check")
    run("deploy_guard", "restart")
    assert world.texts[before:] == [
        "**문제 발생**\n- 봇: 응답 코드 500",
        f"**복구됨**\n- 배포 `{restored[:7]}`",
        "**봇이 15분째 답하지 않음**\n- 다시 켜는 중",
    ]


def test_failed_post_does_not_stop_the_restore(world):
    bad = _code_only(world)
    world.hook_code = 404
    world.fail(bad, 1)
    assert world.texts == [] and world.files("main") == world.files(world.good)


def test_the_version_that_was_really_up_is_the_previous_one(world):
    """뜨지 못한 배포는 건너뛰고, 손으로 되돌려 다시 떠 있던 배포를 고른다."""
    world.deployed(world.merge({"maple_mate/bot.py": "2"}), 20)
    world.records[0][1].append(("success", NOW - timedelta(hours=10)))  # 손으로 되돌림
    world.deployed(world.merge({"maple_mate/bot.py": "3"}), 5, state="failure")
    bad = world.deployed(world.merge({"maple_mate/bot.py": "4"}), 0)
    assert f"`{world.good[:7]}`로 되돌리는 중" in world.fail(bad)
    assert world.files("main") == world.files(world.good)


# ── 되돌리지 않기 ───────────────────────────────────────────────────


@pytest.mark.parametrize(
    "changed",
    [
        {REVISION: "1"},
        {"maple_mate/alembic/env.py": "2"},
        {"maple_mate/alembic/env.py": None},
        {"alembic.ini": "2"},
    ],
)
def test_deploy_with_a_migration_is_left_to_the_owner(world, changed):
    bad = world.deployed(world.merge(changed | {"maple_mate/bot.py": "2"}), 0)
    text = world.fail(bad)
    [name] = changed
    assert f"되돌리지 않음: 마이그레이션이 있어요 (`{Path(name).name}`)" in text
    assert deploy_guard.DB_FIRST in text and world.head == bad


def test_migration_that_came_and_went_still_counts(world):
    """뜨지 못한 배포도 마이그레이션은 적용했을 수 있다."""
    world.deployed(world.merge({REVISION: "1"}), 5, state="failure")
    bad = world.deployed(world.merge({REVISION: None}), 0)
    assert "마이그레이션이 있어요 (`abc_add.py`)" in world.fail(bad)
    assert world.head == bad


def test_migration_inside_a_merge_commit_counts(world):
    """에픽은 머지 커밋으로 main에 들어간다."""
    world.merge({"maple_mate/bot.py": "2"})
    world.git("checkout", "-q", "-b", "epic", world.good)
    path = world.here / REVISION
    path.parent.mkdir(parents=True)
    path.write_text("1")
    world.git("add", "-A")
    world.git("commit", "-q", "-m", "에픽")
    world.git("checkout", "-q", "--detach", "origin/main")
    world.git("merge", "-q", "--no-ff", "-m", "릴리즈", "epic")
    world.git("push", "-q", "origin", "HEAD:main")
    bad = world.deployed(world.head, 0)
    assert "마이그레이션이 있어요 (`abc_add.py`)" in world.fail(bad)
    assert world.head == bad


def test_restored_deploy_that_fails_too_is_not_restored_again(world):
    world.fail(_code_only(world))
    restored = world.deployed(world.head, 0)
    assert "되돌리지 않음: 자동으로 되돌리거나" in world.fail(restored)
    assert world.head == restored


def test_same_change_back_within_a_day_is_not_restored_twice(world):
    world.fail(_code_only(world))
    world.records[-1] = (world.records[-1][0], [("success", NOW - timedelta(hours=3))])
    world.deployed(world.head, 2)
    again = world.deployed(world.merge({"maple_mate/bot.py": "2"}), 0)
    assert "되돌리지 않음: 하루 안에 이미" in world.fail(again)
    assert world.head == again


def test_newer_commit_on_main_wins(world):
    bad = _code_only(world)
    newer = world.merge({"maple_mate/bot.py": "3"})
    assert "되돌리지 않음: 그사이 main이 바뀌었어요" in world.fail(bad)
    assert world.head == newer


def test_main_that_moves_at_the_last_moment_is_not_overwritten(world):
    bad = _code_only(world)
    newer = world.merge({"maple_mate/bot.py": "3"})
    text = world.run("restore", 1, OPS_SHA=bad, OPS_PREVIOUS=world.good)
    assert text.startswith("**되돌리지 못함**") and world.head == newer


@pytest.mark.parametrize("split", [False, True])
@pytest.mark.parametrize("state", ["success", "failure"])
def test_same_version_deployed_again_is_not_restored(world, state, split):
    """변수를 바꾸거나 다시 배포하면 같은 커밋이 또 뜬다. 기록은 하나로 합쳐지거나 둘로 나뉜다."""
    bad = world.deployed(world.merge({"maple_mate/bot.py": "2"}), 0.1, state=state)
    if split:
        world.deployed(bad, 0)
    else:
        world.records[-1][1].append(("success", NOW))
    assert "되돌리지 않음: 같은 버전을 다시 배포한 거라" in world.fail(bad)
    assert world.head == bad


@pytest.mark.parametrize(
    "state",
    [
        {},  # 처음이거나 캐시가 사라졌다
        FINE | {"told": ["response"], "silent": 2},
        FINE | {"told": ["db"]},
        FINE | {"told": ["response"], "turning": {"response": 1}},
        FINE | {"muted": True},  # 고장을 보았지만 알리지 못했다
        FINE | {"silent": 1},
    ],
)
def test_previous_version_that_was_not_fine_is_not_put_back(world, state):
    """고장을 고치려고 내보낸 배포를 고장 난 버전으로 되돌리지 않는다."""
    bad = _code_only(world)
    world.watched.write_text(json.dumps(state))
    assert "되돌리지 않음: 직전 배포가 정상이었다는" in world.fail(bad)
    world.watched.unlink()
    assert "되돌리지 않음: 직전 배포가 정상이었다는" in world.fail(bad)
    assert world.head == bad


def test_previous_version_that_was_up_only_briefly_is_not_put_back(world):
    world.deployed(world.merge({"maple_mate/bot.py": "2"}), 0.9)
    bad = world.deployed(world.merge({"maple_mate/bot.py": "3"}), 0)
    assert "되돌리지 않음: 직전 배포가 정상이었다는" in world.fail(bad)
    assert world.head == bad


def test_another_version_that_came_up_later_is_not_skipped(world):
    """그사이 손으로 되돌렸다. 한 단계 더 앞으로 가지 않는다."""
    world.deployed(world.merge({"maple_mate/bot.py": "2"}), 5)
    bad = world.deployed(world.merge({"maple_mate/bot.py": "3"}), 0.1)
    world.records[1][1].append(("success", NOW))
    assert "되돌리지 않음: 그 뒤에 다른 버전이 떴어요" in world.fail(bad)
    assert world.head == bad


def test_unknown_history_is_not_restored(world):
    bad = _code_only(world)
    del world.records[0]
    assert "직전 배포를 찾지 못했어요" in world.fail(bad)
    world.records = [("0" * 40, world.records[0][1])]
    assert "이 배포의 기록을 찾지 못했어요" in world.fail(bad)
    unreachable = "http://127.0.0.1:9"
    text = world.fail(bad, GITHUB_API_URL=unreachable)
    assert "직전 배포와 비교하지 못했어요" in text
    world.records = [("1" * 40, [("success", NOW - timedelta(hours=9))])]
    world.deployed(bad, 0)
    assert "직전 배포와 비교하지 못했어요" in world.fail(bad)
    assert world.head == bad


@pytest.mark.parametrize("value", ["", "off", "true"])
def test_switched_off_it_only_tells(world, value):
    bad = _code_only(world)
    text = world.fail(bad, OPS_AUTO_RESTORE=value)
    assert f"켜져 있으면 `{world.good[:7]}`로 되돌려요" in text
    assert world.head == bad


@pytest.mark.parametrize("command", ["check", "restore", "restart"])
def test_without_secrets_nothing_happens(world, command):
    bad = _code_only(world)
    world.health = [(503, {})]
    env = {"OPS_SHA": bad, "OPS_PREVIOUS": world.good, "OPS_DISCORD_WEBHOOK": " "}
    assert world.run(command, **env) == ""
    assert (world.asked, world.head) == (0, bad)


# ── 나쁜 배포 ───────────────────────────────────────────────────────


def test_three_errors_in_a_row_are_a_bad_deploy(world):
    bad = _code_only(world)
    looks = [(200, OK), BROKEN, BROKEN, (200, OK), CRASHED, BROKEN, BROKEN, BROKEN]
    world.health = looks
    text = world.run("check", OPS_SHA=bad)
    assert "봇: 응답 코드 500" in text and "로 되돌리는 중" in text
    assert world.asked == len(looks)


SILENT = [
    (CRASHED, "봇: 응답 코드 502"),
    ((504, ""), "봇: 응답 코드 504"),
    ((200, "<html>"), "봇: 응답 없음"),
    ((404, ""), "봇: 응답 코드 404"),
]


@pytest.mark.parametrize(("answer", "problem"), SILENT)
def test_silence_alone_is_only_told(world, answer, problem):
    """까닭이 새 코드인지 알 수 없다."""
    bad = _code_only(world)
    text = world.fail(bad, answer=answer)
    assert problem in text and "되돌리지 않음: 답이 없는 것만으로는" in text
    assert (world.head, world.asked) == (bad, deploy_guard.LOOKS)


@pytest.mark.parametrize(("answer", "problem"), SILENT)
def test_silence_after_railway_gave_up_is_a_bad_deploy(world, answer, problem):
    bad = _code_only(world)
    world.gave_up()
    text = world.fail(bad, answer=answer)
    assert problem in text and f"`{world.good[:7]}`로 되돌리는 중" in text
    assert world.files("main") == world.files(world.good)


def test_failure_that_comes_while_watching_counts(world, monkeypatch):
    bad = _code_only(world)
    look, seen = deploy_guard.look, []

    def later(url):
        seen.append(url)
        if len(seen) == 10:
            world.gave_up()
        return look(url)

    monkeypatch.setattr(deploy_guard, "look", later)
    assert "로 되돌리는 중" in world.fail(bad, answer=CRASHED)
    assert len(seen) == 10


def test_failure_that_comes_after_the_bot_is_back_does_not_count(world, monkeypatch):
    bad = _code_only(world)
    world.health = [*[CRASHED] * 3, (200, OK)]
    look = deploy_guard.look

    def later(url):
        if world.asked == deploy_guard.LOOKS - 1:
            world.gave_up()
        return look(url)

    monkeypatch.setattr(deploy_guard, "look", later)
    assert "답이 없는 것만으로는" in world.run("check", OPS_SHA=bad)


def test_failure_of_another_deploy_or_before_it_came_up_does_not_count(world):
    world.records[0][1].append(("failure", NOW - timedelta(hours=1)))
    bad = world.deployed(world.merge({"maple_mate/bot.py": "2"}), 0)
    world.records[-1][1].append(("failure", NOW - timedelta(minutes=5)))
    assert "답이 없는 것만으로는" in world.fail(bad, answer=CRASHED)
    assert world.head == bad


def test_bot_that_answers_again_is_told_but_not_restored(world):
    """Railway의 기록이 실패여도 봇이 답하면 되돌리지 않는다."""
    bad = _code_only(world)
    world.health = [*[CRASHED] * 3, (200, OK)]
    text = world.run("check", OPS_SHA=bad)
    assert "되돌리지 않음: 답이 없는 것만으로는" in text
    assert "봇: 응답 코드 502 (지금은 답해요)" in text
    world.health = [*[CRASHED] * 18, BROKEN, BROKEN]  # 오류는 두 번뿐이다
    text = world.run("check", OPS_SHA=bad)
    assert "되돌리지 않음: 답이 없는 것만으로는" in text and "지금은" not in text
    world.gave_up()
    world.health = [(200, OK)]
    assert world.run("check", OPS_SHA=bad) == ""
    assert world.head == bad


def test_unreadable_record_is_not_a_failure(world):
    bad = _code_only(world)
    world.gave_up()
    unreachable = {"GITHUB_API_URL": "http://127.0.0.1:9"}
    text = world.fail(bad, answer=CRASHED, **unreachable)
    assert "답이 없는 것만으로는" in text and world.head == bad


@pytest.mark.parametrize(
    "answer",
    [
        (200, OK | {"status": "degraded", "ops_channel": "missing"}),
        (200, OK | {"status": "degraded", "errors": "spike"}),
        (200, OK | {"status": "down", "db": "error"}),
        (200, OK | {"status": "down", "discord": "disconnected"}),
        # 지켜보는 사이 다시 켜졌는데 디스코드가 끊겨 있다
        (503, OK | {"status": "down", "discord": "starting"}),
    ],
)
def test_bot_that_answers_is_not_a_bad_deploy(world, answer):
    """유저별 넥슨 오류나 연결 끊김은 코드를 되돌려도 낫지 않는다. 봇과 `Watch` 가 알린다."""
    world.health = [answer]
    assert world.run("check", OPS_SHA=_code_only(world)) == ""
    assert world.asked == deploy_guard.LOOKS


def test_restored_deploy_that_is_fine_is_told(world):
    world.fail(_code_only(world))
    world.health = [(200, OK)]
    text = world.run("check", OPS_SHA=world.head)
    assert text == f"**복구됨**\n- 배포 `{world.head[:7]}`"


# ── 다시 켜기 ───────────────────────────────────────────────────────


def test_silence_alone_does_not_restart(world):
    assert "다시 켜지 않음: 답이 없는 것만으로는" in world.run("restart")
    assert world.head == world.good


def test_bot_that_answers_with_errors_is_restarted(world):
    assert world.run("restart", OPS_BOT_ERROR="true").endswith("다시 켜는 중")
    assert world.head != world.good


def test_bot_railway_gave_up_on_gets_an_empty_commit_once_a_day(world):
    world.gave_up()
    assert world.run("restart").endswith("다시 켜는 중")
    first = world.deployed(world.head, 0)
    assert first != world.good and world.files(first) == world.files(world.good)
    assert "하루 안에 이미 한 번 다시 켰어요" in world.run("restart")
    # 다시 켠 배포가 나빠도 코드를 되돌리지 않는다
    assert "되돌리지 않음: 자동으로" in world.fail(first)
    assert world.head == first


def test_old_failure_or_one_of_another_deploy_does_not_restart(world):
    """같은 버전이라도 지금 떠 있는 배포가 방금 남긴 실패만 근거다."""
    world.records[-1][1].append(("failure", NOW - timedelta(hours=20)))
    assert "답이 없는 것만으로는" in world.run("restart")
    world.records[-1][1].append(("failure", NOW - timedelta(minutes=20)))
    world.deployed(world.good, 1)  # 그 뒤에 같은 버전을 다시 배포했다
    world.records[0][1].append(("failure", NOW - timedelta(minutes=10)))
    assert "답이 없는 것만으로는" in world.run("restart")
    world.deployed(world.good, 0.1, state="failure")  # 뜨지 못한 배포
    assert "답이 없는 것만으로는" in world.run("restart")
    assert world.head == world.good
    world.records[1][1].append(("failure", NOW - timedelta(minutes=20)))
    assert world.run("restart").endswith("다시 켜는 중")


def test_version_that_never_came_up_is_not_deployed_again(world):
    head = world.deployed(world.merge({"maple_mate/bot.py": "2"}), 0, state="failure")
    assert "main과 마지막에 뜬 버전이 달라요" in world.run("restart")
    assert world.head == head


def test_restart_is_only_told_when_switched_off(world):
    world.gave_up()
    assert "자동 복구가 꺼져 있어요" in world.run("restart", OPS_AUTO_RESTORE="")
    assert world.head == world.good


def test_failed_restart_is_told_and_red(world):
    assert "다시 켜지 못함" in world.run(
        "restart", 1, GITHUB_API_URL="http://x.invalid"
    )


# ── 시험 ────────────────────────────────────────────────────────────


def test_test_run_tells_and_changes_nothing(world):
    bad = _code_only(world)
    text = world.run("check", OPS_TEST="true", OPS_SHA="")
    assert text.startswith("**배포 시험**") and f"`{world.good[:7]}`로" in text
    assert (world.asked, world.head, world.output.exists()) == (0, bad, False)


def test_runs_without_any_package():
    got = subprocess.run(
        [sys.executable, "-S", "-m", "ops.deploy_guard", "check"],
        cwd=ROOT,
        env={},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert (got.returncode, got.stderr) == (0, "")
    assert "건너뜀" in got.stdout


# ── 워크플로 ────────────────────────────────────────────────────────

TEXT = (ROOT / ".github/workflows/deploy-watch.yml").read_text(encoding="utf-8")
FLOW = yaml.safe_load(TEXT)
CHECK, RESTORE = FLOW["jobs"]["check"], FLOW["jobs"]["restore"]


def test_pull_requests_and_other_deployments_cannot_start_it():
    assert set(FLOW[True]) == {"deployment_status", "workflow_dispatch"}
    for part in (
        "github.repository == 'mindongdong/maple-mate'",
        "github.event.deployment_status.state == 'success'",
        f"github.event.deployment.environment == '{ENVIRONMENT}'",
        "github.event.deployment.creator.login == 'railway-app[bot]'",
    ):
        assert part in CHECK["if"]
    assert FLOW["env"]["OPS_ENVIRONMENT"] == ENVIRONMENT
    group = CHECK["concurrency"]["group"]  # 미리보기 배포가 지켜보던 것을 끊지 않게
    assert "deployment.environment" in group and "deployment_status.state" in group
    for job in (CHECK, RESTORE):
        assert job["steps"][0]["with"]["ref"] == "main"
        assert all("${{" not in step.get("run", "") for step in job["steps"])


def test_only_the_restore_job_can_write_and_actions_are_pinned():
    assert FLOW["permissions"] == {"contents": "read"}
    assert CHECK["permissions"] == {"contents": "read", "deployments": "read"}
    assert CHECK["steps"][0]["with"]["persist-credentials"] is False
    assert RESTORE["permissions"] == {"contents": "write"}
    assert "vars.OPS_AUTO_RESTORE == 'on'" in RESTORE["if"]
    # check가 장애 채널에 올리지 못해 실패로 끝나도 돈다
    assert "!cancelled() && needs.check.outputs.previous" in RESTORE["if"]
    for line in re.findall(r"uses: (.*)", TEXT):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", line), line


def test_it_reads_what_the_watch_workflow_saved():
    watch = yaml.safe_load((ROOT / ".github/workflows/watch.yml").read_text("utf-8"))
    save = watch["jobs"]["watch"]["steps"][-1]["with"]
    read, run = CHECK["steps"][1:]
    assert read["with"]["path"] == save["path"]
    assert save["key"].startswith(read["with"]["restore-keys"])
    assert run["env"]["OPS_WATCH_STATE"] == f"{save['path']}/state.json"
