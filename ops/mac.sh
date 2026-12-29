#!/bin/bash
# 맥미니에서 에이전트 루프가 사람 없이 돌게 한다. 차례와 위험: docs/STATE.md의 "맥미니"
#
#   install    정전 뒤 자동 시작, 잠자기 해제, 토큰 저장, launchd 등록. 다시 돌려도 된다
#   check      설정을 바꾸지 않고 항목마다 됨 / 안 됨을 보여 준다
#   uninstall  launchd 등록을 지운다
#
# 맥의 bash는 3.2다. 변수 바로 뒤에 한글이 오면 ${이름}으로 쓴다.
# PATH 앞쪽은 이 계정이 고칠 수 있는 폴더다. 관리자 권한으로 돌리는 명령과 계정 확인은
# 절대 경로로 쓴다.
set -eu

export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
export LANG=en_US.UTF-8
# 터미널의 로그인이 아니라 루프가 쓸 토큰으로 확인한다
unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN GITHUB_TOKEN GH_TOKEN CLAUDE_CODE_OAUTH_TOKEN

repo=$(cd "$(dirname "$0")/.." && pwd)
base=$(dirname "$repo")
tokens=$base/tokens
label=com.maple-mate.agent-loop
plist=/Library/LaunchDaemons/$label.plist
failed=0
used_root=
screen=

stop() {
  echo "멈춤: $*" >&2
  exit 1
}

root() { # 관리자 권한으로 하는 일은 모두 여기를 지난다
  echo "관리자 권한: sudo $*"
  used_root=1
  /usr/bin/sudo "$@"
}

leave() { # 끝나거나 끊길 때. 화면을 되돌리고, 다음 명령이 암호 없이 sudo를 쓰지 못하게 한다
  show_typing
  if [ -n "$used_root" ]; then
    /usr/bin/sudo -k || true
  fi
}

hide_typing() { # read -s는 줄과 줄 사이에 잠깐 보인다
  [ -t 0 ] || return 0
  screen=$(/bin/stty -g)
  /bin/stty -echo
}

show_typing() {
  [ -z "$screen" ] || /bin/stty "$screen" || true
  screen=
}

power_is() { [ "$(/usr/bin/pmset -g | awk -v name="$1" '$1 == name { print $2 }')" = "$2" ]; }

# ── 토큰. 값을 화면, 기록, 명령 인자에 내보내지 않는다 ──

load_tokens() { # agent-loop.sh와 같다. 실행하지 않고 두 이름만 읽는다
  [ -f "$tokens" ] || return 0
  while IFS='=' read -r name value || [ -n "$name" ]; do
    case $name in GH_TOKEN | CLAUDE_CODE_OAUTH_TOKEN) export "$name=$value" ;; esac
  done <"$tokens"
}

have_tokens() { [ -n "${GH_TOKEN:-}" ] && [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; }

private() { [ -n "$(find "$tokens" -type f -perm 600 2>/dev/null)" ]; }

ask_token() { # 이름, 안내, 앞부분
  local value= line=
  [ -z "${!1:-}" ] || return 0
  echo "${2}을 붙여 넣고 Enter를 두 번 누른다. 화면에는 보이지 않는다."
  printf '두 줄로 나온 토큰은 그대로 붙인다. 한 줄로 이어 준다: '
  while read -r line || [ -n "$line" ]; do # 빈 줄까지 읽는다
    line=${line%$'\r'}
    [ -n "$line" ] || break
    value=$value$line
  done
  echo
  case $value in
    ?*github_pat_* | ?*sk-ant-*) stop "토큰이 두 개 이상 붙었다. 저장하지 않았다" ;;
    *[!A-Za-z0-9_-]*) stop "토큰에 없는 글자가 있다. 저장하지 않았다" ;;
    "$3"*) export "$1=$value" ;;
    *) stop "토큰이 ${3}로 시작하지 않는다. 저장하지 않았다" ;;
  esac
}

