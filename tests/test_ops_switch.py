"""기능 끄기와 공지 (#158) — 끈 것을 확인한 뒤에만 정해 둔 문구를 한 번 올린다. 주소와 토큰은 어디에도 찍지 않는다."""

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

from maple_mate import switches
from ops import switch

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "switch-token-secret"


class _World:
    """가짜 봇(`/ops/switches`)과 가짜 디스코드(`/hook`)."""

    def __init__(self, capsys):
        self.off: set[str] = set()
        self.code, self.applies, self.hook_code = 200, True, 204
        self.lost = False
        self.asked: list[tuple[str, dict | None]] = []
        self.posts: list[dict] = []
        self._capsys = capsys
        world = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                world.asked.append(("GET", None))
                self._switches()

            def do_POST(self):
                data = self.rfile.read(int(self.headers["Content-Length"]))
                body = json.loads(data)
                if self.path.startswith("/hook"):
                    if world.hook_code == 204:
                        world.posts.append(body)
                    return self._reply(world.hook_code, "")
                world.asked.append(("POST", body))
                if world.applies:
                    change = world.off.discard if body["on"] else world.off.add
                    change(body["feature"])
                self._reply(500, "") if world.lost else self._switches()

            def _switches(self):
                assert self.path == "/ops/switches"
                if self.headers["Authorization"] != f"Bearer {TOKEN}":
                    return self._reply(401, "")
                states = {n: {"on": n not in world.off} for n in switches.NAMES}
                self._reply(world.code, json.dumps(states))

            def _reply(self, code, text):
                data = text.encode()
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(
            target=self.server.serve_forever, args=(0.01,), daemon=True
        ).start()
        base = f"http://127.0.0.1:{self.server.server_port}"
        self.env = {
            "OPS_HEALTH_URL": f"{base}/health\n",
            "OPS_SWITCH_TOKEN": f"{TOKEN}\n",
            "OPS_NOTICE_WEBHOOK": f"{base}/hook/secret-token",
        }

    def run(self, feature="news", on=False, reason="장애", **env) -> int:
        given = {
            "FEATURE": feature,
            "TURN": switch.ON if on else switch.OFF,
            "REASON": reason,
        }
        code = switch.main(self.env | given | env)
        self.printed = "".join(self._capsys.readouterr())
        for secret in ("127.0.0.1", "secret-token", TOKEN):
            assert secret not in self.printed
        return code

    @property
    def texts(self) -> list[str]:
        return [body["content"] for body in self.posts]


@pytest.fixture
def world(capsys):
    world = _World(capsys)
    yield world
    world.server.shutdown()
    world.server.server_close()


def test_turns_off_then_tells_once_and_back(world):
    assert world.run("news") == 0
    assert world.off == {"news"}
    assert world.texts == ["소식을 잠시 쉬고 있어요. 고치는 대로 여기에 알릴게요"]
    assert world.posts[0]["allowed_mentions"] == {"parse": []}

    assert world.run("news") == 0  # 이미 꺼져 있다
    assert len(world.posts) == 1 and "이미" in world.printed

    assert [world.run("news", on=True) for _ in range(2)] == [0, 0]
    assert world.off == set()
    assert world.texts[1:] == ["소식이 돌아왔어요"]


def test_reason_is_one_of_two_fixed_words(world):
    assert world.run("compare", reason="넥슨 업데이트") == 0
    assert world.texts == [
        "넥슨 업데이트로 비교를 잠시 쉬고 있어요. 고치는 대로 여기에 알릴게요"
    ]


def test_bot_only_posts_a_notice(world):
    assert world.run("bot") == 0
    assert world.run("bot", on=True) == 0
    assert world.asked == []
    assert world.texts == [
        "메이트가 지금 멈춰 있어요. 고치는 대로 여기에 알릴게요",
        "메이트가 돌아왔어요",
    ]


def test_rerun_does_not_repeat_the_bot_notice(world):
    assert world.run("bot", GITHUB_RUN_ATTEMPT="2") == 1
    assert world.posts == []


