"""CI의 migration-gate — 마이그레이션이 든 PR은 빨갛다. 실제 git 저장소로 스크립트를 실행한다."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
VERSIONS = "maple_mate/alembic/versions"
BLOCKED = "main에는 소유자가 직접 동의한 뒤에만 병합한다"
UNKNOWN = "비교할 수 없다"


def git(cwd: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    return subprocess.run(
        ["git", "-C", str(cwd), *who, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def write(repo: Path, name: str, text: str = "x\n") -> None:
    (repo / name).parent.mkdir(parents=True, exist_ok=True)
    (repo / name).write_text(text, encoding="utf-8")


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "c")


@pytest.fixture
def repo(tmp_path) -> Path:
    """대상 브랜치 renewal과 작업 브랜치 work. 지금은 work에 있다."""
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "renewal")
    for name in (f"{VERSIONS}/old.py", "maple_mate/alembic/env.py", "alembic.ini"):
        write(path, name, f"{name}\n" * 20)
    write(path, "maple_mate/models.py")
    commit(path)
    git(path, "checkout", "-q", "-b", "work")
    return path


def merge(repo: Path) -> None:
    """깃허브가 PR마다 만드는 머지 커밋(refs/pull/<n>/merge)처럼 대상 브랜치에 합친다."""
    commit(repo)
    git(repo, "checkout", "-q", "--detach", "renewal")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge", "work")


def gate(repo: Path) -> tuple[int, str, str]:
    """(종료 코드, 로그, 실행 요약)"""
    summary = repo.parent / "summary.md"
    summary.write_text("")
    done = subprocess.run(
        ["bash", str(ROOT / "ops" / "migration_gate.sh")],
        cwd=repo,
        env=os.environ | {"GITHUB_STEP_SUMMARY": str(summary)},
        capture_output=True,
        text=True,
    )
    return done.returncode, done.stdout + done.stderr, summary.read_text()


def add(repo):
    write(repo, f"{VERSIONS}/new.py")
    return f"A\t{VERSIONS}/new.py"


def modify(repo):
    write(repo, f"{VERSIONS}/old.py")
    return f"M\t{VERSIONS}/old.py"


def delete(repo):
    (repo / VERSIONS / "old.py").unlink()
    return f"D\t{VERSIONS}/old.py"


def rename(repo):
    git(repo, "mv", f"{VERSIONS}/old.py", f"{VERSIONS}/renamed.py")
    return f"A\t{VERSIONS}/renamed.py"


def move_out(repo):
    git(repo, "mv", f"{VERSIONS}/old.py", "maple_mate/old.py")
    return f"D\t{VERSIONS}/old.py"


def change_env(repo):
    write(repo, "maple_mate/alembic/env.py")
    return "M\tmaple_mate/alembic/env.py"


def change_ini(repo):
    write(repo, "alembic.ini")
    return "M\talembic.ini"


@pytest.mark.parametrize(
    "change", [add, modify, delete, rename, move_out, change_env, change_ini]
)
def test_migration_changes_fail_and_are_listed(repo, change):
    line = change(repo)
    write(repo, "maple_mate/other.py")
    merge(repo)
    code, log, summary = gate(repo)
    assert code == 1
    assert BLOCKED in log
    assert line in log.splitlines() and line in summary.splitlines()
    assert "other.py" not in log


def test_every_migration_of_the_branch_is_listed(repo):
    """여러 커밋에 나뉘어 있어도 모두 보인다. renewal에서 main으로 가는 PR이 그렇다."""
    write(repo, f"{VERSIONS}/one.py")
    commit(repo)
    write(repo, f"{VERSIONS}/two.py")
    commit(repo)
    merge(repo)
    summary = gate(repo)[2]
    assert "one.py" in summary and "two.py" in summary


def test_other_changes_pass(repo):
    write(repo, "maple_mate/models.py", "y\n")
    write(repo, "docs/alembic/versions.md", "maple_mate/alembic/versions/new.py\n")
    merge(repo)
    code, log, summary = gate(repo)
    assert (code, summary) == (0, "")
    assert BLOCKED not in log


def test_migrations_already_in_the_target_branch_pass(repo):
    write(repo, "maple_mate/models.py", "y\n")
    commit(repo)
    git(repo, "checkout", "-q", "renewal")
    write(repo, f"{VERSIONS}/new.py")
    commit(repo)
    git(repo, "checkout", "-q", "work")
    merge(repo)
    assert gate(repo)[0] == 0


def shallow(repo: Path, depth: int) -> Path:
    path = repo.parent / f"depth{depth}"
    git(repo, "checkout", "-q", "-b", "pull")
    url = f"file://{repo}"
    git(repo, "clone", "-q", f"--depth={depth}", "-b", "pull", url, str(path))
    return path


def test_works_with_the_history_that_ci_fetches(repo):
    job = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    checkout, run = job["jobs"]["migration-gate"]["steps"]
    assert run == {"run": "bash ops/migration_gate.sh"}
    write(repo, f"{VERSIONS}/new.py")
    merge(repo)
    code, log, _ = gate(shallow(repo, checkout["with"]["fetch-depth"]))
    assert code == 1 and BLOCKED in log


def test_fails_when_it_cannot_compare(repo):
    write(repo, "maple_mate/models.py", "y\n")
    commit(repo)
    assert gate(repo)[0] == 1  # 머지 커밋이 아니다
    merge(repo)
    code, log, _ = gate(shallow(repo, 1))  # 부모 커밋이 없다
    assert code == 1 and UNKNOWN in log and BLOCKED not in log


def test_gate_runs_only_on_pull_requests():
    """푸시에서 빨개지면 머지한 뒤의 에픽 브랜치와 main이 계속 빨갛다."""
    ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text("utf-8"))
    job = ci["jobs"]["migration-gate"]
    assert job["if"] == "github.event_name == 'pull_request'"
    assert "continue-on-error" not in job
