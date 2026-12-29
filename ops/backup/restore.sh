#!/bin/bash
# 백업 파일을 DB에 넣는다 (#159). 절차는 docs/db-backup.md.
#   restore.sh <파일>             빈 DB에만 넣는다
#   restore.sh <파일> --replace   지금 있는 테이블을 모두 지우고 넣는다
# 넣을 DB는 PGHOST, PGPORT, PGUSER, PGPASSWORD, PGDATABASE로 받는다.
set -euo pipefail
umask 077

dump=${1:-}
replace=${2:-}
if [ ! -r "$dump" ] || [ $# -gt 2 ] || { [ -n "$replace" ] && [ "$replace" != --replace ]; }; then
  echo "사용법: restore.sh <읽을 수 있는 백업 파일> [--replace]" >&2
  exit 1
fi

if [ -z "${PGDATABASE:-}" ]; then
  echo "PGDATABASE가 비어 있다. 넣을 DB 이름을 적는다" >&2
  exit 1
fi
echo "넣을 DB: $PGDATABASE (${PGHOST:-이 컴퓨터})"

tables=$(psql -X -At -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
if [ "$tables" != 0 ] && [ -z "$replace" ]; then
  echo "이 DB에 테이블이 ${tables}개 있다. 지우고 넣으려면 --replace를 붙인다" >&2
  exit 1
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
pg_restore --no-owner --no-privileges --file="$tmp/restore.sql" "$dump"

# 백업에 없는 새 테이블까지 지워야 해서 pg_restore --clean 대신 스키마를 새로 만든다.
# 한 트랜잭션이라 도중에 실패하면 전부 취소된다
reset=""
[ -z "$replace" ] || reset="DROP SCHEMA public CASCADE;
CREATE SCHEMA public AUTHORIZATION pg_database_owner;
GRANT USAGE ON SCHEMA public TO PUBLIC;"
psql -X -q -v ON_ERROR_STOP=1 --single-transaction -c "$reset" -f "$tmp/restore.sql" > /dev/null

psql -X -f "$(dirname "$0")/check.sql"
