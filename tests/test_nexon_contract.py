"""계약 테스트의 오프라인 검증 (#165) — 목록, 판정, 이슈, 공개되는 글, 워크플로. 넥슨을 부르지 않는다."""

from __future__ import annotations

import copy
import io
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import yaml
from PIL import Image

from scripts import contract_issue as issue_script
from tests import nexon_contract as contract
from tests.nexon_contract import (
    BROKEN,
    BY_NAME,
    ENDPOINTS,
    ICON,
    MOTION,
    PASSED,
    UNSEEN,
)

ROOT = Path(__file__).resolve().parents[1]
KEY = "test_비밀키".encode().hex()
MARK = "새면안되는값"

# ── 가짜 넥슨 ───────────────────────────────────────────────────────────────

_SAMPLES = {
    contract.text: MARK,
    contract.integer: 7,
    contract.number: "12",
    contract.rate: "45.23",
    contract.moment: "2026-12-28T00:00+09:00",
    contract.url: f"https://open.api.nexon.com/static/{MARK}?wmotion=W01",
}


def sample(shape):
    """목록의 모양대로 채운 정상 응답."""
    if isinstance(shape, dict):
        return {k.removesuffix("?"): sample(v) for k, v in shape.items()}
    if isinstance(shape, list):
        return [sample(shape[0])]
    return sorted(shape)[0] if isinstance(shape, set) else _SAMPLES[shape]


def good_responses() -> dict[str, dict]:
    data = {e.name: sample(e.fields) for e in ENDPOINTS if e.fields}
    data["character/stat"]["final_stat"] = [
        {"stat_name": name, "stat_value": "100"}
        for name in (
            "전투력",
            "AP 배분 STR",
            "AP 배분 DEX",
            "AP 배분 INT",
            "AP 배분 LUK",
        )
    ]
    data["character/item-equipment"]["item_equipment"][0]["item_equipment_slot"] = (
        "무기"
    )
    data["user/union-raider"]["union_state_stat"] = [MARK]
    for name in ("starforce", "cube", "potential"):
        data[f"history/{name}"]["next_cursor"] = None  # 한 쪽뿐
    return data


def png(side: int = 300) -> bytes:
    out = io.BytesIO()
    Image.new("RGBA", (side, side)).save(out, "PNG")
    return out.getvalue()


class FakeNexon:
    def __init__(self):
        self.data = good_responses()
        self.errors: dict[str, httpx.Response | Exception] = {}
        self.image = httpx.Response(
            200, content=png(), headers={"content-type": "image/png"}
        )
        self.calls: list[httpx.Request] = []

    def error(self, name: str, status: int, code: str) -> None:
        body = {"error": {"name": code, "message": f"{MARK} {KEY}"}}
        self.errors[name] = httpx.Response(status, json=body)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        name = request.url.path.removeprefix("/maplestory/v1/")
        if name.startswith("/static/"):
            name = MOTION if "action" in request.url.params else ICON
        answer = self.errors.get(name)
        if isinstance(answer, Exception):
            raise answer
        if answer is None and name in (MOTION, ICON):
            answer = self.image
        if answer is None:
            return httpx.Response(200, json=self.data[name])
        return httpx.Response(
            answer.status_code, content=answer.content, headers=answer.headers
        )

    async def run(self) -> dict[str, dict]:
        results = await contract.run(
            KEY,
            wait=0,
            throttle=0,
            retry_wait=0,
            transport=httpx.MockTransport(self),
        )
        return {r["name"]: r for r in results}


@pytest.fixture
def nexon() -> FakeNexon:
    return FakeNexon()


# ── 쓰는 엔드포인트 전부 ─────────────────────────────────────────────────────


def test_list_matches_every_endpoint_in_the_bot():
    source = "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "maple_mate").rglob("*.py")
    )
    used = set(re.findall(r"maplestory/v1/([a-z/-]+)", source))
    assert used == {e.name for e in ENDPOINTS} - {MOTION, ICON}
    assert len(BY_NAME) == len(ENDPOINTS)


async def test_every_endpoint_is_called_and_a_good_answer_passes(nexon):
    results = await nexon.run()
    assert {n: r for n, r in results.items() if r["status"] != PASSED} == {}
    called = {r.url.path.removeprefix("/maplestory/v1/") for r in nexon.calls}
    assert {e.name for e in ENDPOINTS} - {MOTION, ICON} <= called
    images = [r for r in nexon.calls if r.url.path.startswith("/static/")]
    assert len(images) == 2
    assert all("x-nxopen-api-key" not in r.headers for r in images)


