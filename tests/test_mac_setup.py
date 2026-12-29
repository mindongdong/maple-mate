"""ops/mac.sh와 ops/agent-loop.sh — 맥미니 준비와 launchd 진입점 (#162).

맥 없이 돌린다. claude, gh 같은 명령은 홈의 ~/.local/bin에 둔 가짜이고, 스크립트가 그곳을
PATH의 맨 앞에 둔다. sudo와 관리자 명령은 절대 경로를 가짜 시스템 폴더로 바꿔 돌린다.
git만 진짜다.
"""

from __future__ import annotations

import fcntl
import os
import plistlib
import pty
import re
import select
import shutil
import signal
import subprocess
import termios
from pathlib import Path
from types import SimpleNamespace

import pytest

OPS = Path(__file__).parents[1] / "ops"
LABEL = "com.maple-mate.agent-loop"
HELPER = "credential.https://github.com.helper"
GH = "github_pat_AAA_test"
CLAUDE = "sk-ant-oat-BBB-test"
TOKENS = f"GH_TOKEN={GH}\nCLAUDE_CODE_OAUTH_TOKEN={CLAUDE}\n"
TYPED = f"{GH}\n\n{CLAUDE}\n\n"  # 토큰마다 Enter를 두 번
# macOS에서 관리자 권한과 계정 확인에 쓰는 명령의 자리
SYSTEM = {
    "sudo": "/usr/bin/sudo",
    "pmset": "/usr/bin/pmset",
    "install": "/usr/bin/install",
    "launchctl": "/bin/launchctl",
    "rm": "/bin/rm",
    "sleep": "/bin/sleep",
    "id": "/usr/bin/id",
}

# 가짜 명령. $S는 상태 폴더다. 부른 인자는 모두 $S/calls에 남는다.
# 관리자 권한은 가짜 sudo가 넘기는 AS_ROOT로 안다. $S/loaded가 비어 있으면 등록되지 않은 것이다
FAKES = {
    "uname": "cat $S/uname",
    "id": '[ "$1" = -u ] && cat $S/uid || echo tester',
    "pmset": """
        if [ "$1" = -g ]; then
          echo "System-wide power settings:"
          echo " Sleep On Power Button 1"
          echo " autorestart          $(cat $S/autorestart)"
          echo " sleep                $(cat $S/sleep) (sleep prevented by powerd)"
          echo " displaysleep         10"
        else
          [ "$AS_ROOT" = 1 ] || exit 77
          shift
          while [ $# -gt 0 ]; do echo "$2" >$S/$1; shift 2; done
        fi""",
    "sudo": '[ "$1" = -k ] || AS_ROOT=1 "$@"',
    "install": """
        [ "$AS_ROOT $1 $2 $3 $4 $5 $6" = "1 -o root -g wheel -m 644" ] || exit 78
        [ ! -e $S/swap ] || echo "바꿔치기" >"$7"
        cp "$7" "$8" """,
    "rm": """
        case "$*" in *LaunchDaemons*) [ "$AS_ROOT" = 1 ] || exit 77 ;; esac
        /bin/rm "$@" """,
    # bootout은 끝나기를 기다리지 않는다. 그사이의 bootstrap은 실패한다
    "launchctl": """
        case $1 in
          print)
            [ -s $S/loaded ] || exit 113
            if [ -s $S/leaving ]; then : >$S/leaving; : >$S/loaded; fi ;;
          bootstrap)
            [ "$AS_ROOT" = 1 ] && [ ! -s $S/loaded ] && [ "$2" = system ] || exit 5
            cat "$3" >$S/loaded ;;
          bootout)
            [ "$AS_ROOT $2" = "1 system/com.maple-mate.agent-loop" ] || exit 5
            echo x >$S/leaving ;;
        esac""",
    "sleep": ":",
    "fdesetup": 'echo "FileVault is $(cat $S/filevault)."',
    "defaults": "[ -e $S/autologin ]",
    "gh": f'[ "$GH_TOKEN" = {GH} ] && cat $S/login',
    "claude": f"""
        [ "$1" != --version ] || {{ cat $S/version; exit; }}
        [ "$CLAUDE_CODE_OAUTH_TOKEN" = {CLAUDE} ] || exit 1
        [ -z "$ANTHROPIC_API_KEY" ] || exit 1
        echo '{{"type": "rate_limit_event"}}'""",
    "uv": """
        env >$S/uv-env
        printf '# 개발 보고\\n\\n## 막힌 이슈\\n\\n없음\\n\\n## 사용률\\n\\n5시간 7%%\\n\\n'
        printf '## 다음 이슈\\n\\n- #1\\n'""",
}


