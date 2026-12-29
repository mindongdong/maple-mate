"""장애 대응 (#158) — 이어진 고장을 이슈 하나로 남기고, 총괄 세션이 거기서 고치거나 끄게 한다.

  python3 -m ops.incident check    /health를 보고 15분 이어진 고장을 GITHUB_OUTPUT에 적는다
  python3 -m ops.incident report   SIGNALS대로 `봇 장애` 이슈 하나를 맞춘다
  python3 -m ops.incident next     열린 장애와 지금 할 수 있는 일 (쓰기 없음)
  python3 -m ops.incident hotfix <장애> <기능> <원인 파일>   긴급 수정 이슈를 만든다
  python3 -m ops.incident switch <장애> <기능> 끄기|켜기     기능을 바꾸고 공지한다

앞의 둘은 `.github/workflows/incident.yml` 이, 나머지는 총괄 세션이 부른다(`.claude/skills/incident`).
저장소 변수 OPS_INCIDENT가 on이 아니면 아무것도 쓰지 않는다. 변수는 소유자만 바꾼다.

이슈는 `github-actions[bot]`이 쓴 것만, 그 안에서도 숨은 목록의 아는 낱말만 읽는다. 제목과 본문의 글,
로그, 문의는 여기를 지나지 못한다. 워크플로가 부르는 쪽은 패키지 없이 돌고 `maple_mate`를 직접
가져오지 않는다. 배포를 되돌려도 `ops`는 지금 것이 남는다(#157).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import NamedTuple

from . import agent_loop as loop
from .switch import BOT, FEATURES, OFF, REASONS, TURNS

ON_JOB = "report"  # 저장소 변수 OPS_INCIDENT가 on일 때만 도는 잡
AUTHOR = "github-actions[bot]"
TITLE = "봇 장애"
LOOKS, WAIT, TIMEOUT = 4, 300, 10.0  # 5분 간격으로 네 번 모두 나쁘면 15분 이어진 것이다

WORDS = {
    "response": {"silent": "답이 없음"},
    "db": {"timeout": "답이 늦음", "error": "조회 실패"},
    "discord": {"starting": "연결 전", "disconnected": "연결 끊김"},
    "nexon": {
        "rejected": "앱 키 거절",
        "limited": "호출 한도 초과",
        "unavailable": "답 없음",
    },
    "errors": {"spike": "급증"},
}
NAMES = {
    "response": "봇",
    "db": "DB",
    "discord": "디스코드",
    "nexon": "넥슨",
    "errors": "오류",
}
# `/health`에 나오는 잡. 새 잡을 적지 않으면 tests/test_ops_incident.py가 실패한다
JOBS = (
    "sunday",
    "notice",
    "ops_summary",
    "exp_snapshot",
    "scheduler_reminder",
    "news",
    "account_sync",
    "compare_warm",
    "cs_answers",
    "catch_up",
    "db_backup",
)
WORDS |= {f"job:{name}": {"late": "늦음"} for name in JOBS}
NAMES |= {f"job:{name}": f"잡 {name}" for name in JOBS}

FAILED_AFTER = timedelta(hours=6)  # 이만큼 이어지면 고치지 못한 것으로 보고 끈다
# main이 바뀌면 배포가 뜨고 `Incident`가 다시 볼 때까지 기다린다. 그 전의 신호는 옛 배포의 것이다
SETTLE = timedelta(hours=1)
RESTORED = re.compile(r"^Deploy-Guard: restore$", re.M)  # ops/deploy_guard.py의 꼬리말
DAY = timedelta(days=1)
HOTFIXES_A_DAY = 2
MAX_CAUSE = 2000
NONE = "none"  # 한 기능에 묶이지 않는 원인
# 멘션, 링크, 숨은 글이 될 수 있는 글자
_MARKUP = re.compile(r"[<>@]|\]\(|https?:|www\.", re.I)
_MARK = re.compile(r"<!-- loop:signals (\{.*\}) -->")


class Signal(NamedTuple):
    found: dict[str, str]  # 비어 있으면 돌아온 것이다
    since: datetime


# ── 신호 ──


def known(found: object) -> dict[str, str]:
    """아는 항목의 아는 값만. 나머지는 버린다."""
    items = found.items() if isinstance(found, dict) else ()
    return {
        item: value
        for item, value in items
        if isinstance(value, str) and value in WORDS.get(item, ())
    }


def signals(body: Mapping) -> dict[str, str]:
    """`/health` 본문 → 고장 난 항목. 점검과 알 수 없음은 고장이 아니다."""
    jobs = {f"job:{name}": job["state"] for name, job in body.get("jobs", {}).items()}
    flat = {name: body.get(name) for name in ("db", "discord", "errors")}
    return known(flat | {"nexon": body["nexon"]["state"]} | jobs)


def look(url: str) -> dict[str, str]:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as got:
            return signals(json.load(got))
    except Exception:  # 오류 글에 주소가 있을 수 있다
        return {"response": "silent"}


def check(env: Mapping[str, str]) -> None:
    """처음에 나쁘면 5분마다 더 본다. 네 번 모두 나쁜 항목만 남긴다. 상태를 따로 저장하지 않는다."""
    url = env.get("OPS_HEALTH_URL", "").strip()
    if not url:
        print("::notice::건너뜀: Actions 비밀이 없다: OPS_HEALTH_URL")
        return
    found = look(url)
    for _ in range(LOOKS - 1):
        if not found:
            break
        time.sleep(WAIT)
        found = {item: value for item, value in look(url).items() if item in found}
    print(words(found))
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"signals={json.dumps(found)}\n")


def words(found: Mapping[str, str]) -> str:
    said = [f"{NAMES[item]}: {WORDS[item][value]}" for item, value in found.items()]
    return ", ".join(said) or "없음"


# ── 봇 장애 이슈 ──


def body(found: Mapping[str, str], since: str) -> str:
    hidden = json.dumps({"since": since, "found": found})
    return f"""\