# 예시를 줄여 적었거나 값을 지어낸 문서
_SHORT_EXAMPLES = {
    "character/stat",
    "character/hyper-stat",
    "character/item-equipment",
    "character/pet-equipment",
    "character/hexamatrix-stat",
    "user/union-raider",
    "scheduler/character-state",
}


def test_list_agrees_with_the_examples_in_the_api_docs():
    docs = "\n".join(
        p.read_text(encoding="utf-8") for p in (ROOT / "docs/api").glob("*.md")
    )
    examples = dict(
        re.findall(
            r"\n## GET `maplestory/v1/([\w/-]+)`(?:(?!\n## GET).)*?```json\n(.*?)```",
            docs,
            re.S,
        )
    )
    for endpoint in ENDPOINTS:
        if endpoint.fields:
            problems, _ = contract.check_response(
                endpoint, json.loads(examples[endpoint.name])
            )
            assert not problems or endpoint.name in _SHORT_EXAMPLES, endpoint.name
            assert not [p for p in problems if "형식" in p], endpoint.name


# ── 필드 ────────────────────────────────────────────────────────────────────


def spots(shape, path=()):
    """목록에 적힌 필드의 자리 전부: (자리, 비어도 되는지, 모양)."""
    if isinstance(shape, list):
        yield from spots(shape[0], (*path, 0))
    elif isinstance(shape, dict):
        for key, inner in shape.items():
            here = (*path, key.removesuffix("?"))
            yield here, key.endswith("?"), inner
            yield from spots(inner, here)


def put(data, path, value):
    *way, last = path
    for step in way:
        data = data[step]
    if value is KeyError:
        del data[last]
    else:
        data[last] = value


@pytest.mark.parametrize("name", [e.name for e in ENDPOINTS if e.fields])
def test_a_changed_field_breaks_and_an_optional_one_may_be_empty(name):
    endpoint, good = BY_NAME[name], good_responses()[name]

    def problems(path, value):
        data = copy.deepcopy(good)
        put(data, path, value)
        return contract.check_response(endpoint, data)[0]

    assert contract.check_response(endpoint, good) == ([], [])
    for path, optional, shape in spots(endpoint.fields):
        where = ".".join(str(p) for p in path).replace(".0", "[]")
        wrong = [1] if isinstance(shape, dict) else {"x": 1}
        assert f"{where}: 필드 없음" in problems(path, KeyError)
        assert f"{where}: 형식이 다름" in problems(path, wrong)
        assert bool(problems(path, None)) is not optional, where
        if isinstance(shape, set):
            assert problems(path, MARK) == [f"{where}: 모르는 값"]
    assert contract.check_response(endpoint, [])[0] == ["응답: 형식이 다름"]


@pytest.mark.parametrize("name", ["character/stat", "character/item-equipment"])
def test_named_entries_the_bot_looks_up_must_exist(name):
    data = good_responses()[name]
    listed = next(iter(k for k in ("final_stat", "item_equipment") if k in data))
    data[listed][0] = {**data[listed][0], "stat_name": "?", "item_equipment_slot": "?"}
    ((problem,), _) = contract.check_response(BY_NAME[name], data)
    assert problem.startswith(f"{listed}: `") and problem.endswith("없음")


def test_union_state_may_come_under_either_name():
    data = good_responses()["user/union-raider"]
    data["union_occupied_stat"] = data.pop("union_state_stat")
    assert contract.check_response(BY_NAME["user/union-raider"], data)[0] == []
    del data["union_occupied_stat"]
    assert len(contract.check_response(BY_NAME["user/union-raider"], data)[0]) == 1


def test_an_empty_list_passes_with_a_note():
    data = {**good_responses()["character/hexamatrix"]}
    data["character_hexa_core_equipment"] = []
    assert contract.check_response(BY_NAME["character/hexamatrix"], data) == (
        [],
        ["character_hexa_core_equipment"],
    )