def git(cwd: Path, *args: str) -> str:
    who = ("-c", "user.name=t", "-c", "user.email=t@t")
    run = ["git", "-C", str(cwd), *who, *args]
    return subprocess.run(run, check=True, capture_output=True, text=True).stdout


def script(path: Path, home: Path, *args: str, typed: str = "", **env: str):
    done = subprocess.run(
        ["/bin/bash", str(path), *args],
        input=typed,
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"} | env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return SimpleNamespace(code=done.returncode, text=done.stdout + done.stderr)


@pytest.fixture
def mac(monkeypatch, tmp_path):
    """막 켠 맥. 전용 클론과 가짜 명령이 있고 아무것도 설정돼 있지 않다."""
    # 단계 세션 안에서 돌려도 임시 저장소에는 푸시할 수 있게 한다
    monkeypatch.delenv("GIT_CONFIG_COUNT", raising=False)
    home, state = tmp_path / "home", tmp_path / "state"
    base, daemons = home / "maple-mate-agent", tmp_path / "LaunchDaemons"
    system = tmp_path / "system"
    for folder in (base, state, daemons, system, home / ".local" / "bin"):
        folder.mkdir(parents=True)
    for name, body in FAKES.items():
        path = (system if name in SYSTEM else home / ".local" / "bin") / name
        log = f'echo "{name} $*" >>$S/calls'
        path.write_text(f"#!/bin/bash\nS={state}\n{log}\n{body}\n")
        path.chmod(0o755)
    first = {"uname": "Darwin", "uid": 501, "sleep": 1, "autorestart": 0}
    first |= {"filevault": "Off", "login": "mindongdong", "version": "2.1.354 (x)"}
    for name, value in first.items():
        (state / name).write_text(f"{value}\n")

    remote, repo = tmp_path / "remote.git", base / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    shutil.copytree(OPS, repo / "ops", ignore=shutil.ignore_patterns("__pycache__"))
    text = (repo / "ops" / "mac.sh").read_text()
    assert text.count("/Library/LaunchDaemons") == 1
    text = text.replace("/Library/LaunchDaemons", str(daemons))
    for name, path in SYSTEM.items():
        text = re.sub(rf"(?<![\w/]){path}(?= )", str(system / name), text)
    (repo / "ops" / "mac.sh").write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "처음")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/epic/ops")
    git(repo, "config", "user.name", "동민")
    git(repo, "config", "user.email", "a@b")

    outputs = []

    def run(name: str, *args: str, **more: str):
        done = script(repo / "ops" / name, home, *args, **more)
        outputs.append(done.text)
        return done

    yield SimpleNamespace(
        run=run,
        home=home,
        system=system,
        base=base,
        repo=repo,
        state=state,
        tokens=base / "tokens",
        plist=daemons / f"{LABEL}.plist",
        loaded=state / "loaded",
        calls=state / "calls",
    )
    # 어떤 경우에도 토큰은 화면, 명령 인자, 기록에 없다
    logs = [path for path in (state / "calls", *base.glob("logs/*")) if path.exists()]
    seen = "".join(outputs) + "".join(path.read_text() for path in logs)
    assert "AAA" not in seen and "BBB" not in seen


def install(mac):
    return mac.run("mac.sh", "install", typed=TYPED)


def sudo_calls(mac) -> list[str]:
    if not mac.calls.exists():
        return []
    return [c for c in mac.calls.read_text().splitlines() if c.startswith("sudo ")]


def root_calls(mac) -> list[str]:
    return [call for call in sudo_calls(mac) if call != "sudo -k"]


def mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


# ── install ──