save_tokens() {
  [ ! -f "$tokens" ] || chmod 600 "$tokens"
  load_tokens
  if ! have_tokens; then
    hide_typing
    ask_token GH_TOKEN "GitHub의 세분화된 토큰" github_pat_
    ask_token CLAUDE_CODE_OAUTH_TOKEN "claude setup-token이 준 토큰" sk-ant-
    show_typing
    (
      umask 077
      printf 'GH_TOKEN=%s\nCLAUDE_CODE_OAUTH_TOKEN=%s\n' \
        "$GH_TOKEN" "$CLAUDE_CODE_OAUTH_TOKEN" >"$tokens"
    )
  fi
  private || stop "토큰 파일의 권한이 600이 아니다: ${tokens}"
}

# ── launchd ──

daemon() { # 이 계정으로 채운 설정
  /usr/bin/sed -e "s|__USER__|$(/usr/bin/id -un)|g" -e "s|__HOME__|$HOME|g" "$repo/ops/$label.plist"
}

placed() { daemon | /usr/bin/cmp -s - "$plist"; }

loaded() { /bin/launchctl print "system/$label" >/dev/null 2>&1; }

registered() { placed && loaded; }

unload() {
  local i
  loaded || return 0
  echo "도는 루프를 멈춘다. 하던 단계는 다시 켜면 이어서 한다"
  root /bin/launchctl bootout "system/$label"
  for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do # bootout은 끝나기 전에 돌아온다
    loaded || return 0
    /bin/sleep 2
  done
  stop "루프가 30초 안에 멈추지 않았다. 잠시 뒤 다시 실행한다"
}

install_loop() {
  local tool filled=$base/daemon.plist
  for tool in git uv gh claude; do
    command -v "$tool" >/dev/null || stop "${tool} 명령이 없다. 먼저 설치한다"
  done
  [ ! -e "$repo/.env" ] || stop "전용 클론에 .env가 있다. 지우고 다시 실행한다"
  echo "관리자 권한으로 하는 일: 전원 설정, ${plist} 놓기, launchd 등록."
  echo "이미 된 것은 건너뛴다. 명령은 실행하기 전에 보여 준다."
  echo "FileVault와 자동 로그인은 바꾸지 않는다."

  save_tokens
  # git push가 gh의 로그인을 쓴다. 빈 값은 키체인을 끈다. 이 클론에만 적용된다
  git -C "$repo" config --replace-all credential.https://github.com.helper ''
  git -C "$repo" config --add credential.https://github.com.helper '!gh auth git-credential'

  if ! power_is sleep 0 || ! power_is autorestart 1; then
    root /usr/bin/pmset -a sleep 0 autorestart 1
  fi
  if ! placed; then
    unload
    daemon >"$filled"
    root /usr/bin/install -o root -g wheel -m 644 "$filled" "$plist"
    /bin/rm -f "$filled"
    if ! placed; then # 암호를 기다리는 사이 바뀌었다. 두면 다음 시동에 돈다
      root /bin/rm -f "$plist"
      stop "launchd 설정이 놓는 사이에 바뀌었다. 지웠다"
    fi
  fi
  loaded || root /bin/launchctl bootstrap system "$plist"
  echo "켰다. 이어서 확인한다: ${repo}/ops/mac.sh check"
}

uninstall_loop() {
  unload
  [ ! -e "$plist" ] || root /bin/rm -f "$plist"
  echo "launchd 등록을 지웠다. 아래는 그대로 있다."
  echo "- 토큰: ${tokens} 파일을 지우고, GitHub와 claude.ai의 설정에서도 지운다"
  echo "- 전원 설정: 시스템 설정 > 에너지에서 되돌린다"
  echo "- 클론과 기록: ${base}"
}

# ── check ──