# ── 판정 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "code", "verdict"),
    [
        (400, "OPENAPI00003", BROKEN),
        (400, "OPENAPI00004", BROKEN),
        (400, "OPENAPI00006", BROKEN),
        (403, "OPENAPI00002", BROKEN),
        (400, "OPENAPI00005", BROKEN),
        (400, "OPENAPI00012", BROKEN),
        (404, MARK, BROKEN),
        (410, MARK, BROKEN),
        (418, MARK, BROKEN),
        (500, "OPENAPI00001", UNSEEN),
        (502, MARK, UNSEEN),
        (429, "OPENAPI00007", UNSEEN),
        (429, MARK, UNSEEN),
        (400, "OPENAPI00009", UNSEEN),
        (400, "OPENAPI00010", UNSEEN),
        (503, "OPENAPI00011", UNSEEN),
    ],
)
async def test_error_verdicts(nexon, status, code, verdict):
    nexon.error("character/set-effect", status, code)
    results = await nexon.run()
    found = results.pop("character/set-effect")
    assert found["status"] == verdict
    assert found["kind"] == (contract.CONTRACT if verdict == BROKEN else None)
    assert MARK not in str(found)
    assert {r["status"] for r in results.values()} == {PASSED}


async def test_no_answer_and_non_json_are_not_broken(nexon):
    nexon.errors["notice"] = httpx.ConnectTimeout(MARK)
    nexon.errors["character/skill"] = httpx.Response(200, text=f"<html>{MARK}")
    results = await nexon.run()
    assert results["notice"]["status"] == UNSEEN
    assert results["character/skill"]["status"] == UNSEEN


@pytest.mark.parametrize("code", ["OPENAPI00002", "OPENAPI00005"])
async def test_a_refused_key_stops_after_the_first_call(nexon, code):
    nexon.error("character/list", 400, code)
    results = await nexon.run()
    found = results.pop("character/list")
    assert (found["status"], found["kind"]) == (BROKEN, contract.KEY)
    assert {r["status"] for r in results.values()} == {UNSEEN}
    assert len(nexon.calls) == 2  # 처음과 다시 한 번


async def test_a_broken_list_still_checks_what_needs_no_character(nexon):
    nexon.data["character/list"] = {"account_list": []}
    results = await nexon.run()
    assert results["character/list"]["status"] == BROKEN
    assert results["character/stat"]["status"] == UNSEEN
    assert results["notice"]["status"] == PASSED


async def test_scheduler_without_a_login_record_is_not_broken(nexon):
    nexon.error("scheduler/character-state", 400, "OPENAPI00003")
    assert (await nexon.run())["scheduler/character-state"]["status"] == UNSEEN
    nexon.error("scheduler/character-state", 400, "OPENAPI00004")
    assert (await nexon.run())["scheduler/character-state"]["status"] == BROKEN


async def test_no_guild_and_no_event_are_not_broken(nexon):
    nexon.data["character/basic"]["character_guild_name"] = None
    nexon.data["notice-event"]["event_notice"] = []
    results = await nexon.run()
    for name in ("guild/id", "guild/basic", "notice-event/detail"):
        assert results[name]["status"] == UNSEEN
    assert results["notice-event"]["status"] == PASSED


async def test_guild_failure_belongs_to_the_call_that_failed(nexon):
    nexon.data["guild/id"] = {}
    results = await nexon.run()
    assert results["guild/id"]["detail"] == ["oguild_id: 필드 없음"]
    assert results["guild/basic"]["status"] == UNSEEN


async def test_history_looks_back_until_a_record_appears(nexon):
    empty = {"next_cursor": None, "cube_history": []}
    record = nexon.data["history/cube"]
    nexon.data["history/cube"] = empty
    results = await nexon.run()
    assert results["history/cube"]["status"] == UNSEEN
    days = [r.url.params["date"] for r in nexon.calls if "cube" in r.url.path]
    assert len(set(days)) == len(days) == contract.HISTORY_DAYS

    record["cube_history"][0]["item_upgrade_result"] = MARK

    def later(request):
        old = request.url.path.endswith("cube") and request.url.params["date"] < days[2]
        nexon.data["history/cube"] = record if old else empty
        return FakeNexon.__call__(nexon, request)

    results = await contract.run(
        KEY, wait=0, throttle=0, transport=httpx.MockTransport(later)
    )
    (cube,) = [r for r in results if r["name"] == "history/cube"]
    assert cube["detail"] == ["cube_history[].item_upgrade_result: 모르는 값"]


async def test_ocid_must_be_the_one_in_the_list(nexon):
    nexon.data["id"]["ocid"] = f"{MARK}2"
    found = (await nexon.run())["id"]
    assert found["status"] == BROKEN and MARK not in str(found)