def test_install_prepares_the_mac(mac):
    done = install(mac)
    assert done.code == 0, done.text
    assert (mac.state / "sleep").read_text() == "0\n"
    assert (mac.state / "autorestart").read_text() == "1\n"
    assert mac.tokens.read_text() == TOKENS and mode(mac.tokens) == 0o600
    assert mac.loaded.read_text() == mac.plist.read_text()
    helpers = git(mac.repo, "config", "--local", "--get-all", HELPER)
    assert helpers == "\n!gh auth git-credential\n"  # 빈 줄이 키체인을 끈다


def test_installed_daemon_runs_as_the_owner_without_a_login(mac):
    install(mac)
    daemon = plistlib.loads(mac.plist.read_bytes())
    assert daemon["Label"] == LABEL and daemon["UserName"] == "tester"
    entry = mac.repo / "ops" / "agent-loop.sh"
    assert daemon["ProgramArguments"] == ["/bin/bash", str(entry)]
    assert daemon["EnvironmentVariables"] == {"HOME": str(mac.home), "USER": "tester"}
    assert daemon["RunAtLoad"] is True and daemon["StartInterval"] == 120
    assert GH not in mac.plist.read_text() and CLAUDE not in mac.plist.read_text()


def test_install_shows_every_root_command_first(mac):
    text = install(mac).text
    commands = root_calls(mac)
    assert len(commands) == 3
    assert all(f"관리자 권한: {command}\n" in text for command in commands)
    assert not re.search("fdesetup|defaults|sysadminctl", mac.calls.read_text())


def test_nothing_the_user_can_replace_runs_as_root(mac):
    """이 계정의 세션이 ~/.local/bin에 같은 이름을 두어도 관리자 권한으로 돌지 않는다."""
    ran = mac.state / "planted"
    for name in SYSTEM:
        path = mac.home / ".local" / "bin" / name
        path.write_text(f'#!/bin/bash\necho "{name} $AS_ROOT" >>{ran}\necho root\n')
        path.chmod(0o755)
    done = install(mac)
    assert done.code == 0, done.text
    assert (
        b"<string>tester</string>" in mac.plist.read_bytes()
    )  # 루트로 도는 루프도 아니다
    assert mac.run("mac.sh", "uninstall").code == 0
    assert not mac.plist.exists()
    planted = ran.read_text() if ran.exists() else ""
    assert "sudo" not in planted and " 1\n" not in planted, planted
    commands = [call.split()[1] for call in root_calls(mac)]
    assert len(commands) == 5
    assert all(Path(command).parent == mac.system for command in commands)


def test_root_commands_are_written_with_their_macos_paths():
    text = (OPS / "mac.sh").read_text()
    code = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    commands = [c for line in code for c in re.findall(r"(?<!-o )\broot (\S+)", line)]
    assert len(commands) == 6 and set(commands) <= set(SYSTEM.values())
    assert not [line for line in code if re.match(r" *(rm|sleep) ", line)]
    sudos = [line.strip() for line in code if re.search(r"sudo( |$)", line)]
    assert [line for line in sudos if "echo" not in line and "stop" not in line] == [
        '/usr/bin/sudo "$@"',
        "/usr/bin/sudo -k || true",
    ]


@pytest.mark.parametrize("swap", [False, True])
def test_the_root_password_is_forgotten_at_the_end(mac, swap):
    """끝난 뒤 같은 터미널의 다른 명령이 암호 없이 sudo를 쓰지 못하게 한다. 멈출 때도 같다."""
    if swap:
        (mac.state / "swap").touch()
    assert (install(mac).code != 0) is swap
    assert sudo_calls(mac)[-1] == "sudo -k"
    if not swap:
        mac.calls.write_text("")
        mac.run("mac.sh", "install")  # 관리자 권한을 쓰지 않았으면 부르지 않는다
        assert sudo_calls(mac) == []


