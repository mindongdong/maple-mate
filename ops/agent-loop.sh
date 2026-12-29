#!/bin/bash
# launchd가 2분마다 부르는 진입점. 최신 epic/ops의 스크립트로 한 단계만 돌리고 끝난다.
# epic/ops가 main에 나가면 받는 브랜치를 main으로 바꾼다.
# 전용 클론에서만 쓴다. 켜고 끄는 법: docs/STATE.md
set -eu

main() { # 아래 checkout이 이 파일을 바꿔도 끝까지 읽은 내용으로 돈다
  export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
  export LANG=en_US.UTF-8
  export GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=60 # 1분 멎으면 끊는다
  # 세션이 한도에 닿으면 안에서 기다린다. 6시간 넘게 남았으면(주간 한도) 끝내고, 풀린 뒤 이어서 한다
  export CLAUDE_CODE_RETRY_WATCHDOG=1
  export CLAUDE_CODE_RETRY_WATCHDOG_MAX_USAGE_LIMIT_WAIT_MS=21600000
  cd "$(dirname "$0")/.."
  mkdir -p ../logs
  exec >>../logs/loop.log 2>&1
  echo "== $(date '+%F %T')" # 재시동한 뒤 로그인하기 전에도 돌았는지 본다
  # 로그인 전에는 키체인이 잠겨 있어 토큰을 파일로 준다. 실행하지 않고 두 이름만 읽는다
  if [ -f ../tokens ]; then
    while IFS='=' read -r name value || [ -n "$name" ]; do
      case $name in GH_TOKEN | CLAUDE_CODE_OAUTH_TOKEN) export "$name=$value" ;; esac
    done <../tokens
  fi
  git fetch --quiet --prune origin
  git checkout --quiet --detach origin/epic/ops
  exec uv run --frozen python ops/agent_loop.py tick
}

main