item() { # 이름, 안 됐을 때 할 일, 확인할 명령
  local name=$1 fix=$2
  shift 2
  if "$@" >/dev/null 2>&1; then
    echo "됨     ${name}"
  else
    echo "안 됨  ${name} → ${fix}"
    failed=1
  fi
}

new_claude() {
  claude --version | awk -F'[. ]' '
    { ok = $1 > 2 || ($1 == 2 && ($2 > 1 || ($2 == 1 && $3 >= 354))) }
    END { exit !ok }'
}

tokens_ready() { private && have_tokens; }

no_env() { [ ! -e "$repo/.env" ]; }

commit_name() { git -C "$repo" config user.name && git -C "$repo" config user.email; }

owner_login() { [ "$(gh api user --jq .login)" = mindongdong ]; }

can_push() { # 올리지 않고 권한만 본다
  GIT_TERMINAL_PROMPT=0 git -C "$repo" push --dry-run origin HEAD:refs/heads/mac-check
}

ask_claude() (
  mkdir -p "$base/logs"
  cd "$base"
  claude -p "1만 답해" --output-format stream-json --verbose --strict-mcp-config \
    </dev/null >logs/check.jsonl
)

usage() (
  cd "$repo"
  uv run --frozen python ops/agent_loop.py report |
    awk '/^## / { on = $0 == "## 사용률"; next } on && NF'
)

check_loop() {
  local install="${repo}/ops/mac.sh install" used
  load_tokens
  item "정전 뒤 자동 시작" "$install" power_is autorestart 1
  item "잠자기 해제" "$install" power_is sleep 0
  item "launchd 등록" "$install" registered
  item "claude 버전 2.1.354 이상" "claude update" new_claude
  item "토큰 두 개, 권한 600" "$install" tokens_ready
  item "클론에 .env 없음" "${repo}/.env를 지운다" no_env
  item "커밋 이름과 메일" "git config --global로 user.name과 user.email을 정한다" commit_name
  item "GitHub 로그인 mindongdong" "토큰의 계정과 기한을 본다. 바꾸려면 ${tokens}를 지우고 install" owner_login
  item "푸시 권한" "토큰의 레포와 Contents 쓰기 권한을 본다" can_push
  if fdesetup status 2>/dev/null | grep -q "is On"; then
    echo "주의   FileVault가 켜져 있다. 정전 뒤에 사람이 암호를 넣어야 시작한다"
  fi
  if defaults read /Library/Preferences/com.apple.loginwindow autoLoginUser >/dev/null 2>&1; then
    echo "주의   자동 로그인이 켜져 있다. 다시 켜기만 하면 누구나 쓸 수 있다. 루프에는 필요 없다"
  fi
  item "Claude 로그인" "claude setup-token으로 새로 만들고 ${tokens}를 지운 뒤 install" ask_claude
  used=$(usage 2>/dev/null) || true
  if [ -n "$used" ]; then
    echo "사용률 ${used}"
    echo "       claude.ai의 설정 > 사용량과 비교한다. 다르거나 읽지 못했으면 총괄 세션에 알린다"
  else
    echo "안 됨  사용률 보고 → ${repo}에서 uv run --frozen python ops/agent_loop.py report를 실행해 본다"
    failed=1
  fi
  return "$failed"
}

main() { # 루프가 이 파일을 바꿔도 끝까지 읽은 내용으로 돈다
  [ $# = 1 ] || set -- help
  case $1 in install | check | uninstall) ;; *) stop "mac.sh install | check | uninstall" ;; esac
  [ "$(uname)" = Darwin ] || stop "맥에서만 쓴다"
  [ "$(/usr/bin/id -u)" != 0 ] || stop "sudo 없이 실행한다. 필요한 때만 암호를 묻는다"
  [ "$repo" -ef "$HOME/maple-mate-agent/repo" ] || stop "전용 클론(~/maple-mate-agent/repo)에서만 쓴다"
  trap leave EXIT
  "$1_loop"
}

main "$@"