async def test_the_main_server_character_is_chosen(nexon):
    def character(world, level, ocid):
        row = nexon.data["character/list"]["account_list"][0]["character_list"][0]
        return {**row, "world_name": world, "character_level": level, "ocid": ocid}

    nexon.data["character/list"]["account_list"][0]["character_list"] = [
        character("챌린저스3", 290, "season"),
        character("스카니아", 200, "alt"),
        character("스카니아", 285, "main"),
    ]
    await nexon.run()
    assert {r.url.params["ocid"] for r in nexon.calls if "ocid" in r.url.params} == {
        "main"
    }


@pytest.mark.parametrize(
    ("answer", "verdict"),
    [
        (httpx.Response(404), BROKEN),
        (httpx.Response(503), UNSEEN),
        (httpx.ReadTimeout(MARK), UNSEEN),
        (
            httpx.Response(200, content=b"x", headers={"content-type": "image/png"}),
            BROKEN,
        ),
    ],
)
async def test_image_verdicts(nexon, answer, verdict):
    nexon.errors = {MOTION: answer, ICON: answer}
    results = await nexon.run()
    assert {results[MOTION]["status"], results[ICON]["status"]} == {verdict}


async def test_character_image_size(nexon):
    nexon.errors[MOTION] = httpx.Response(
        200, content=png(96), headers={"content-type": "image/png"}
    )
    assert (await nexon.run())[MOTION]["status"] == BROKEN


async def test_a_break_that_recovers_is_not_a_break(nexon):
    def flaky(request):
        first = [r for r in nexon.calls if r.url.path.endswith("/list")][1:] == []
        response = nexon(request)
        if first and request.url.path.endswith("/set-effect"):
            return httpx.Response(200, json={})
        return response

    results = await contract.run(
        KEY, wait=0, throttle=0, transport=httpx.MockTransport(flaky)
    )
    assert {r["status"] for r in results} == {PASSED}
    assert len([r for r in nexon.calls if r.url.path.endswith("/list")]) == 2


# ── 이슈 ────────────────────────────────────────────────────────────────────

RUN = "https://github.com/mindongdong/maple-mate/actions/runs/1"
NOW, LATER = "2027-01-14 12:20", "2027-01-15 12:20"


def report(**statuses) -> list[dict]:
    """엔드포인트 이름의 `/`를 `__`로 적는다. 적지 않은 것은 통과."""
    changed = {name.replace("__", "/"): status for name, status in statuses.items()}
    results = []
    for e in ENDPOINTS:
        status = changed.get(e.name, PASSED)
        results.append(
            {
                "name": e.name,
                "used": e.used,
                "status": status,
                "kind": contract.CONTRACT if status == BROKEN else None,
                "detail": [] if status == PASSED else ["x: 필드 없음"],
            }
        )
    return results


def opened(results) -> dict:
    ((kind, sent),) = issue_script.decide(None, results, NOW, RUN)
    assert (kind, sent["title"]) == ("open", "넥슨 계약 테스트 실패")
    return {"number": 5, "body": sent["body"]}


def test_a_break_opens_one_issue():
    body = opened(report(character__stat=BROKEN))["body"]
    assert '<!-- contract {"character/stat": "계약"} -->' in body
    assert "x: 필드 없음" in body and BY_NAME["character/stat"].used in body
    assert RUN in body and NOW in body


def test_nothing_happens_without_a_break():
    assert issue_script.decide(None, report(notice=UNSEEN), NOW, RUN) == []


def test_the_same_break_only_rewrites_the_body():
    results = report(character__stat=BROKEN)
    ((kind, sent),) = issue_script.decide(opened(results), results, LATER, RUN)
    assert kind == "edit"
    assert f"처음 깨진 때: {NOW}" in sent["body"]
    assert f"마지막 확인: {LATER}" in sent["body"]


def test_a_different_break_adds_one_comment():
    before = opened(report(character__stat=BROKEN))
    actions = issue_script.decide(before, report(notice=BROKEN), LATER, RUN)
    assert [kind for kind, _ in actions] == ["edit", "comment"]
    comment = actions[1][1]["body"]
    assert "notice" in comment and "character/stat" in comment


def test_maintenance_does_not_close_the_issue():
    before = opened(report(character__stat=BROKEN))
    results = report(character__stat=UNSEEN, notice=UNSEEN)
    ((kind, sent),) = issue_script.decide(before, results, LATER, RUN)
    assert kind == "edit" and '{"character/stat": "계약"}' in sent["body"]


def test_recovery_closes_with_one_comment():
    before = opened(report(character__stat=BROKEN))
    actions = issue_script.decide(before, report(notice=UNSEEN), LATER, RUN)
    assert [kind for kind, _ in actions] == ["comment", "close"]