@pytest.mark.parametrize(
    "broken",
    [
        lambda w: setattr(w, "code", 500),
        lambda w: setattr(w, "code", 302),  # 토큰을 다른 주소로 들고 가지 않는다
        lambda w: setattr(w, "applies", False),  # 200인데 그대로다
        lambda w: w.env.update(OPS_SWITCH_TOKEN="wrong"),
        lambda w: w.env.update(OPS_HEALTH_URL="http://127.0.0.1:9/health"),
        lambda w: w.env.update(OPS_HEALTH_URL="http://example.invalid/health"),
        lambda w: w.env.update(OPS_HEALTH_URL="https://example.invalid/"),
    ],
)
def test_no_notice_unless_the_switch_is_seen_off(world, broken):
    broken(world)
    assert world.run("news") == 1
    assert world.posts == []


def test_late_answer_is_looked_at_again(world):
    world.lost = True  # 저장은 됐는데 답이 500
    assert world.run("news") == 0
    assert len(world.posts) == 1


def test_failed_notice_is_red_and_says_what_was_done(world):
    world.hook_code = 404
    assert world.run("news") == 1
    assert world.off == {"news"} and "공지" in world.printed


@pytest.mark.parametrize(
    "given",
    [
        {"FEATURE": "everything"},
        {"FEATURE": ""},
        {"TURN": "maybe"},
        {"REASON": "@everyone 보세요"},
    ],
)
def test_unknown_input_does_nothing(world, given):
    assert world.run(**given) == 1
    assert world.asked == [] and world.posts == []


@pytest.mark.parametrize(
    "name", ["OPS_HEALTH_URL", "OPS_SWITCH_TOKEN", "OPS_NOTICE_WEBHOOK"]
)
def test_without_secrets_it_does_nothing(world, name):
    assert world.run(**{name: " "}) == 1
    assert world.asked == [] and world.posts == [] and name in world.printed


def test_names_are_the_bots_switches():
    assert tuple(switch.FEATURES) == switches.NAMES


def test_notices_follow_the_tone_rules():
    texts = [
        switch.notice(feature, on, reason)
        for feature in (*switch.FEATURES, switch.BOT)
        for on in (True, False)
        for reason in switch.REASONS
    ]
    for text in texts:
        assert text.endswith("요") and "니다" not in text, text
        assert not re.search(r"[@<>`/]", text), text


def test_runs_without_any_package():
    got = subprocess.run(
        [sys.executable, "-S", "-m", "ops.switch"],
        cwd=ROOT,
        env={"FEATURE": "news", "TURN": "끄기", "REASON": "장애"},
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert (got.returncode, got.stderr) == (1, "")


# ── 워크플로 ──

TEXT = (ROOT / ".github/workflows/ops-switch.yml").read_text(encoding="utf-8")
FLOW = yaml.safe_load(TEXT)


def test_workflow_takes_only_choices_by_hand():
    assert set(FLOW[True]) == {"workflow_dispatch"}
    inputs = FLOW[True]["workflow_dispatch"]["inputs"]
    assert inputs["feature"]["options"] == [*switch.FEATURES, switch.BOT]
    assert inputs["reason"]["options"] == list(switch.REASONS)
    assert inputs["turn"]["options"] == list(switch.TURNS)
    assert len(inputs) == 3
    assert {spec["type"] for spec in inputs.values()} == {"choice"}


def test_workflow_token_and_actions():
    assert FLOW["permissions"] == {"contents": "read"}
    assert FLOW["concurrency"]["cancel-in-progress"] is False
    (job,) = FLOW["jobs"].values()
    assert "permissions" not in job
    # 배포 기록을 남기면 `Deploy watch`가 그때마다 불린다
    assert job["environment"] == {"name": "ops", "deployment": False}
    checkout, run = job["steps"]
    assert checkout["with"]["persist-credentials"] is False
    assert "${{" not in run["run"]
    for line in re.findall(r"uses: (.*)", TEXT):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", line), line
