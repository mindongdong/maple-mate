"""밖의 감시 (#155) — 봇이 답하지 못할 때 웹후크로 한 번, 돌아오면 한 번 알린다. 주소는 어디에도 찍지 않는다."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
import yaml

from maple_mate.error_log import watch as bot_watch
from ops import watch

ROOT = Path(__file__).resolve().parents[1]
PRIVATE = "손가락"  # 응답 본문에만 있는 글
OK = {
    "status": "ok",
    "db": "ok",
    "discord": "ok",
    "nexon": {"state": "ok", "checked_at": None},
    "jobs": {},
    "errors": "ok",
    "ops_channel": "ok",
    "note": PRIVATE,
}
DB_DOWN = OK | {"status": "down", "db": "error"}


class _World:
    """가짜 봇(`/health`)과 가짜 디스코드(`/hook`). `answers`는 차례로 쓰고 마지막 것을 되풀이한다."""

    def __init__(self, tmp_path: Path, capsys):
        self.answers: list[tuple[int, object]] = [(200, OK)]
        self.asked, self.posts, self.hook_code = 0, [], 204
        self.state, self.output = tmp_path / ".watch/state.json", tmp_path / "out"
        self._capsys = capsys
        world = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                code, body = world.answers[min(world.asked, len(world.answers) - 1)]
                world.asked += 1
                self._reply(code, body if isinstance(body, str) else json.dumps(body))

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                if world.hook_code == 204:
                    world.posts.append((dict(self.headers), json.loads(data)))
                self._reply(world.hook_code, "")

            def _reply(self, code, text):
                data = text.encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        ).start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {
            "OPS_HEALTH_URL": f"{self.base}/health\n",  # 붙여 넣다 딸려 온 줄바꿈
            "OPS_DISCORD_WEBHOOK": f"{self.base}/hook/secret-token",
            "GITHUB_OUTPUT": str(self.output),
        }

    def run(self, *answers, **env) -> int:
        """워크플로 실행 한 번."""
        if answers:
            self.answers, self.asked = list(answers), 0
        code = watch.main([str(self.state)], self.env | env)
        self.printed = "".join(self._capsys.readouterr())
        for secret in ("127.0.0.1", "secret-token", PRIVATE):
            assert secret not in self.printed
        return code

    @property
    def texts(self) -> list[str]:
        return [body["content"] for _, body in self.posts]


@pytest.fixture
def world(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(watch, "WAIT", 0)
    world = _World(tmp_path, capsys)
    yield world
    world.server.shutdown()
    world.server.server_close()


# ── 알리는 때 ───────────────────────────────────────────────────────


def test_healthy_bot_is_silent(world):
    assert [world.run(), world.run()] == [0, 0]
    assert world.posts == [] and world.printed == "정상\n"


@pytest.mark.parametrize(
    ("answer", "text"),
    [
        ((503, DB_DOWN), "봇: 응답 코드 503"),
        ((404, "Application not found"), "봇: 응답 코드 404"),
        ((200, "<html>"), "봇: 응답 없음"),
        ((200, {"hello": 1}), "봇: 응답 없음"),
        ((200, DB_DOWN), "DB: 조회 실패"),
        (
            (200, OK | {"status": "down", "discord": "disconnected"}),
            "디스코드: 연결 끊김",
        ),
        (
            (200, OK | {"status": "degraded", "ops_channel": "missing"}),
            "장애 채널: `ADMIN_CHANNEL_ID`의 채널을 찾지 못함",
        ),
        (
            (200, OK | {"status": "degraded", "ops_channel": "forbidden"}),
            "장애 채널: 봇의 채널 권한 부족",
        ),
        ((200, DB_DOWN | {"db": PRIVATE}), "DB: 모르는 값"),
    ],
)
def test_trouble_is_told_once_and_the_run_stays_green(world, answer, text):
    assert [world.run(answer) for _ in range(4)] == [0] * 4
    assert world.texts == [f"**문제 발생**\n- {text}"]


def test_no_answer_then_back(world):
    dead = {"OPS_HEALTH_URL": "http://127.0.0.1:9/health"}  # 아무도 듣지 않는 포트
    assert [world.run(**dead) for _ in range(3)] == [0] * 3
    assert world.texts == ["**문제 발생**\n- 봇: 응답 없음"]

    world.run()
    assert len(world.posts) == 1  # 잠깐 답한 것일 수 있다
    world.run()
    world.run()
    assert world.texts[1:] == ["**복구됨**\n- 봇"]


def test_what_the_bot_tells_itself_is_left_to_the_bot(world):
    nexon = {"nexon": {"state": "rejected", "checked_at": None}}
    world.run((200, OK | nexon | {"status": "degraded", "errors": "spike"}))
    assert world.posts == []


def test_older_bot_without_the_new_fields_is_fine(world):
    old = {k: v for k, v in OK.items() if k not in ("errors", "ops_channel")}
    world.run((200, old))
    assert world.posts == [] and world.printed == "정상\n"


def test_words_are_the_same_as_the_bots():
    """`ops` 는 `maple_mate` 를 가져오지 않아 같은 말을 따로 둔다. 한쪽만 바뀌면 여기서 걸린다."""
    assert watch.NAMES.items() <= bot_watch.NAMES.items()
    for item, words in watch.PROBLEMS.items():
        for value in [*bot_watch._PROBLEMS[item], *words, "ok", "unknown", None, "?"]:
            body = {item: value}
            assert watch.readings(body)[item] == bot_watch.readings(body)[item], value


def test_a_blink_inside_one_run_is_not_trouble(world):
    world.run((503, {}), (503, {}), (200, OK))
    assert world.posts == [] and world.asked == 3


# ── 웹후크 ──────────────────────────────────────────────────────────


def test_post_pings_nobody_and_is_not_blocked_by_discord(world):
    world.run((200, DB_DOWN))
    ((headers, body),) = world.posts
    assert body["allowed_mentions"] == {"parse": []}
    assert headers["User-Agent"].startswith("DiscordBot (")


def test_failed_post_is_retried_and_turns_red_only_once(world):
    world.hook_code = 404
    assert [world.run((200, DB_DOWN)) for _ in range(3)] == [1, 0, 0]
    world.hook_code = 204
    assert [world.run(), world.run()] == [0, 0]
    assert world.texts == ["**문제 발생**\n- DB: 조회 실패"]
    # 다음에 또 막히면 다시 빨개진다
    world.hook_code = 404
    assert [world.run((200, OK)) for _ in range(3)] == [0, 1, 0]


@pytest.mark.parametrize("answer", [(200, OK), (200, DB_DOWN)])
def test_test_post_ignores_the_state(world, answer):
    assert world.run(answer, OPS_TEST="true") == 0
    assert world.texts == [watch.TEST]
    assert world.asked == 0 and not world.state.exists()


def test_mistyped_addresses_do_not_reach_the_log(world):
    # urllib 의 오류 글에는 주소가 그대로 들어 있다
    assert world.run(OPS_HEALTH_URL="secret-token/health") == 0
    assert world.texts == ["**문제 발생**\n- 봇: 응답 없음"]
    assert world.run(OPS_TEST="true", OPS_DISCORD_WEBHOOK="hook/secret-token") == 1


def test_failed_test_post_is_red(world):
    world.hook_code = 401
    assert world.run(OPS_TEST="true") == 1


@pytest.mark.parametrize("test", ["", "true"])
@pytest.mark.parametrize("value", ["", "  "])
def test_without_secrets_it_skips_and_stays_green(world, test, value):
    names = ["OPS_DISCORD_WEBHOOK"] + ([] if test else ["OPS_HEALTH_URL"])
    for name in names:
        assert world.run((200, DB_DOWN), OPS_TEST=test, **{name: value}) == 0
        assert "건너뜀" in world.printed and name in world.printed
    assert world.asked == 0 and world.posts == [] and not world.state.exists()


# ── 상태 파일 ───────────────────────────────────────────────────────


def test_state_is_saved_only_when_it_changes(world):
    world.run()
    world.run()
    assert world.output.read_text() == "changed=true\n"  # 처음 한 번
    world.run((200, DB_DOWN))
    world.run()
    assert world.output.read_text() == "changed=true\n" * 2


@pytest.fixture
def restarts(world):
    """한 번 돌 때마다 다시 켜기를 불렀는지."""

    def run(*answers) -> list[bool]:
        called = []
        for answer in answers:
            world.output.write_text("")
            assert world.run(answer) == 0
            called.append("restart=true" in world.output.read_text())
        return called

    return run


GONE, ALIVE = (502, ""), (200, OK)


def test_silent_bot_is_restarted_once_on_the_third_run(restarts):
    assert restarts(*[GONE] * 6) == [False, False, True, False, False, False]


def test_restart_needs_three_in_a_row_and_a_told_recovery_starts_over(restarts):
    assert not any(restarts(GONE, GONE, ALIVE, GONE, GONE, ALIVE, ALIVE))
    assert restarts(GONE, GONE, GONE, ALIVE, GONE, GONE, GONE)[3:] == [False] * 4
    restarts(ALIVE, ALIVE)  # 복구를 알렸다
    assert restarts(GONE, GONE, GONE) == [False, False, True]


@pytest.mark.parametrize(
    ("answer", "error"),
    [(GONE, False), ((503, ""), False), ((504, ""), False), ((500, ""), True)],
)
def test_the_restart_is_told_who_answered(world, restarts, answer, error):
    """502, 503, 504는 답하지 않는 봇 대신 Railway의 입구도 보낸다."""
    assert restarts(answer, answer, answer)[-1]
    assert ("bot_error=true" in world.output.read_text()) is error


def test_answering_bot_is_never_restarted(restarts):
    """DB나 디스코드가 끊긴 봇은 다시 켜도 낫지 않는다."""
    assert not any(restarts(*[(200, DB_DOWN)] * 5))


def test_restart_does_not_depend_on_the_channel(world):
    world.hook_code = 404
    for _ in range(3):
        world.output.write_text("")
        world.run(GONE)
    assert "restart=true" in world.output.read_text()


def test_broken_state_file_starts_over(world):
    world.state.parent.mkdir()
    world.state.write_text("{")
    assert world.run((200, DB_DOWN)) == 0
    assert len(world.posts) == 1


def test_runs_without_any_package():
    got = subprocess.run(
        [sys.executable, "-S", "-m", "ops.watch", "state.json"],
        cwd=ROOT,
        env={},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert (got.returncode, got.stderr) == (0, "")
    assert "건너뜀" in got.stdout


# ── 워크플로 ────────────────────────────────────────────────────────

TEXT = (ROOT / ".github/workflows/watch.yml").read_text(encoding="utf-8")
FLOW = yaml.safe_load(TEXT)
JOB = FLOW["jobs"]["watch"]


def test_secrets_are_out_of_reach_of_pull_requests():
    # 남의 PR의 코드가 비밀과 함께 도는 길: pull_request_target, workflow_run, push
    assert set(FLOW[True]) == {"schedule", "workflow_dispatch"}  # `on`은 YAML의 참
    assert JOB["if"] == "github.repository == 'mindongdong/maple-mate'"
    using = [step for step in JOB["steps"] if "secrets." in json.dumps(step)]
    assert [step.get("id") for step in using] == ["watch"]
    assert "secrets." not in json.dumps(FLOW.get("env", {}) | JOB.get("env", {}))
    assert "${{" not in using[0]["run"]


def test_token_is_read_only_and_actions_are_pinned():
    assert FLOW["permissions"] == {"contents": "read"} and "permissions" not in JOB
    uses = re.findall(r"uses: (.*)", TEXT)
    assert len(uses) == 4
    for line in uses:
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", line), line
    assert JOB["steps"][0]["with"]["persist-credentials"] is False


def test_only_the_restart_job_can_write_to_main():
    restart = FLOW["jobs"]["restart"]
    assert restart["permissions"] == {"contents": "write", "deployments": "read"}
    assert "needs.watch.outputs.restart == 'true'" in restart["if"]
    for name in ("restart", "bot_error"):
        assert JOB["outputs"][name] == f"${{{{ steps.watch.outputs.{name} }}}}"
    given = restart["steps"][1]["env"]["OPS_BOT_ERROR"]
    assert given == "${{ needs.watch.outputs.bot_error }}"
    assert restart["steps"][0]["with"]["ref"] == "main"
    assert "OPS_HEALTH_URL" not in json.dumps(restart)


def test_state_survives_a_red_run_and_runs_do_not_overlap():
    restore, run, save = JOB["steps"][1:]
    assert save["if"].startswith("always() && steps.watch.outputs.changed")
    assert restore["with"]["key"] == save["with"]["key"]
    assert save["with"]["key"].startswith(restore["with"]["restore-keys"])
    assert run["run"].split()[-1].startswith(save["with"]["path"] + "/")
    assert FLOW["concurrency"]["cancel-in-progress"] is False
