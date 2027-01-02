"""기능 끄기와 공지 (#158) — 봇의 스위치를 바꾸고, 바뀐 것을 본 뒤에만 운영 서버 공지 채널에 한 줄을 올린다.

  python3 -m ops.switch

`.github/workflows/ops-switch.yml` 이 손 실행으로만 부른다. 패키지를 설치하지 않으므로 표준 라이브러리만 쓴다.
글은 여기 정해 둔 문구뿐이고 밖에서 받은 글은 싣지 않는다. 이미 그 상태면 공지하지 않는다.
실행 기록이 공개라 주소, 토큰, 응답은 출력하지 않는다.

  FEATURE, TURN, REASON  스위치 이름이나 "bot", `TURNS` 와 `REASONS` 중 하나
  OPS_HEALTH_URL         운영 봇의 `/health` 주소. 같은 봇의 `/ops/switches` 를 부른다
  OPS_SWITCH_TOKEN       봇의 `SWITCH_TOKEN` 과 같은 값. 스위치만 바꿀 수 있다
  OPS_NOTICE_WEBHOOK     공지 채널의 웹후크 주소
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from collections.abc import Mapping

from .watch import HEADERS, send

TIMEOUT = 15.0  # 봇은 DB가 멈춰 있어도 10초 안에 답한다
SECRETS = ("OPS_HEALTH_URL", "OPS_SWITCH_TOKEN", "OPS_NOTICE_WEBHOOK")
OFF, ON = TURNS = ("끄기", "켜기")
REASONS = ("장애", "넥슨 업데이트")
BOT = "bot"  # 봇 전체가 멈췄을 때. 끌 것이 없어 공지만 한다
# 이름은 `maple_mate/switches.py` 의 `NAMES` 와 같다. 값은 문구에 넣을 말
FEATURES = {
    "compare": ("비교를", "비교가"),
    "scheduler": ("스케줄러를", "스케줄러가"),
    "plan": ("일정을", "일정이"),
    "start": ("시작하기를", "시작하기가"),
    "news": ("소식을", "소식이"),
    "notice": ("공지 알림을", "공지 알림이"),
    "sunday": ("썬데이 알림을", "썬데이 알림이"),
    "reminder": ("스케줄러 알림을", "스케줄러 알림이"),
    "cs": ("문의를", "문의가"),
}


def notice(feature: str, on: bool, reason: str) -> str:
    stopped, back = FEATURES.get(feature, ("", "메이트가"))
    if on:
        return f"{back} 돌아왔어요"
    text = f"{stopped} 잠시 쉬고 있어요" if stopped else "메이트가 지금 멈춰 있어요"
    why = "넥슨 업데이트로 " if reason == "넥슨 업데이트" else ""
    return f"{why}{text}. 고치는 대로 여기에 알릴게요"


class _Stay(urllib.request.HTTPRedirectHandler):
    """다른 주소로 넘기면 멈춘다. 토큰이 따라간다."""

    def redirect_request(self, *args):
        return None


def is_on(address: str, token: str, feature: str, turn: bool | None = None) -> bool:
    """지금 켜져 있는가. turn이 있으면 먼저 그렇게 바꾼다."""
    data = None if turn is None else json.dumps({"feature": feature, "on": turn})
    headers = HEADERS | {"Authorization": f"Bearer {token}"}
    request = urllib.request.Request(address, data and data.encode(), headers)
    with urllib.request.build_opener(_Stay).open(request, timeout=TIMEOUT) as got:
        return json.load(got)[feature]["on"]


def main(env: Mapping[str, str]) -> int:
    feature, turn, reason = (env.get(k, "") for k in ("FEATURE", "TURN", "REASON"))
    known = feature in (*FEATURES, BOT) and turn in TURNS
    if not known or reason not in REASONS:
        print("::error::정해 둔 값이 아니다. 아무것도 하지 않았다")
        return 1
    missing = [name for name in SECRETS if not env.get(name, "").strip()]
    if missing:
        print(f"::error::Actions 비밀이 없다: {', '.join(missing)}")
        return 1
    health, token, webhook = (env[name].strip() for name in SECRETS)
    want = turn == ON

    if feature == BOT and env.get("GITHUB_RUN_ATTEMPT", "1") != "1":
        print("::error::다시 실행으로는 공지를 되풀이하지 않는다")
        return 1
    if feature != BOT:
        if not re.fullmatch(r"(https://|http://127\.0\.0\.1[:/]).*/health", health):
            print("::error::OPS_HEALTH_URL이 https://<봇 주소>/health 모양이 아니다")
            return 1
        address = health.removesuffix("health") + "ops/switches"
        try:
            if is_on(address, token, feature) is want:
                print(f"{feature}: 이미 {turn} 상태다. 공지하지 않는다")
                return 0
            try:
                is_on(address, token, feature, turn=want)
            except Exception:  # 저장한 뒤 답만 늦었을 수 있다. 아래에서 다시 본다
                pass
            changed = is_on(address, token, feature) is want
        except Exception:  # 오류 글에 주소가 있을 수 있다
            changed = False
        if not changed:
            print(f"::error::{feature}: 바뀐 것을 보지 못했다. 공지하지 않는다")
            return 1
        print(f"{feature}: {turn}")
    if not send(webhook, notice(feature, want, reason)):
        print("::error::공지를 올리지 못했다. 스위치는 위와 같다")
        return 1
    print("공지를 올렸다")
    return 0


if __name__ == "__main__":
    sys.exit(main(os.environ))
