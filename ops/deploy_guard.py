"""배포 뒤의 자동 복구 (#157) — 새 배포가 나쁘면 main을 직전 배포의 내용으로 되돌린다.

  python3 -m ops.deploy_guard check     새 배포를 10분 지켜보고, 나쁘면 되돌릴 수 있는지 정해 알린다
  python3 -m ops.deploy_guard restore   check가 고른 배포의 내용으로 되돌리는 커밋을 main에 올린다
  python3 -m ops.deploy_guard restart   봇이 오래 답하지 않으면 빈 커밋을 main에 올려 다시 켠다

앞의 둘은 `.github/workflows/deploy-watch.yml`, 마지막은 `watch.yml` 이 돌린다. 패키지를 설치하지 않으므로
표준 라이브러리만 쓴다. main이 바뀌면 Railway가 배포하므로 Railway의 토큰은 쓰지 않는다.
실행 기록이 공개라 주소, 응답 본문, 오류 원문은 출력하지 않는다.

`OPS_AUTO_RESTORE` 가 "on"일 때만 커밋을 올린다. 아니면 무엇을 했을지 알리기만 한다. 모르는 것이 있으면
되돌리지 않는다. 이전 코드는 새 마이그레이션이 적용된 DB에서 뜨지 못하므로, 사이에 마이그레이션이 있으면
사람에게 맡긴다. 되돌려도 `ops` 는 지금 것이 남으므로 `maple_mate` 를 가져오지 않는다.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .watch import HEADERS, NAMES, TIMEOUT, load, look, send

LOOKS, WAIT, BAD_IN_A_ROW = 20, 30.0, 3  # 30초마다 10분
# 봇은 준비되기 전에만 503으로 답한다(api/health.py). DB나 디스코드에 붙지 못한 것이라 배포 탓으로 보지 않는다
NOT_READY = "응답 코드 503"
UP_FOR = timedelta(hours=1)  # 직전 배포가 이만큼은 떠 있었어야 `Watch` 의 기록을 믿는다
ENDS = ("success", "failure", "error")
# CI의 migration-gate(ops/migration_gate.sh)와 같은 경로
MIGRATIONS = ("maple_mate/alembic", "alembic.ini")
# 되돌리지 않는 폴더. 봇이 쓰지 않고, GitHub은 워크플로 파일을 바꾸는 커밋을 이 토큰으로 받지 않는다
KEPT = (".github", "ops")
TRAILER = "Deploy-Guard"
AUTHOR = "github-actions[bot]"
EMAIL = "41898282+github-actions[bot]@users.noreply.github.com"
DB_FIRST = "DB를 먼저 내리고 그다음 코드를 되돌려야 해요"


class Refused(Exception):
    """되돌리거나 다시 켜지 않는 이유. 장애 채널에 그대로 올린다."""


@dataclass(frozen=True)
class Deployment:
    sha: str
    first: datetime  # 배포가 처음 끝난 때. 실패도 센다
    last: datetime  # 마지막으로 뜬 때


def git(*args: str, stdin: str | None = None) -> str:
    done = subprocess.run(
        ["git", *args], input=stdin, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


# ── 지켜보기 ────────────────────────────────────────────────────────


def watch(url: str) -> str:
    """이어서 답이 없으면 그 이유. 끝까지 그러지 않으면 빈 글.

    봇이 답하면 DB, 디스코드, 오류 급증이 나빠도 배포 탓으로 보지 않는다. 그것은 봇과 `Watch` 가 알린다.
    """
    bad = 0
    for left in reversed(range(LOOKS)):
        problem = look(url)["response"]
        bad = bad + 1 if problem not in ("", NOT_READY) else 0
        if bad == BAD_IN_A_ROW:
            return f"{NAMES['response']}: {problem}"
        if left:
            time.sleep(WAIT)
    return ""


# ── 되돌릴 수 있는지 ────────────────────────────────────────────────


def deployments(env: Mapping[str, str]) -> list[Deployment]:
    """뜬 적이 있는 최근의 운영 배포를 커밋마다 하나로. Railway가 GitHub에 남긴 기록이다."""

    def get(path: str, **query: str | int):
        request = urllib.request.Request(
            f"{env['GITHUB_API_URL']}/repos/{env['GITHUB_REPOSITORY']}/{path}"
            f"?{urllib.parse.urlencode(query)}",
            headers=HEADERS | {"Authorization": f"Bearer {env['GITHUB_TOKEN']}"},
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT) as got:
            return json.load(got)

    ends: dict[str, list[tuple[datetime, str]]] = {}
    for item in get("deployments", environment=env["OPS_ENVIRONMENT"], per_page=20):
        for status in get(f"deployments/{item['id']}/statuses", per_page=100):
            if status["state"] in ENDS:
                at = datetime.fromisoformat(status["created_at"])
                ends.setdefault(item["sha"], []).append((at, status["state"]))
    found = []
    for sha, seen in ends.items():
        if ups := [at for at, state in seen if state == "success"]:
            found.append(Deployment(sha, min(seen)[0], max(ups)))
    return found


def was_healthy(state: Mapping) -> bool:
    """`Watch` 의 마지막 상태가 정상인지. 새 배포가 뜬 직후에 읽으므로 직전 배포를 본 것이다."""
    return state.get("told") == [] and not state.get("silent") and "muted" not in state


def main_head() -> str:
    git("fetch", "--quiet", "origin", "main")
    return git("rev-parse", "FETCH_HEAD")


def acted_lately(sha: str, kind: str) -> bool:
    """하루 안에 같은 일을 했는지. 같은 고장에 되풀이하지 않는다."""
    since = ("--since=24.hours", f"--grep=^{TRAILER}: {kind}$")
    return bool(git("log", "--first-parent", *since, "--format=%H", sha))


def migrations(previous: str, sha: str) -> list[str]:
    """두 배포 사이에 더하거나 고치거나 지운 마이그레이션. 그사이 없앤 것도 센다(DB에는 남는다)."""
    names = git(
        *("log", "--first-parent", "--format=", "--name-only", "--no-renames"),
        *(f"{previous}..{sha}", "--", *MIGRATIONS),
    )
    return sorted(set(names.splitlines()))


def pick(sha: str, found: list[Deployment], healthy: bool) -> str:
    """되돌아갈 배포의 커밋. 되돌리면 안 되면 `Refused`."""
    if main_head() != sha:
        raise Refused("그사이 main이 바뀌었어요")
    if git("log", "-1", f"--format=%(trailers:key={TRAILER})", sha):
        raise Refused("자동으로 되돌리거나 다시 켠 배포예요")
    if acted_lately(sha, "restore"):
        raise Refused("하루 안에 이미 한 번 되돌렸어요")
    now = next((d for d in found if d.sha == sha), None)
    if now is None:
        raise Refused("이 배포의 기록을 찾지 못했어요")
    if now.first != now.last:
        raise Refused("같은 버전을 다시 배포한 거라 코드가 원인이 아닐 수 있어요")
    others = [d for d in found if d.sha != sha]
    if not others:
        raise Refused("직전 배포를 찾지 못했어요")
    before = max(others, key=lambda d: d.last)
    if before.last >= now.last:
        raise Refused("그 뒤에 다른 버전이 떴어요")
    if not healthy or now.last - before.last < UP_FOR:
        raise Refused("직전 배포가 정상이었다는 기록이 없어요")
    previous = before.sha
    git("merge-base", "--is-ancestor", previous, sha)
    if names := migrations(previous, sha):
        files = ", ".join(f"`{name.rsplit('/', 1)[-1]}`" for name in names)
        raise Refused(f"마이그레이션이 있어요 ({files}). {DB_FIRST}")
    return previous


# ── main에 올리는 커밋 ──────────────────────────────────────────────


def restored_tree(previous: str, sha: str) -> str:
    """직전 배포의 내용. `KEPT` 만 지금 것을 쓴다."""

    def entries(commit: str, kept: bool) -> list[str]:
        lines = git("ls-tree", commit).splitlines()
        return [line for line in lines if (line.split("\t")[1] in KEPT) is kept]

    return git("mktree", stdin="\n".join(entries(previous, False) + entries(sha, True)))


def push(sha: str, tree: str, title: str, kind: str) -> None:
    """sha 바로 위에 커밋 하나를 올린다. 강제로 올리지 않아 그사이 main이 바뀌었으면 실패한다."""
    who = ("-c", f"user.name={AUTHOR}", "-c", f"user.email={EMAIL}")
    message = ("-m", title, "-m", f"{TRAILER}: {kind}")
    commit = git(*who, "commit-tree", tree, "-p", sha, *message)
    git("push", "--quiet", "origin", f"{commit}:refs/heads/main")


# ── 명령 ────────────────────────────────────────────────────────────


def check(env: Mapping[str, str]) -> tuple[bool, str]:
    """(성공 여부, 장애 채널에 올릴 글)."""
    test = env.get("OPS_TEST") == "true"
    sha = main_head() if test else env["OPS_SHA"]
    problem = "시험" if test else watch(env["OPS_HEALTH_URL"].strip())
    short = f"`{sha[:7]}`"
    if not problem:
        print("정상")
        trailer = git("log", "-1", f"--format=%(trailers:key={TRAILER})", sha)
        return True, f"**복구됨**\n- 배포 {short}" if trailer else ""

    print("나쁨")
    title = "배포 시험" if test else "배포 뒤 문제 발생"
    text = f"**{title}**\n- {short} {problem}\n- "
    try:
        healthy = was_healthy(load(Path(env["OPS_WATCH_STATE"])))
        previous = pick(sha, deployments(env), healthy)
    except Refused as why:
        return True, f"{text}되돌리지 않음: {why}"
    except Exception:  # 오류 글에 주소가 있을 수 있다
        return True, f"{text}되돌리지 않음: 직전 배포와 비교하지 못했어요"
    if test or env.get("OPS_AUTO_RESTORE") != "on":
        return True, f"{text}자동 복구가 켜져 있으면 `{previous[:7]}`로 되돌려요"
    with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
        output.write(f"previous={previous}\n")
    return True, f"{text}`{previous[:7]}`로 되돌리는 중"


def restore(env: Mapping[str, str]) -> tuple[bool, str]:
    sha, previous = env["OPS_SHA"], env["OPS_PREVIOUS"]
    title = f"revert: {sha[:7]} 배포를 {previous[:7]}의 내용으로 되돌림"
    try:
        push(sha, restored_tree(previous, sha), title, "restore")
    except Exception:
        return False, f"**되돌리지 못함**\n- `{sha[:7]}`: main에 커밋을 올리지 못했어요"
    return True, ""  # 되돌린 배포가 뜨면 check가 알린다


def restart(env: Mapping[str, str]) -> tuple[bool, str]:
    """Railway가 다시 켜도 돌아오지 않거나 재시작 횟수를 다 써 멈춘 봇을 다시 배포한다."""
    text = "**봇이 15분째 답하지 않음**\n- "
    try:
        sha = main_head()
        if acted_lately(sha, "restart"):
            raise Refused("하루 안에 이미 한 번 다시 켰어요")
        ups = deployments(env)
        # 뜨지 못한 배포나, Railway에서 손으로 되돌린 배포를 다시 내보내지 않는다
        if not ups or max(ups, key=lambda d: d.last).sha != sha:
            raise Refused("main과 마지막에 뜬 버전이 달라요")
        if env.get("OPS_AUTO_RESTORE") != "on":
            raise Refused("자동 복구가 꺼져 있어요")
        push(sha, f"{sha}^{{tree}}", "chore: 멈춘 봇 다시 켜기", "restart")
    except Refused as why:
        return True, f"{text}다시 켜지 않음: {why}"
    except Exception:
        return False, f"{text}다시 켜지 못함"
    return True, f"{text}다시 켜는 중"


COMMANDS = {"check": check, "restore": restore, "restart": restart}


def main(argv: list[str], env: Mapping[str, str]) -> int:
    needed = ["OPS_DISCORD_WEBHOOK"] + (["OPS_HEALTH_URL"] if argv == ["check"] else [])
    missing = [name for name in needed if not env.get(name, "").strip()]
    if missing:
        print(f"::notice::건너뜀: Actions 비밀이 없다: {', '.join(missing)}")
        return 0
    done, text = COMMANDS[argv[0]](env)
    if not done:
        print("::error::main에 커밋을 올리지 못했다")
    if text and not send(env["OPS_DISCORD_WEBHOOK"].strip(), text):
        print("::error::장애 채널에 올리지 못했다")
        return 1
    return 0 if done else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
