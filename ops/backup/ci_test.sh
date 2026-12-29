#!/bin/bash
# CI의 migrations 잡에서 백업 이미지로 백업하고 복구해 본다 (#159).
# 마이그레이션을 올린 postgres DB를 복사해서 쓴다. 저장소는 가짜 S3 서버($S3_IMAGE)다.
set -euo pipefail
cd "$(dirname "$0")"

work=$(mktemp -d)
s3=""
finish() {
  [ -z "$s3" ] || docker rm -f "$s3" > /dev/null
  rm -rf "$work"
}
trap finish EXIT
chmod 755 "$work"  # 컨테이너의 postgres 사용자가 읽는다
# 가짜 저장소는 localhost라 버킷 이름을 주소 앞에 붙일 수 없다
printf '[default]\ns3 =\n    addressing_style = path\n' > "$work/aws-config"

fail() {
  echo "::error::$1"
  exit 1
}

run() {
  docker run --rm --network host -v "$work:/work:ro" \
    -e PGHOST=localhost -e PGPORT=5432 -e PGUSER=postgres -e PGPASSWORD=postgres \
    -e PGDATABASE="${db:-source}" \
    -e AWS_ACCESS_KEY_ID=test -e AWS_SECRET_ACCESS_KEY=test -e AWS_DEFAULT_REGION=us-east-1 \
    -e AWS_ENDPOINT_URL=http://localhost:5000 -e AWS_CONFIG_FILE=/work/aws-config \
    -e BACKUP_BUCKET=backup -e PGOPTIONS db-backup "$@"
}
sql() { run psql -X -At -v ON_ERROR_STOP=1 -c "$1"; }
check() { run psql -X -f check.sql; }
files() { run aws s3api list-objects-v2 --bucket backup --query 'Contents[].Key' --output text | tr '\t' '\n'; }

docker build -t db-backup .
[ "$(run id -u)" != 0 ] || fail "root로 돈다"
run pg_dump --version | grep -F ' 18.' || fail "pg_dump가 18이 아니다"
run bash -c 'aws --version && test -s "$AWS_CA_BUNDLE"'

s3=$(docker run -d --network host "$S3_IMAGE")
curl -s -o /dev/null --retry 30 --retry-delay 1 --retry-all-errors http://localhost:5000/

echo "== 준비: 옛 백업 8개, 남은 확인 전 파일 1개, 남의 파일 2개"
db=template1 sql "CREATE DATABASE source TEMPLATE postgres"
sql "INSERT INTO notice_state (category, last_identifier) VALUES ('ci-1', '한글 ''값'''), ('ci-2', NULL)"
sql "INSERT INTO user_profile (discord_user_id) VALUES (1)"
sql "INSERT INTO user_character (discord_user_id, ocid, maple_nickname) VALUES (1, 'ci', '한글')"
run bash -c 'set -e
  aws s3 mb s3://backup
  for name in maple-mate-2020010{1..8}T194000Z.dump unverified-20200101T194000Z-Ab3.dump notes.txt maple-mate-20200101.dump; do
    echo old | aws s3 cp - "s3://backup/db/$name"
  done'
before=$(check)

echo "== 읽기 전용으로 백업: DB에 쓰지 않는다"
PGOPTIONS="-c default_transaction_read_only=on" run
[ "$(sql "SELECT count(*) FROM notice_state WHERE category = 'job:db_backup'")" = 0 ] ||
  fail "읽기 전용인데 DB에 썼다"
[ "$(check)" = "$before" ] || fail "읽기 전용인데 DB가 바뀌었다"
run bash -c 'aws s3 rm "s3://backup/$(aws s3api list-objects-v2 --bucket backup --prefix db/maple-mate-2 \
  --query "Contents[-1].Key" --output text)"'

echo "== 백업"
run
listed=$(files)
new=$(grep -vE '/maple-mate-2020|notes' <<< "$listed")
expected=$(printf 'db/%s\n' maple-mate-2020010{3..8}T194000Z.dump notes.txt maple-mate-20200101.dump "${new#db/}")
[ "$(sort <<< "$listed")" = "$(sort <<< "$expected")" ] || fail "남은 파일이 다르다: $listed"
[ "$(sql "SELECT count(*) FROM notice_state WHERE category = 'job:db_backup'")" = 1 ] ||
  fail "성공 시각이 없다"

echo "== 새 DB에 복구"
run aws s3 cp "s3://backup/$new" - > "$work/new.dump"
db=template1 sql "CREATE DATABASE restored"
db=restored run bash restore.sh /work/new.dump
[ "$(db=restored check)" = "$before" ] || fail "복구한 내용이 다르다"

echo "== 바뀐 DB를 되돌리기"
sql "CREATE TABLE added_later (id int); DELETE FROM notice_state"
! run bash restore.sh /work/new.dump || fail "테이블이 있는 DB에 그냥 넣었다"
run bash restore.sh /work/new.dump --replace
[ "$(check)" = "$before" ] || fail "되돌린 내용이 다르다"

echo "== 되돌린 DB를 한 번 더 백업"
run
listed=$(files)
[ "$(grep -c 'T.*Z' <<< "$listed")" = 7 ] || fail "7개가 아니다: $listed"
grep -qxF "$new" <<< "$listed" || fail "앞의 백업이 사라졌다"