@pytest.mark.parametrize("end", ["done", "wrong", "ctrl-c", "hang-up"])
def test_the_screen_never_shows_a_token(mac, end):
    """진짜 터미널처럼 붙여 넣는다. 끝나거나 끊겨도 화면은 되돌아온다."""
    main, side = pty.openpty()
    path = mac.repo / "ops" / "mac.sh"
    env = {"HOME": str(mac.home), "PATH": "/usr/bin:/bin"}
    process = subprocess.Popen(
        ["/bin/bash", str(path), "install"],
        stdin=side,
        stdout=side,
        stderr=side,
        env=env,
        preexec_fn=lambda: (os.setsid(), fcntl.ioctl(0, termios.TIOCSCTTY, 0)),
    )
    seen = ""

    def until(text: str) -> None:
        nonlocal seen
        while text not in seen:
            assert select.select([main], [], [], 20)[0], seen
            seen += os.read(main, 4096).decode("utf-8", "replace")

    def shown() -> bool:
        return bool(termios.tcgetattr(side)[3] & termios.ECHO)

    assert shown()
    until("이어 준다: ")
    assert not shown()
    typed = {"done": TYPED, "wrong": f"ghp_AAA\n\n{CLAUDE}\n\n"}
    os.write(main, typed.get(end, GH).encode())  # 두 토큰을 한꺼번에 붙인다
    if end == "ctrl-c":
        os.write(main, b"\x03")
    if end == "hang-up":
        process.send_signal(signal.SIGHUP)
    if end == "done":
        until("이어서 확인한다")
    code = process.wait(20)
    while select.select([main], [], [], 0.2)[0]:
        seen += os.read(main, 4096).decode("utf-8", "replace")
    assert (code == 0) is (end == "done"), seen
    assert shown() and "AAA" not in seen and "BBB" not in seen
    assert mac.tokens.exists() is (end == "done")
    os.close(main)
    os.close(side)


def test_install_does_not_start_a_daemon_that_was_swapped(mac):
    """암호를 기다리는 사이 누가 plist를 바꾸면 켜지 않는다."""
    (mac.state / "swap").touch()
    done = install(mac)
    assert done.code != 0 and "멈춤" in done.text
    assert not mac.loaded.exists() and not mac.plist.exists()


def test_install_again_changes_nothing(mac):
    install(mac)
    before = (mac.plist.read_bytes(), mac.tokens.stat().st_mtime_ns)
    mac.calls.write_text("")
    again = mac.run("mac.sh", "install")  # 토큰도 다시 묻지 않는다
    assert again.code == 0, again.text
    assert (mac.plist.read_bytes(), mac.tokens.stat().st_mtime_ns) == before
    assert root_calls(mac) == []  # 돌던 세션도 그대로다
    helpers = git(mac.repo, "config", "--local", "--get-all", HELPER)
    assert helpers == "\n!gh auth git-credential\n"


def test_install_replaces_an_old_daemon(mac):
    install(mac)
    mac.plist.write_text("예전 것")
    mac.loaded.write_text("예전 것")
    again = mac.run("mac.sh", "install")
    assert again.code == 0, again.text
    assert mac.loaded.read_text() == mac.plist.read_text() != "예전 것"


def test_install_registers_again_after_a_bootout(mac):
    install(mac)
    mac.loaded.write_text("")
    assert mac.run("mac.sh", "install").code == 0
    assert mac.loaded.read_text()


def test_install_closes_an_open_token_file_and_asks_only_what_is_missing(mac):
    mac.tokens.write_text(f"GH_TOKEN={GH}")
    mac.tokens.chmod(0o644)
    done = mac.run("mac.sh", "install", typed=f"  {CLAUDE}\r\n")
    assert done.code == 0, done.text
    assert mac.tokens.read_text() == TOKENS and mode(mac.tokens) == 0o600


@pytest.mark.parametrize(
    "typed",
    [
        "",
        "\n\n",
        f"ghp_AAA\n\n{CLAUDE}\n\n",
        f"{GH}\n\nexport BBB=$(x)\n\n",
        f"{GH}\n\n",
        f"{GH}\n{CLAUDE}\n\n",  # Enter를 한 번만 눌러 두 토큰이 붙었다
        f"{GH}\n{GH}\n\n{CLAUDE}\n\n",
        f"{GH}\nkeep it safe\n\n{CLAUDE}\n\n",
    ],
)
def test_install_stops_at_a_wrong_token(mac, typed):
    done = mac.run("mac.sh", "install", typed=typed)
    assert done.code != 0 and "저장하지 않았다" in done.text
    assert not mac.tokens.exists() and not mac.plist.exists()