봇의 상태가 15분 넘게 나쁘면 `Incident` 워크플로가 이 글을 쓰고 고친다. 닫는 것은 총괄 세션이 한다.

- 시작: {since}
- 지금 나쁜 것: {words(found)}

<!-- loop:signals {hidden} -->
"""


def signal_of(issue: dict) -> Signal | None:
    """워크플로가 쓴 이슈의 숨은 목록. 남이 만든 이슈나 읽을 수 없는 목록이면 None."""
    user = issue.get("user") or {}
    if user.get("login") != AUTHOR or user.get("type") != "Bot":
        return None
    try:
        data = json.loads(_MARK.search(issue["body"])[1])
        since = datetime.strptime(data["since"], "%Y-%m-%dT%H:%M:%SZ")
        return Signal(known(data["found"]), since.replace(tzinfo=UTC))
    except (TypeError, ValueError, KeyError):
        return None


def stamp(at: datetime) -> str:
    return f"{at.astimezone(UTC):%Y-%m-%dT%H:%M:%SZ}"


def report(found: Mapping[str, str], now: datetime) -> None:
    """이슈는 하나만 둔다. 같으면 쓰지 않는다."""
    listed = loop.gh("issues?state=open&per_page=100")
    issue = next((one for one in listed if signal_of(one)), None)
    if not issue:
        if found:
            new = {"title": TITLE, "body": body(found, stamp(now))}
            loop.gh("issues", "POST", new)
        return
    before = signal_of(issue)
    if before.found == found:
        return
    since = before.since if before.found else now
    path = f"issues/{issue['number']}"
    loop.gh(path, "PATCH", {"body": body(found, stamp(since))})
    if not found:
        text = "나빴던 것이 모두 정상으로 돌아왔다."
        loop.gh(f"{path}/comments", "POST", {"body": text})


# ── 총괄 세션이 부르는 것 ──


def need_on() -> None:
    if not loop.switched_on(ON_JOB):
        raise SystemExit(
            "장애 대응이 꺼져 있다. 저장소 변수 OPS_INCIDENT가 on이 아니거나, "
            "`Incident`의 마지막 실행을 읽지 못했거나 실패했다"
        )


def fix_of(issues: list[dict], number: int) -> tuple[dict, str] | None:
    """이 장애로 만든 긴급 수정 이슈와 관련 기능. 장애 하나에 한 번만 만든다."""
    for issue in issues:
        mark = re.match(
            rf"<!-- loop:incident:{number}:([a-z]+) -->", issue["body"] or ""
        )
        if mark and loop.trusted(issue):
            return issue, mark[1]
    return None


def open_incident(issues: list[dict], number: int) -> Signal:
    issue = next((one for one in issues if one["number"] == number), None)
    signal = signal_of(issue) if issue and issue["state"] == "open" else None
    if not signal:
        raise SystemExit(f"#{number}은 워크플로가 연 장애 이슈가 아니거나 닫혔다")
    return signal


def unfit(feature: str, found: Mapping[str, str]) -> str | None:
    """이 장애에서 끌 수 없는 기능이면 그 이유."""
    if feature == BOT and not found.keys() & {"response", "db", "discord"}:
        return "봇 전체의 장애가 아니다. 기능을 고른다"
    if feature in FEATURES and found.keys() & {"response", "db"}:
        return f"봇이나 DB가 답하지 않아 스위치를 바꿀 수 없다. {BOT}으로 공지만 한다"
    return None


def failed_recovery(signal: Signal, fix: dict | None, now: datetime) -> bool:
    """고치지 못했는가: 6시간 넘게 이어졌거나, 긴급 수정이 반려나 승인 대기로 멈췄다."""
    stuck = fix and fix["state"] == "open" and "blocked" in loop.label_names(fix)
    return bool(signal.found) and (now - signal.since >= FAILED_AFTER or bool(stuck))


def main_since(at: datetime) -> list[str]:
    """그 뒤에 main에 들어온 커밋의 메시지."""
    found = loop.gh(f"commits?sha=main&since={stamp(at)}&per_page=100")
    return [one["commit"]["message"] for one in found]


def restored_since(at: datetime) -> bool:
    """그 뒤에 `Deploy watch`가 배포를 되돌렸는가 (#157)."""
    return any(RESTORED.search(message) for message in main_since(at))


def fix_is_out(fix: dict) -> bool:
    """긴급 수정이 main에 나갔고 그 뒤에 되돌려지지 않았는가."""
    if fix.get("state_reason") != "completed":
        return False
    pr = loop.find_pr(fix["number"], "main")
    if not pr or not pr["merged_at"]:
        return False
    return not restored_since(datetime.fromisoformat(pr["merged_at"]))


def show_next(now: datetime) -> None:
    need_on()
    issues, shown = loop.all_issues(), False
    for issue in issues:
        signal = signal_of(issue) if issue["state"] == "open" else None
        if not signal:
            continue
        shown = True
        number, fix = issue["number"], fix_of(issues, issue["number"])
        print(f"- #{number} {stamp(signal.since)}부터. {words(signal.found)}")
        if fix:
            labels = ", ".join(loop.label_names(fix[0]))
            print(f"  긴급 수정: #{fix[0]['number']} {fix[0]['state']} ({labels})")
        if not signal.found:
            print("  돌아왔다. 끈 것을 켜고 이슈를 닫는다")
        elif failed_recovery(signal, fix and fix[0], now):
            if main_since(now - SETTLE):
                print("  main이 바뀐 지 1시간이 안 됐다. 끄지 않고 기다린다")
            else:
                print("  고치지 못했다. 관련 기능을 끌 수 있다")
        elif not fix:
            if restored_since(now - SETTLE):
                print("  배포를 되돌린 지 1시간이 안 됐다. 기다린다")
            else:
                print("  원인을 찾는다")
    if not shown:
        print("열린 장애가 없다")


def read_cause(path: Path) -> str:
    """총괄 세션이 제 말로 쓴 원인. 공개되고 개발 세션이 읽으므로 개인 정보와 링크를 막는다."""
    from .public_check import (
        problems,
    )  # `maple_mate`를 가져온다. 워크플로에서는 쓰지 않는다

    text = path.read_text(encoding="utf-8").strip()
    if not 0 < len(text) <= MAX_CAUSE:
        raise SystemExit(f"원인은 1~{MAX_CAUSE}자다")
    if _MARKUP.search(text):
        raise SystemExit("원인에 링크, 멘션, 꺾쇠를 쓰지 않는다")
    if found := problems(text):
        raise SystemExit(f"공개할 수 없는 것이 있다: {', '.join(found)}")
    return text


def hotfix(number: int, feature: str, cause: Path, now: datetime) -> None:
    need_on()
    issues = loop.all_issues()
    signal = open_incident(issues, number)
    if not signal.found:
        raise SystemExit(f"#{number}은 이미 돌아왔다")
    if reason := unfit(feature, signal.found):
        raise SystemExit(reason)
    if fix := fix_of(issues, number):
        raise SystemExit(f"이 장애의 긴급 수정은 이미 있다: #{fix[0]['number']}")
    if restored_since(now - SETTLE):
        raise SystemExit("배포를 되돌린 지 1시간이 안 됐다. 돌아오는지 먼저 본다")
    fixes = [
        one
        for one in issues
        if loop.trusted(one)
        and loop.HOTFIX in loop.label_names(one)
        and "pull_request" not in one
    ]
    if working := [one["number"] for one in fixes if one["state"] == "open"]:
        raise SystemExit(f"긴급 수정은 한 번에 하나다: #{working[0]}이 열려 있다")
    if sum(one["created_at"] > stamp(now - DAY) for one in fixes) >= HOTFIXES_A_DAY:
        raise SystemExit(
            f"긴급 수정은 하루에 {HOTFIXES_A_DAY}번까지다. 소유자에게 알린다"
        )
    text = f"""\
<!-- loop:incident:{number}:{feature} -->
- 장애: #{number} ({words(signal.found)})
- 관련 스위치: `{feature}`

## 원인

{read_cause(cause)}

## 완료 기준

- [ ] 원인을 재현하는 실패하는 테스트가 있고 고친 뒤 통과한다
- [ ] 버전의 끝자리를 올렸다

## 진행

- 묶음: 장애 수정
- 사람 승인: 필요 없다
"""
    labels = ["bug", loop.HOTFIX, "stage:dev"]
    new = {"title": f"장애 수정: #{number}", "body": text, "labels": labels}
    print(f"긴급 수정 이슈 #{loop.gh('issues', 'POST', new)['number']}")


def mark(turn: str, feature: str) -> str:
    return f"<!-- loop:switch:{'off' if turn == OFF else 'on'}:{feature} -->"


def switch(number: int, feature: str, turn: str, reason: str, now: datetime) -> None:
    """장애 하나에 끄기 한 번, 켜기 한 번. 표식은 `봇 장애` 이슈의 댓글에 남긴다."""
    need_on()
    issues = loop.all_issues()
    signal, fix = open_incident(issues, number), fix_of(issues, number)
    since = stamp(now - DAY)
    here = [c["body"] for c in loop.comments_of(number) if loop.trusted(c)]
    today = [
        c["body"]
        for c in loop.gh(f"issues/comments?since={since}&per_page=100")
        if loop.trusted(c) and c["created_at"] > since
    ]

    def marked(texts: list[str], start: str) -> bool:
        return any(text.startswith(start) for text in texts)

    if turn == OFF:
        if fix and fix[1] != feature:
            raise SystemExit(f"긴급 수정 이슈에 적은 기능은 {fix[1]}이다")
        if feature == NONE:
            raise SystemExit("한 기능에 묶이지 않는 원인이라 끌 것이 없다")
        if problem := unfit(feature, signal.found):
            raise SystemExit(problem)
        if not failed_recovery(signal, fix and fix[0], now):
            raise SystemExit("아직 고치지 못한 것이 아니다. 끄지 않는다")
        if main_since(now - SETTLE):
            raise SystemExit("main이 바뀐 지 1시간이 안 됐다. 끄지 않고 기다린다")
        if marked(here, "<!-- loop:switch:off:"):
            raise SystemExit("이 장애로 이미 껐다. 되풀이하지 않는다")
        if marked(today, mark(turn, feature)):
            raise SystemExit("하루 안에 이미 껐던 기능이다. 소유자에게 알린다")
    else:
        if not marked(here, mark(OFF, feature)):
            raise SystemExit("이 장애로 끈 기능이 아니다")
        if marked(here, mark(turn, feature)):
            raise SystemExit("이미 켰다. 되풀이하지 않는다")
        # 껐기 때문에 조용해진 것일 수 있다. 수정이 있었으면 그것이 나간 뒤에만 켠다
        if signal.found or (fix and not fix_is_out(fix[0])):
            raise SystemExit(
                "아직 돌아오지 않았거나, 수정이 main에 나가지 않았거나 되돌려졌다"
            )

    # 표식을 먼저 남긴다. 중간에 끊겨도 공지가 두 번 가지 않는다
    text = f"{mark(turn, feature)}\n`{feature}` {turn}. 결과는 Actions의 `Ops switch`에 있다."
    left = loop.gh(f"issues/{number}/comments", "POST", {"body": text})
    try:
        inputs = {"feature": feature, "turn": turn, "reason": reason}
        loop.dispatch("ops-switch.yml", "main", inputs)
    except subprocess.CalledProcessError as error:
        if not loop.outage(error):  # GitHub이 거절했다. 다시 해도 된다
            undo = {"body": f"`{feature}` {turn}를 부르지 못했다."}
            loop.gh(f"issues/comments/{left['id']}", "PATCH", undo)
        raise
    print(f"{feature} {turn}를 불렀다. 결과는 Actions에서 본다")


# ── 명령 ──


def main(argv: list[str], env: Mapping[str, str]) -> None:
    parser = argparse.ArgumentParser(description="장애 대응")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "report", "next"):
        commands.add_parser(name)
    for name in ("hotfix", "switch"):
        command = commands.add_parser(name)
        command.add_argument("number", type=loop.issue_number)
        command.add_argument("feature", choices=[*FEATURES, BOT, NONE])
        if name == "hotfix":
            command.add_argument("cause", type=Path)
        else:
            command.add_argument("turn", choices=TURNS)
            command.add_argument("--reason", choices=REASONS, default=REASONS[0])
    args, now = parser.parse_args(argv), datetime.now(UTC)
    if args.command == "check":
        check(env)
    elif args.command == "report":
        report(known(json.loads(env["SIGNALS"])), now)
    elif args.command == "next":
        show_next(now)
    else:
        with loop.lock():
            if args.command == "hotfix":
                hotfix(args.number, args.feature, args.cause, now)
            else:
                switch(args.number, args.feature, args.turn, args.reason, now)


if __name__ == "__main__":
    main(sys.argv[1:], os.environ)
