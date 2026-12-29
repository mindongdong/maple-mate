"""DB 백업·복구 스크립트의 판단 (#159). 가짜 도구를 PATH에 두고 스크립트를 실제로 실행한다.

진짜 Postgres와 이미지로 하는 복구는 CI의 `ops/backup/ci_test.sh`가 본다.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

BACKUP = Path(__file__).resolve().parents[1] / "ops" / "backup"
NAME = re.compile(r"maple-mate-\d{8}T\d{6}Z\.dump")
UNVERIFIED = re.compile(r"db/unverified-\d{8}T\d{6}Z-\w+\.dump")
OLD = [f"db/maple-mate-202001{day:02}T194000Z.dump" for day in range(1, 10)]
OTHERS = [
    "db/notes.txt",
    "db/maple-mate-20200101.dump",
    "db/maple-mate-20200101T194000Z.dump.old",
    "db/old/maple-mate-20200101T194000Z.dump",
    "db/unverified-notes.txt",
    "other/maple-mate-20200101T194000Z.dump",
]

# 저장소는 $FAKE/bucket 폴더다. 받은 인자를 모두 calls에 남기고, fail에 적힌 일은 실패한다
FAKE = """#!/bin/bash
set -euo pipefail
tool=$(basename "$0")
echo "$tool $*" >> "$FAKE/calls"
fails() { grep -qx "$1" "$FAKE/fail" 2>/dev/null; }
# overlap에 적힌 때에 다른 백업 하나가 처음부터 끝까지 돈다. 이름은 초까지라 1초를 띄운다
overlap() {
  [ "$(cat "$FAKE/overlap" 2>/dev/null)" = "$1" ] || return 0
  rm "$FAKE/overlap"; sleep 1.1
  bash "$BACKUP_SH" > "$FAKE/inner" 2>&1 || true
}
"""
TOOLS = {
    "pg_dump": """
for arg in "$@"; do case "$arg" in --file=*) out=${arg#--file=};; esac; done
head -c 3000 /dev/urandom > "$out"
if fails pg_dump; then echo "pg_dump: error: connection failed" >&2; exit 1; fi
""",
    "pg_restore": """
fails pg_restore && exit 1
for arg in "$@"; do case "$arg" in --file=*) echo "-- dump" > "${arg#--file=}";; esac; done
""",
    "psql": """
fails psql && exit 1
case "$*" in
  *pg_tables*) cat "$FAKE/tables";;
  *transaction_read_only*) if [[ "${PGOPTIONS:-}" == *read_only=on* ]]; then echo on; else echo off; fi;;
esac
""",
    "aws": """
path() { echo "$FAKE/bucket/${1#s3://test-bucket/}"; }
case "$1 $2" in
  "s3 cp")
    if [[ "$4" == s3://* ]]; then
      fails upload && exit 1
      mkdir -p "$(dirname "$(path "$4")")"; cp "$3" "$(path "$4")"
      overlap uploaded
    else
      fails download && exit 1
      cp "$(path "$3")" "$4"
      if fails corrupt; then echo x >> "$4"; fi
    fi;;
  "s3 rm") fails rm && exit 1; rm -f "$(path "$3")";;
  "s3api copy-object")
    fails copy && exit 1
    overlap checked
    while [ $# -gt 0 ]; do
      case "$1" in --copy-source) from=${2#test-bucket/};; --key) to=$2;; esac; shift
    done
    if fails empty-copy; then : > "$FAKE/bucket/$to"; else cp "$FAKE/bucket/$from" "$FAKE/bucket/$to"; fi;;
  "s3api list-objects-v2")
    fails list && exit 1
    cd "$FAKE/bucket"
    find db -type f | if fails hide-new; then grep maple-mate-2020; else cat; fi | paste -s -;;
  *) exit 2;;
