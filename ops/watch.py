"""밖의 감시 (#155) — 봇이 답하지 못하면 운영 서버의 장애 채널에 웹후크로 올린다.

  python3 -m ops.watch <상태 파일>

`.github/workflows/watch.yml` 이 5분마다 돌린다. 패키지를 설치하지 않으므로 표준 라이브러리만 쓴다.
직전에 알린 것은 상태 파일에 있고, 달라졌을 때만 올린다. 배포를 되돌려도 `ops` 는 지금 것이 남으므로
(#157) `maple_mate` 를 가져오지 않는다. 고장의 이름과 말은 봇의 감시(`error_log/watch.py`)와 같게 둔다.
실행 기록이 공개라 주소, 응답 본문, 오류 원문은 출력하지 않는다.

  OPS_HEALTH_URL       운영 봇의 `/health` 주소 (`https://<봇 주소>/health`)
  OPS_DISCORD_WEBHOOK  장애 채널의 웹후크 주소
  OPS_TEST             "true"면 상태를 보지 않고 시험 글만 올린다
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from pathlib import Path

TRIES, WAIT, TIMEOUT = 3, 30.0, 10.0
# 이만큼 이어서 답이 없으면 다시 켤지 정한다(ops/deploy_guard.py, #157). 5분마다 도니 15분쯤이다.
RESTART_AT = 3
GOOD_IN_A_ROW = 2  # 잠깐 답한 것을 복구로 보지 않는다
NAMES = {
    "response": "봇",
    "db": "DB",
    "discord": "디스코드",
    "ops_channel": "장애 채널",
}
# 나머지 항목은 봇이 스스로 알린다. 이것들은 봇이 알리지 못할 수 있다.
PROBLEMS = {
    "db": {"timeout": "답이 늦음", "error": "조회 실패"},
    "discord": {"starting": "연결 전", "disconnected": "연결 끊김"},
    "ops_channel": {
        "missing": "`ADMIN_CHANNEL_ID`의 채널을 찾지 못함",
        "forbidden": "봇의 채널 권한 부족",
    },
}
# 디스코드는 파이썬의 기본 User-Agent 를 막는다
HEADERS = {
    "Content-Type": "application/json",
    "User-Agent": "DiscordBot (https://github.com/mindongdong/maple-mate, 1)",
}
# Railway의 입구가 답하지 않는 봇 대신 보내는 코드. 봇도 503을 쓰지만 준비되기 전뿐이다(api/health.py)
GATEWAY = ("502", "503", "504")
TEST = "시험 글이에요. 장애 알림이 이 채널로 와요"


def readings(body: Mapping) -> dict[str, str | None]:
    """`/health` 본문 → 항목별 고장. 빈 글은 정상, None 은 알 수 없음."""

    def read(item: str, value: object) -> str | None:
        if value in (None, "unknown"):
            return None
        return "" if value == "ok" else PROBLEMS[item].get(value, "모르는 값")

    return {item: read(item, body.get(item)) for item in PROBLEMS}


def look(url: str) -> dict[str, str | None]:
    """`/health` 한 번 → 항목별 고장. 답을 받지 못하면 나머지 항목은 알 수 없다."""
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as got:
            body = json.load(got)
        body["status"]  # 다른 서버의 답이면 여기서 걸린다
        return {"response": "", **readings(body)}
    except urllib.error.HTTPError as exc:
        return {"response": f"응답 코드 {exc.code}"}
    except Exception:
        # 연결 실패, 시간 초과, 모르는 본문. 오류 글에는 주소가 있을 수 있다
        return {"response": "응답 없음"}


def bot_error(problem: str) -> bool:
    """봇이 스스로 오류로 답했는지. 답이 없거나 입구가 대신 답한 것은 까닭을 알 수 없어 넣지 않는다."""
    code = re.fullmatch(r"응답 코드 (5\d\d)", problem)
    return bool(code) and code[1] not in GATEWAY


def check(url: str) -> dict[str, str | None]:
    """잠깐의 끊김을 거르려고 세 번까지 본다. 한 번이라도 정상이면 정상이다."""
    for left in reversed(range(TRIES)):
        found = look(url)
        if not left or not any(found.values()):
            return found
        time.sleep(WAIT)


def step(state: Mapping, found: Mapping[str, str | None]) -> tuple[dict, str]:
    """앞 상태와 이번 확인 → 다음 상태와 올릴 글(없으면 빈 글).

    `told`는 고장이라고 알린 항목, `turning`은 그 항목이 이어서 정상이던 횟수다.
    """
    told = set(state.get("told", ()))
    turning = dict(state.get("turning", {}))
    broke, back = [], []
    for item, problem in found.items():
        if problem is None:
            continue
        good = 0 if problem else turning.get(item, 0) + 1
        turning.pop(item, None)
        if problem and item not in told:
            told.add(item)
            broke.append(f"- {NAMES[item]}: {problem}")
        elif good >= GOOD_IN_A_ROW and item in told:
            told.remove(item)
            back.append(f"- {NAMES[item]}")
        elif good and item in told:
            turning[item] = good
    lines = ["**문제 발생**", *broke] if broke else []
    lines += ["**복구됨**", *back] if back else []
    return {"told": sorted(told), "turning": turning}, "\n".join(lines)


def send(webhook: str, text: str) -> bool:
    data = json.dumps({"content": text, "allowed_mentions": {"parse": []}}).encode()
    try:
        request = urllib.request.Request(webhook, data, HEADERS)
        with urllib.request.urlopen(request, timeout=TIMEOUT):
            return True
    except Exception:  # 오류 글에 웹후크 주소가 있을 수 있다
        return False


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 처음 돌거나 캐시가 사라졌다
        return {}


def silent_runs(before: Mapping, after: Mapping, silent: bool) -> int:
    """이어서 답이 없던 실행 수. 다시 켠 뒤에는 복구를 알릴 때까지 기억해 장애 한 번에 한 번만 켠다."""
    count = before.get("silent", 0)
    if silent:
        return min(count + 1, RESTART_AT + 1)
    return count if count >= RESTART_AT and "response" in after["told"] else 0


def main(argv: list[str], env: Mapping[str, str]) -> int:
    test = env.get("OPS_TEST") == "true"
    needed = ["OPS_DISCORD_WEBHOOK"] + ([] if test else ["OPS_HEALTH_URL"])
    missing = [name for name in needed if not env.get(name, "").strip()]
    if missing:
        print(f"::notice::건너뜀: Actions 비밀이 없다: {', '.join(missing)}")
        return 0
    webhook = env["OPS_DISCORD_WEBHOOK"].strip()
    if test:
        sent = send(webhook, TEST)
        print("시험 글을 올렸다" if sent else "::error::시험 글을 올리지 못했다")
        return 0 if sent else 1

    path = Path(argv[0])
    before = load(path)
    found = check(env["OPS_HEALTH_URL"].strip())
    broken = [NAMES[item] for item, problem in found.items() if problem]
    print(f"문제: {', '.join(broken)}" if broken else "정상")

    after, text = step(before, found)
    silent = silent_runs(before, after, bool(found["response"]))
    failed = bool(text) and not send(webhook, text)
    if failed:
        # 다음 실행에서 다시 올린다. 실행은 처음 한 번만 실패로 끝내 GitHub 메일이 쌓이지 않게 한다
        after = {**before, "muted": True}
        print("::warning::장애 채널에 올리지 못했다")
    after["silent"] = silent
    if after != before:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(after), encoding="utf-8")
        with open(env["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write("changed=true\n")
            if silent == RESTART_AT and found["response"]:
                output.write("restart=true\n")
                if bot_error(found["response"]):
                    output.write("bot_error=true\n")
    return 1 if failed and not before.get("muted") else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], os.environ))