def test_a_missing_report_is_a_failure_of_the_run_itself():
    issue = opened(None)
    assert '{"계약 테스트": "실행"}' in issue["body"]
    assert "NEXON_CONTRACT_KEY" in issue["body"]
    before = opened(report(character__stat=BROKEN))
    edit, _ = issue_script.decide(before, None, LATER, RUN)
    assert '{"character/stat": "계약", "계약 테스트": "실행"}' in edit[1]["body"]
    assert [k for k, _ in issue_script.decide(issue, report(), LATER, RUN)][-1] == (
        "close"
    )


def fake_gh(monkeypatch, issues):
    sent = []

    def run(command, **kwargs):
        assert command[:2] == ["gh", "api"]
        body = kwargs.get("input")
        sent.append((command[2:], json.loads(body) if body else None))
        out = "" if body else "\n".join(json.dumps(i) for i in issues)
        return subprocess.CompletedProcess(command, 0, stdout=out)

    monkeypatch.setattr(issue_script.subprocess, "run", run)
    return sent


def sync(monkeypatch, results):
    monkeypatch.setenv("GITHUB_REPOSITORY", "mindongdong/maple-mate")
    monkeypatch.setenv("RUN_URL", RUN)
    monkeypatch.setenv("RESULT", json.dumps(results) if results else "")
    assert issue_script.main(["sync"]) == 0


@pytest.mark.parametrize(
    "other",
    [
        {"login": "someone", "title": "넥슨 계약 테스트 실패", "pr": False},
        {"login": "github-actions[bot]", "title": "다른 제목", "pr": False},
        {"login": "github-actions[bot]", "title": "넥슨 계약 테스트 실패", "pr": True},
    ],
)
def test_only_our_own_issue_is_touched(monkeypatch, other):
    sent = fake_gh(monkeypatch, [{"number": 9, "body": "", **other}])
    sync(monkeypatch, report(notice=BROKEN))
    assert [args[:3] for args, body in sent if body] == [
        ["-X", "POST", "repos/mindongdong/maple-mate/issues"]
    ]
    sent.clear()
    sync(monkeypatch, report())
    assert not [body for _, body in sent if body]


def test_our_issue_is_closed_in_place(monkeypatch):
    ours = opened(report(notice=BROKEN)) | {
        "login": "github-actions[bot]",
        "title": "넥슨 계약 테스트 실패",
        "pr": False,
    }
    sent = fake_gh(monkeypatch, [ours])
    sync(monkeypatch, report())
    writes = [(args[1:3], body) for args, body in sent if body]
    issue = "repos/mindongdong/maple-mate/issues/5"
    assert [where for where, _ in writes] == [
        ["POST", f"{issue}/comments"],
        ["PATCH", issue],
    ]
    assert writes[1][1] == {"state": "closed", "state_reason": "completed"}


def test_summary_ends_with_the_counts(tmp_path, capsys):
    path = tmp_path / "contract.json"
    path.write_text(json.dumps(report(notice=UNSEEN)), encoding="utf-8")
    assert issue_script.main(["summary", str(path)]) == 0
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert last == f"통과 {len(ENDPOINTS) - 1} · 깨짐 0 · 확인 못 함 1"
    path.write_text(json.dumps(report(notice=BROKEN)), encoding="utf-8")
    assert issue_script.main(["summary", str(path)]) == 1
    assert issue_script.main(["summary", str(tmp_path / "none.json")]) == 1


# ── 공개되는 글 ─────────────────────────────────────────────────────────────

WORKFLOW = (ROOT / ".github/workflows/nexon-contract.yml").read_text(encoding="utf-8")
JOBS = yaml.safe_load(WORKFLOW)["jobs"]
PYTEST = next(s["run"] for s in JOBS["check"]["steps"] if "pytest" in s.get("run", ""))

# 워크플로가 쓰는 pytest 인자 그대로, 가짜 넥슨을 붙여 돌린다
_RUNNER = """
import sys
import httpx, pytest
from tests import nexon_contract as contract
from tests.test_nexon_contract import FakeNexon, spoil

fake, run = spoil(FakeNexon(), sys.argv[1]), contract.run

async def patched(key, *, wait):
    if sys.argv[1] == "crash":
        raise RuntimeError(key)
    return await run(key, wait=0, throttle=0, retry_wait=0,
                     transport=httpx.MockTransport(fake))

contract.run = patched
sys.exit(pytest.main(sys.argv[2:]))
"""


