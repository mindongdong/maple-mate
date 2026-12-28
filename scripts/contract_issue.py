"""넥슨 계약 테스트의 결과를 요약하고 이슈 하나로 알린다 (#165).

.github/workflows/nexon-contract.yml 이 부른다. 표준 라이브러리와 `gh`만 쓴다.

    python3 scripts/contract_issue.py summary <결과 JSON>   # 요약을 찍는다. 깨졌으면 1로 끝난다
    python3 scripts/contract_issue.py sync                  # RESULT 의 결과로 이슈를 맞춘다

이슈는 하나만 두고 고쳐 쓴다. 레포가 공개라 결과에 있는 이름과 문구만 옮긴다(tests/nexon_contract.py).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

TITLE = "넥슨 계약 테스트 실패"
AUTHOR = "github-actions[bot]"
KST = timezone(timedelta(hours=9))

PASSED, BROKEN, UNSEEN = "통과", "깨짐", "확인 못 함"
# 결과 자체가 없을 때 깨진 것으로 적는 항목
NO_RESULT = {
    "name": "계약 테스트",
    "used": "",
    "status": BROKEN,
    "kind": "실행",
    "detail": [
        "결과가 없음. 비밀 값 `NEXON_CONTRACT_KEY`가 없거나 테스트가 중간에 멈춤"
    ],
}
MAX_DETAIL = 10  # 표 한 칸에 적는 수


def _table(rows: list[dict]) -> str:
    lines = [
        "| 엔드포인트 | 종류 | 무엇이 다른지 | 쓰는 곳 |",
        "| --- | --- | --- | --- |",
    ]
    for r in rows:
        detail = r["detail"][:MAX_DETAIL]
        if more := len(r["detail"]) - len(detail):
            detail.append(f"외 {more}개")
        lines.append(
            f"| {r['name']} | {r['kind'] or r['status']} | {'<br>'.join(detail)} | {r['used']} |"
        )
    return "\n".join(lines)


def summary(results: list[dict] | None) -> str:
    """실행 요약. 마지막 줄은 판정별 개수다."""
    rows = results or [NO_RESULT]
    count = {s: sum(r["status"] == s for r in rows) for s in (PASSED, BROKEN, UNSEEN)}
    noted = [r for r in rows if r["detail"]]
    table = _table(noted) + "\n\n" if noted else ""
    return table + " · ".join(f"{status} {n}" for status, n in count.items())


def _broken_before(body: str) -> dict[str, str]:
    """이슈 본문에 숨겨 둔 목록. 없거나 읽을 수 없으면 빈 목록."""
    found = re.search(r"<!-- contract (\{.*\}) -->", body)
    try:
        return json.loads(found[1]) if found else {}
    except ValueError:
        return {}


def decide(
    issue: dict | None, results: list[dict] | None, now: str, run_url: str
) -> list[tuple[str, dict]]:
    """할 일의 목록: (open·edit·comment·close, 보낼 내용)."""
    rows = results or [NO_RESULT]
    status = {r["name"]: r["status"] for r in rows}
    broken = [r for r in rows if r["status"] == BROKEN]
    body = (issue or {}).get("body") or ""
    before = _broken_before(body)
    # 이번에 보지 못한 것은 깨진 채로 둔다. 점검 중에 닫히지 않게 한다
    broken += [
        {**NO_RESULT, "name": name, "kind": kind, "detail": ["이번에는 확인하지 못함"]}
        for name, kind in before.items()
        if status.get(name) == UNSEEN or (results is None and name != NO_RESULT["name"])
    ]
    current = {r["name"]: r["kind"] for r in broken}
    link = f"[실행 기록]({run_url})"
    if not current:
        if issue is None:
            return []
        return [
            ("comment", {"body": f"깨졌던 것이 모두 돌아왔다. {link}"}),
            ("close", {"state": "closed", "state_reason": "completed"}),
        ]

    first = re.search(r"처음 깨진 때: ([0-9: -]+)", body)
    hidden = json.dumps(dict(sorted(current.items())), ensure_ascii=False)
    text = f"""\
봇이 읽는 넥슨 응답이 코드와 맞지 않는다. 매일 도는 계약 테스트가 이 글을 고쳐 쓰고, 모두 돌아오면 닫는다.

- 처음 깨진 때: {first[1].strip() if first else now}
- 마지막 확인: {now} (한국 시간, {link})

{_table(broken)}

종류가 `계약`이면 코드를, `키`면 비밀 값 `NEXON_CONTRACT_KEY`를, `실행`이면 비밀 값과 실행 기록을 본다.

## 로컬 확인

```bash
read -rs NEXON_CONTRACT_KEY && export NEXON_CONTRACT_KEY
uv run pytest -m live tests/test_nexon_live.py
```

<!-- contract {hidden} -->
"""
    if issue is None:
        return [("open", {"title": TITLE, "body": text})]
    actions = [("edit", {"body": text})]
    if current != before:
        new = [name for name in current if current[name] != before.get(name)]
        gone = [name for name in before if name not in current]
        parts = [
            f"{label}: {', '.join(names)}"
            for label, names in (("새로 깨짐", new), ("돌아옴", gone))
            if names
        ]
        actions.append(("comment", {"body": f"{'. '.join(parts)}. {link}"}))
    return actions


def _gh(*args: str, body: dict | None = None) -> str:
    extra = {} if body is None else {"input": json.dumps(body)}
    command = ["gh", "api", *args, *(["--input", "-"] if body is not None else [])]
    done = subprocess.run(
        command, check=True, stdout=subprocess.PIPE, text=True, **extra
    )
    return done.stdout


def _find_issue(issues: str) -> dict | None:
    """우리가 연 이슈. 남이 같은 제목으로 만든 이슈는 쓰지 않는다."""
    listed = _gh(
        "--paginate",
        f"{issues}?state=open&per_page=100",
        "--jq",
        '.[] | {number, title, body, login: .user.login, pr: has("pull_request")}',
    )
    for line in listed.splitlines():
        found = json.loads(line)
        if (found["login"], found["title"], found["pr"]) == (AUTHOR, TITLE, False):
            return found
    return None


def sync(results: list[dict] | None) -> None:
    issues = f"repos/{os.environ['GITHUB_REPOSITORY']}/issues"
    issue = _find_issue(issues)
    one = f"{issues}/{issue['number']}" if issue else ""
    where = {
        "open": ("POST", issues),
        "edit": ("PATCH", one),
        "comment": ("POST", f"{one}/comments"),
        "close": ("PATCH", one),
    }
    now = datetime.now(KST).strftime("%Y-%m-%d %H:%M")
    for kind, body in decide(issue, results, now, os.environ["RUN_URL"]):
        method, path = where[kind]
        _gh("-X", method, path, body=body)
        print(kind)


def main(argv: list[str]) -> int:
    if argv == ["sync"]:
        raw = os.environ["RESULT"]
        sync(json.loads(raw) if raw else None)
        return 0
    command, name = argv
    assert command == "summary"
    path = Path(name)
    results = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
    print(summary(results))
    return int(any(r["status"] == BROKEN for r in results or [NO_RESULT]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