esac
""",
}


class Fake:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bucket = root / "bucket"
        (root / "bin").mkdir()
        (root / "tmp").mkdir()
        (self.bucket / "db").mkdir(parents=True)
        (root / "tables").write_text("0\n")
        for name, body in TOOLS.items():
            tool = root / "bin" / name
            tool.write_text(FAKE + body)
            tool.chmod(0o755)
        self.secrets = {
            name: secrets.token_hex(16)
            for name in ("PGPASSWORD", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")
        }
        self.env = {
            "PATH": f"{root / 'bin'}:{os.environ['PATH']}",
            "TMPDIR": str(root / "tmp"),
            "FAKE": str(root),
            "BACKUP_SH": str(BACKUP / "backup.sh"),
            "PGHOST": "db.test",
            "PGPORT": "5432",
            "PGUSER": "maple",
            "PGDATABASE": "maple",
            "AWS_DEFAULT_REGION": "auto",
            "AWS_ENDPOINT_URL": "https://storage.test",
            "BACKUP_BUCKET": "test-bucket",
            **self.secrets,
        }

    def put(self, *names: str) -> None:
        for name in names:
            (self.bucket / name).parent.mkdir(parents=True, exist_ok=True)
            (self.bucket / name).write_text(name)

    def files(self) -> set[str]:
        paths = self.bucket.rglob("*")
        return {str(p.relative_to(self.bucket)) for p in paths if p.is_file()}

    def fail(self, *what: str) -> None:
        (self.root / "fail").write_text("\n".join(what) + "\n")

    def calls(self) -> str:
        path = self.root / "calls"
        return path.read_text() if path.exists() else ""

    def run(self, script: str, *args: str) -> tuple[int, str]:
        done = subprocess.run(
            ["bash", str(BACKUP / script), *args],
            env=self.env,
            capture_output=True,
            text=True,
        )
        log = done.stdout + done.stderr
        for value in self.secrets.values():
            assert value not in log + self.calls()
        assert not list((self.root / "tmp").iterdir())  # 덤프를 남기지 않는다
        return done.returncode, log


@pytest.fixture
def fake(tmp_path) -> Fake:
    return Fake(tmp_path)


def test_keeps_the_seven_newest_and_never_touches_other_files(fake):
    fake.put(*OLD, *OTHERS)
    code, log = fake.run("backup.sh")
    assert code == 0, log
    (new,) = fake.files() - set(OLD) - set(OTHERS)
    assert NAME.fullmatch(new.removeprefix("db/"))
    assert fake.files() == {new, *OLD[-6:], *OTHERS}
    assert new in log
    assert hashlib.sha256((fake.bucket / new).read_bytes()).hexdigest() in log
    assert "job:db_backup" in fake.calls()


def test_deletes_nothing_until_there_are_more_than_seven(fake):
    fake.put(*OLD[:6])
    assert fake.run("backup.sh")[0] == 0
    assert set(OLD[:6]) < fake.files() and len(fake.files()) == 7
    assert "s3 rm s3://test-bucket/db/maple-mate" not in fake.calls()


@pytest.mark.parametrize(
    "what",
    [
        "pg_dump",
        "pg_restore",
        "upload",
        "download",
        "corrupt",
        "copy",
        "empty-copy",  # 복사가 성공이라 답하고 내용이 다르다
    ],
)
def test_a_failed_backup_deletes_nothing_and_is_not_recorded(fake, what):
    fake.put(*OLD, *OTHERS)
    fake.fail(what)
    code, log = fake.run("backup.sh")
    assert code != 0 and "백업 실패" in log
    assert fake.files() == {*OLD, *OTHERS}  # 확인에 실패한 자기 파일도 남지 않는다
    assert "job:db_backup" not in fake.calls()
    if what in ("pg_dump", "pg_restore"):
        assert "aws" not in fake.calls()


def test_unverified_files_never_push_out_verified_backups(fake):
    """확인 실패가 이어지고 지우지도 못한 뒤 한 번 성공해도, 확인된 백업은 하나만 밀려난다."""
    fake.put(*OLD[:7], *OTHERS)
    fake.fail("corrupt", "rm")
    for count in (1, 2):
        code, log = fake.run("backup.sh")
        assert code != 0 and "백업 실패: 올린 파일 확인" in log
        left = fake.files() - {*OLD, *OTHERS}
        assert len(left) == count and all(UNVERIFIED.fullmatch(name) for name in left)
        assert any(name in log for name in left)
    fake.fail()
    assert fake.run("backup.sh")[0] == 0
    (new,) = fake.files() - {*OLD, *OTHERS, *left}
    assert NAME.fullmatch(new.removeprefix("db/"))
    # 방금 것은 겹쳐 도는 실행의 것일 수 있어 두고, 하루가 지난 것만 치운다
    assert fake.files() == {new, *OLD[1:7], *OTHERS, *left}


def test_removes_unverified_files_older_than_a_day(fake):
    now = datetime.now(UTC)
    old, recent = (
        f"db/unverified-{now - timedelta(hours=hours):%Y%m%dT%H%M%SZ}-Ab3.dump"
        for hours in (25, 23)
    )
    fake.put(old, recent, *OTHERS)
    assert fake.run("backup.sh")[0] == 0
    (_new,) = fake.files() - {recent, *OTHERS}


def test_a_bad_copy_that_cannot_be_removed_is_named(fake):
    """백업 이름으로 남으면 7개에 세므로 손으로 지워야 한다."""
    fake.put(*OLD)
    fake.fail("empty-copy", "rm")
    code, log = fake.run("backup.sh")
    assert code != 0 and "백업 실패: 복사한 파일 확인" in log
    (bad,) = [name for name in fake.files() - set(OLD) if not UNVERIFIED.match(name)]
    assert f"지우지 못했다: {bad}" in log
    assert set(OLD) < fake.files() and "job:db_backup" not in fake.calls()


@pytest.mark.parametrize("when", ["uploaded", "checked"])
def test_overlapping_runs_do_not_touch_each_other(fake, when):
    fake.put(*OLD[:7])
    (fake.root / "overlap").write_text(when)
    _code, log = fake.run("backup.sh")
    # 먼저 시작한 쪽은 확인까지 마치고, 더 새 백업이 있어 정리에서 멈춘다
    assert "백업 실패: 오래된 파일 정리" in log
    inner = (fake.root / "inner").read_text()
    first, second = sorted(fake.files() - set(OLD))  # 두 백업만 남는다
    assert f"백업 완료: {second}" in inner
    second_hash = hashlib.sha256((fake.bucket / second).read_bytes()).hexdigest()
    assert second_hash in inner
    assert (fake.bucket / first).read_bytes() != (fake.bucket / second).read_bytes()
    assert set(OLD[1:7]) < fake.files()


def test_a_failed_listing_deletes_no_backup_and_is_not_recorded(fake):
    fake.put(*OLD, *OTHERS)
    fake.fail("list")
    code, log = fake.run("backup.sh")
    assert code != 0 and "백업 실패" in log
    (new,) = fake.files() - {*OLD, *OTHERS}  # 확인된 새 백업은 남긴다
    assert NAME.fullmatch(new.removeprefix("db/"))
    assert {*OLD, *OTHERS} < fake.files()
    assert "job:db_backup" not in fake.calls()


@pytest.mark.parametrize("case", ["hidden", "older"])
def test_deletes_nothing_when_the_new_file_is_not_the_newest(fake, case):
    """목록에 새 파일이 안 보이거나 시계가 틀리면 어느 것이 오래됐는지 알 수 없다."""
    fake.put(*OLD)
    if case == "hidden":
        fake.fail("hide-new")
    else:
        fake.put("db/maple-mate-29990101T000000Z.dump")
    before = fake.files()
    code, log = fake.run("backup.sh")
    assert code != 0 and "정리" in log
    assert before < fake.files()
    assert "job:db_backup" not in fake.calls()


def test_a_read_only_session_writes_nothing_to_the_db(fake):
    """리뉴얼 전에는 운영 DB에 한 줄도 쓰지 않게 읽기 전용으로 돌린다."""
    fake.put(*OLD)
    fake.env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    code, log = fake.run("backup.sh")
    assert code == 0 and "백업 완료" in log
    assert len(fake.files()) == 7
    assert "INSERT" not in fake.calls()


def test_a_backup_that_cannot_be_recorded_fails(fake):
    fake.fail("psql")
    code, log = fake.run("backup.sh")
    assert code != 0 and "기록" in log


def test_two_runs_on_the_same_day_keep_both_files(fake):
    assert fake.run("backup.sh")[0] == 0
    time.sleep(1.1)  # 이름은 초까지다
    assert fake.run("backup.sh")[0] == 0
    assert len(fake.files()) == 2


def test_missing_variables_are_named_without_values(fake):
    fake.env["AWS_ENDPOINT_URL"] = ""
    del fake.env["BACKUP_BUCKET"]
    code, log = fake.run("backup.sh")
    assert code != 0
    assert "AWS_ENDPOINT_URL" in log and "BACKUP_BUCKET" in log
    assert "db.test" not in log and fake.calls() == ""


@pytest.fixture
def dump(tmp_path) -> str:
    path = tmp_path / "some.dump"
    path.write_text("dump")
    return str(path)


def test_restore_refuses_a_database_with_tables(fake, dump):
    (fake.root / "tables").write_text("12\n")
    code, log = fake.run("restore.sh", dump)
    assert code != 0 and "--replace" in log
    assert "pg_restore" not in fake.calls() and "transaction" not in fake.calls()


def test_restore_replaces_only_when_told_and_in_one_transaction(fake, dump):
    assert fake.run("restore.sh", dump)[0] == 0
    assert "DROP SCHEMA" not in fake.calls()
    (fake.root / "calls").unlink()
    (fake.root / "tables").write_text("12\n")
    assert fake.run("restore.sh", dump, "--replace")[0] == 0
    (line,) = [c for c in fake.calls().splitlines() if "DROP SCHEMA" in c]
    assert "--single-transaction" in line and "ON_ERROR_STOP=1" in line


def test_restore_changes_nothing_when_the_dump_cannot_be_read(fake, dump):
    fake.fail("pg_restore")
    assert fake.run("restore.sh", dump, "--replace")[0] != 0
    assert "DROP SCHEMA" not in fake.calls()


def test_restore_shows_the_target_before_touching_it(fake, dump):
    fake.fail("psql")
    code, log = fake.run("restore.sh", dump, "--replace")
    assert code != 0 and log.splitlines()[0] == "넣을 DB: maple (db.test)"


def test_restore_stops_without_a_database_name(fake, dump):
    """비어 있으면 psql이 사용자 이름과 같은 DB에 넣는다."""
    fake.env["PGDATABASE"] = ""
    code, log = fake.run("restore.sh", dump, "--replace")
    assert code != 0 and "PGDATABASE" in log
    assert fake.calls() == ""


def test_restore_rejects_unknown_arguments(fake, dump):
    for args in ([], [dump, "--force"], [f"{dump}.none"]):
        assert fake.run("restore.sh", *args)[0] != 0
    assert fake.calls() == ""


def test_scripts_do_not_trace_commands():
    """set -x는 변수 값을 로그에 푼다."""
    for script in BACKUP.glob("*.sh"):
        assert not re.search(r"set -\w*x|xtrace", script.read_text(encoding="utf-8"))