def spoil(nexon: FakeNexon, how: str) -> FakeNexon:
    """값마다 표식이 든 채로 깨뜨린다."""
    for name in nexon.data:
        if how == "errors" and name != "character/list":
            nexon.error(name, 400, f"OPENAPI00004{MARK}")
        elif how == "values":
            for path, _, shape in spots(BY_NAME[name].fields):
                if isinstance(shape, set):
                    put(nexon.data[name], path, MARK)
        elif how == "shapes" and name not in ("character/list", "character/basic"):
            nexon.data[name] = {MARK: MARK} if "/" in name else [MARK]
    return nexon


@pytest.mark.parametrize("how", ["values", "errors", "shapes", "crash"])
def test_nothing_private_reaches_the_public_log_or_issue(tmp_path, how):
    path = tmp_path / "contract.json"
    args = shlex.split(PYTEST)
    assert args[:3] == ["uv", "run", "pytest"]
    done = subprocess.run(
        [sys.executable, "-c", _RUNNER, how, "-p", "no:cacheprovider", *args[3:]],
        cwd=ROOT,
        env={**os.environ, "NEXON_CONTRACT_KEY": KEY, "CONTRACT_REPORT": str(path)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1, done.stdout
    public = done.stdout + done.stderr
    if how == "crash":
        assert not path.exists()
    else:
        results = json.loads(path.read_text(encoding="utf-8"))
        assert BROKEN in {r["status"] for r in results}
        public += path.read_text(encoding="utf-8") + issue_script.summary(results)
        public += opened(results)["body"]
    for secret in (MARK, KEY, "static/"):
        assert secret not in public
        assert json.dumps(secret).strip('"') not in public


def test_without_a_key_nothing_is_called_and_no_report_is_written(tmp_path):
    path = tmp_path / "contract.json"
    env = {**os.environ, "NEXON_CONTRACT_KEY": "", "CONTRACT_REPORT": str(path)}
    done = subprocess.run(
        [sys.executable, "-m", "pytest", *shlex.split(PYTEST)[3:]],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0 and f"{len(ENDPOINTS)} skipped" in done.stdout
    assert not path.exists()


# ── 워크플로 ────────────────────────────────────────────────────────────────


def test_workflow_runs_daily_and_never_for_pull_requests():
    on = yaml.safe_load(WORKFLOW)[True]  # YAML 1.1 은 on 을 참으로 읽는다
    assert set(on) == {"schedule", "workflow_dispatch", "push"}
    ((minute, hour, *rest),) = [s["cron"].split() for s in on["schedule"]]
    assert minute.isdigit() and hour.isdigit() and rest == ["*", "*", "*"]
    assert not on["workflow_dispatch"]  # 입력을 받지 않는다
    assert on["push"]["branches"] == ["renewal", "epic/*"]
    for path in on["push"]["paths"]:
        assert any(ROOT.glob(path)), path


def test_the_key_and_the_issue_permission_never_meet():
    assert yaml.safe_load(WORKFLOW)["permissions"] == {"contents": "read"}
    assert set(JOBS) == {"check", "report"}
    assert "permissions" not in JOBS["check"]
    assert JOBS["report"]["permissions"] == {"contents": "read", "issues": "write"}
    assert re.findall(r"secrets\.\w+", WORKFLOW) == ["secrets.NEXON_CONTRACT_KEY"]
    assert "secrets." not in yaml.safe_dump(JOBS["report"])
    assert "github.token" not in yaml.safe_dump(JOBS["check"])
    (step,) = [s for s in JOBS["check"]["steps"] if "NEXON_CONTRACT_KEY" in str(s)]
    assert step["run"] == PYTEST


def test_issues_are_written_only_from_main_even_when_the_check_fails():
    assert JOBS["report"]["needs"] == "check"
    assert JOBS["report"]["if"] == "!cancelled() && github.ref == 'refs/heads/main'"


def test_workflow_runs_only_pinned_actions_and_repository_code():
    for line in re.findall(r"uses: (.*)", WORKFLOW):
        assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}  # v\d+\.\d+\.\d+", line), line
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    steps = [step for job in JOBS.values() for step in job["steps"]]
    for step in steps:
        assert "${{" not in step.get("run", "")  # 값은 환경 변수로만 넘긴다
        assert "continue-on-error" not in step
        if "uses" in step:
            assert step["uses"] in ci
        if step.get("uses", "").startswith("actions/checkout@"):
            assert step["with"] == {"persist-credentials": False}