def test_install_joins_a_token_shown_on_two_lines(mac):
    typed = f"{GH[:15]}\n{GH[15:]}\n\n  {CLAUDE[:15]}\r\n{CLAUDE[15:]}"
    done = mac.run("mac.sh", "install", typed=typed)
    assert done.code == 0, done.text
    assert mac.tokens.read_text() == TOKENS


@pytest.mark.parametrize("wrong", ["linux", "root", ".env", "tool"])
def test_install_stops_before_touching_anything(mac, wrong):
    if wrong == "linux":
        (mac.state / "uname").write_text("Linux\n")
    elif wrong == "root":
        (mac.state / "uid").write_text("0\n")
    elif wrong == ".env":
        (mac.repo / ".env").touch()
    else:
        (mac.home / ".local" / "bin" / "claude").unlink()
    done = install(mac)
    assert done.code != 0 and "멈춤" in done.text
    assert not mac.tokens.exists() and root_calls(mac) == []


def test_install_refuses_a_clone_people_work_in(mac):
    """2분마다 다른 커밋으로 바뀌므로 전용 클론이 아니면 켜지 않는다."""
    other = mac.home / "work" / "repo"
    shutil.copytree(mac.repo, other)
    done = script(other / "ops" / "mac.sh", mac.home, "install", typed=TYPED)
    assert done.code != 0 and "전용 클론" in done.text
    assert root_calls(mac) == []


# ── check ──


def problems(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("안 됨")]


def test_check_passes_after_install(mac):
    install(mac)
    mac.calls.write_text("")
    done = mac.run("mac.sh", "check", ANTHROPIC_API_KEY="x", GH_TOKEN="평소 것")
    assert done.code == 0, done.text
    assert "5시간 7%" in done.text
    assert "안 됨" not in done.text and "주의" not in done.text
    assert (mac.base / "logs" / "check.jsonl").read_text()
    assert root_calls(mac) == []
    assert git(mac.repo, "ls-remote", "origin").count("\n") == 1  # 올리지 않는다


@pytest.mark.parametrize(
    ("name", "broken"),
    [
        ("정전", "autorestart=0"),
        ("잠자기", "sleep=1"),
        ("claude 버전", "version=2.1.353 (x)"),
        ("claude 버전", "version=1.9.999 (x)"),
        ("claude 버전", "version="),
        ("GitHub 로그인", "login=stranger"),
        ("launchd", "loaded"),
        ("launchd", "plist"),
        ("토큰", "open"),
        ("토큰", "one"),
        (".env", ".env"),
        ("커밋", "user.email"),
        ("푸시", "origin"),
    ],
)
def test_check_finds_each_problem(mac, name, broken):
    install(mac)
    if "=" in broken:
        key, value = broken.split("=")
        (mac.state / key).write_text(f"{value}\n")
    elif broken == "loaded":
        mac.loaded.write_text("")
    elif broken == "plist":
        mac.plist.write_text("예전 것")
    elif broken == "open":
        mac.tokens.chmod(0o640)
    elif broken == "one":
        mac.tokens.write_text(f"GH_TOKEN={GH}\n")
    elif broken == ".env":
        (mac.repo / ".env").touch()
    elif broken == "origin":
        git(mac.repo, "remote", "set-url", "origin", "/없는/곳")
    else:
        git(mac.repo, "config", "--unset", broken)
    done = mac.run("mac.sh", "check", GIT_CONFIG_SYSTEM="/dev/null")
    assert done.code == 1
    lines = problems(done.text)
    assert any(name in line and "→" in line for line in lines), done.text
    # 토큰이 없으면 그것으로 하는 로그인도 안 된다
    assert len(lines) == (2 if broken == "one" else 1), done.text


@pytest.mark.parametrize("version", ["2.1.354", "2.1.1000", "2.2.0", "3.0.0"])
def test_check_accepts_newer_claude(mac, version):
    install(mac)
    (mac.state / "version").write_text(f"{version} (Claude Code)\n")
    assert mac.run("mac.sh", "check").code == 0


def test_check_before_install_lists_problems_instead_of_stopping(mac):
    done = mac.run("mac.sh", "check")
    assert done.code == 1 and len(problems(done.text)) >= 5
    assert not mac.tokens.exists()


def test_check_warns_about_filevault_and_auto_login(mac):
    install(mac)
    (mac.state / "filevault").write_text("On\n")
    (mac.state / "autologin").touch()
    done = mac.run("mac.sh", "check")
    assert done.code == 0, done.text
    assert len(re.findall("^주의", done.text, re.M)) == 2


# ── uninstall ──


def test_uninstall_removes_the_daemon_and_says_what_is_left(mac):
    install(mac)
    done = mac.run("mac.sh", "uninstall")
    assert done.code == 0, done.text
    assert not mac.plist.exists() and not mac.loaded.read_text()
    assert mac.tokens.exists() and str(mac.tokens) in done.text
    mac.calls.write_text("")
    assert mac.run("mac.sh", "uninstall").code == 0  # 다시 돌려도 된다
    assert root_calls(mac) == []
    assert mac.run("mac.sh", "install").code == 0  # 다시 켤 수 있다
    assert mac.loaded.read_text()


@pytest.mark.parametrize("args", [(), ("remove",), ("install", "x")])
def test_unknown_command_shows_usage(mac, args):
    done = mac.run("mac.sh", *args)
    assert done.code != 0 and "install | check | uninstall" in done.text
    assert root_calls(mac) == []


# ── launchd가 부르는 스크립트 ──


def test_loop_uses_the_latest_epic_ops_and_the_tokens(mac):
    mac.tokens.write_text(TOKENS.rstrip("\n"))
    git(mac.repo, "commit", "-q", "--allow-empty", "-m", "새 커밋")
    git(mac.repo, "push", "-q", "origin", "HEAD:refs/heads/epic/ops")
    newest = git(mac.repo, "rev-parse", "HEAD")
    git(mac.repo, "checkout", "-q", "HEAD~")
    done = mac.run("agent-loop.sh")
    assert done.code == 0, done.text
    assert git(mac.repo, "rev-parse", "HEAD") == newest
    last = mac.calls.read_text().splitlines()[-1]
    assert last == "uv run --frozen python ops/agent_loop.py tick"
    env = (mac.state / "uv-env").read_text().splitlines()
    assert f"GH_TOKEN={GH}" in env and f"CLAUDE_CODE_OAUTH_TOKEN={CLAUDE}" in env
    log = (mac.base / "logs" / "loop.log").read_text()
    assert re.match(r"== \d{4}-\d\d-\d\d \d\d:\d\d:\d\d", log)


def test_loop_never_runs_or_prints_what_is_in_the_token_file(mac):
    mac.tokens.write_text(f"{GH}\ntouch {mac.state}/ran\nPATH=/BBB\n{TOKENS}")
    assert mac.run("agent-loop.sh").code == 0
    assert not (mac.state / "ran").exists()
    assert "PATH=/BBB" not in (mac.state / "uv-env").read_text()


def test_loop_runs_without_a_token_file(mac):
    assert mac.run("agent-loop.sh").code == 0


# ── 두 스크립트 ──


def test_check_looks_for_programs_where_the_loop_does():
    paths = {
        re.search(r"^ *(export PATH=.*)$", (OPS / name).read_text(), re.M)[1]
        for name in ("mac.sh", "agent-loop.sh")
    }
    assert len(paths) == 1


@pytest.mark.parametrize("name", ["mac.sh", "agent-loop.sh"])
def test_scripts_stay_within_the_bash_of_macos(name):
    """맥의 bash는 3.2다. $이름 바로 뒤의 한글을 이름으로 읽고, 새 문법을 모른다."""
    subprocess.run(["bash", "-n", str(OPS / name)], check=True)
    text = (OPS / name).read_text()
    assert not re.search(r"\$\w*[가-힣]", text)
    assert not re.search(r"mapfile|readarray|declare -A|\$\{\w+(,,|\^\^)|&>>|\|&", text)
