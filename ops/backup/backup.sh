#!/bin/bash
# 운영 DB를 떠서 저장소에 올리고 최근 7개를 남긴다 (#159). Railway의 예약 서비스가 매일 실행한다.
# 접속 정보와 키는 환경 변수로만 받는다. 인자로 넘기면 프로세스 목록에 보인다.
set -euo pipefail
umask 077

KEEP=7
tmp=$(mktemp -d)
now=$(date -u +%Y%m%dT%H%M%SZ)
key="db/maple-mate-$now.dump"
# 확인하기 전의 이름. 아래에서 세는 이름과 달라, 지우지 못해도 확인된 백업을 밀어내지 않는다.
# 끝에 실행마다 다른 값을 붙여, 겹쳐 돌아도 서로의 파일을 건드리지 않는다
unverified="db/unverified-$now-${tmp##*.}.dump"

step="변수 확인"
discard=()  # 끝날 때 저장소에서 지울 파일
finish() {
  local code=$?
  rm -rf "$tmp"
  for file in "${discard[@]}"; do
    aws s3 rm "s3://$BACKUP_BUCKET/$file" --only-show-errors || echo "지우지 못했다: $file" >&2
  done
  [ "$code" = 0 ] || echo "백업 실패: $step" >&2
}
trap finish EXIT

fail() {
  echo "$1" >&2
  exit 1
}

hash_of() { sha256sum < "$1" | cut -d ' ' -f 1; }

# 저장소의 파일을 다시 받아 뜬 것과 같은지 본다
verify() {
  aws s3 cp "s3://$BACKUP_BUCKET/$1" "$tmp/back" --only-show-errors
  [ "$(hash_of "$tmp/back")" = "$hash" ] || fail "다시 받은 파일이 뜬 파일과 다르다: $1"
  pg_restore --list "$tmp/back" > /dev/null
}

missing=""
for name in PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE AWS_ACCESS_KEY_ID \
  AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION AWS_ENDPOINT_URL BACKUP_BUCKET; do
  [ -n "${!name:-}" ] || missing="$missing $name"
done
[ -z "$missing" ] || fail "비어 있는 변수:$missing"

step="DB 뜨기"
pg_dump --format=custom --file="$tmp/new"
pg_restore --list "$tmp/new" > /dev/null
hash=$(hash_of "$tmp/new")

step="올리기"
discard=("$unverified")
aws s3 cp "$tmp/new" "s3://$BACKUP_BUCKET/$unverified" --only-show-errors

step="올린 파일 확인"
verify "$unverified"

step="백업 이름으로 복사 ($key)"
discard+=("$key")
aws s3api copy-object --bucket "$BACKUP_BUCKET" --copy-source "$BACKUP_BUCKET/$unverified" \
  --key "$key" > /dev/null

step="복사한 파일 확인"
verify "$key"
discard=("$unverified")

# 여기까지 와야 지운다. 이름이 우리 것인 파일만 본다. 이름순이 시간순이다
step="오래된 파일 정리"
listed=$(aws s3api list-objects-v2 --bucket "$BACKUP_BUCKET" --prefix db/ \
  --query 'Contents[].Key' --output text | tr '\t' '\n')
files=$(grep -E '^db/maple-mate-[0-9]{8}T[0-9]{6}Z\.dump$' <<< "$listed" | sort -r)
[ "$(head -n 1 <<< "$files")" = "$key" ] || fail "새 파일이 목록에서 가장 최근이 아니다"
old=$(tail -n "+$((KEEP + 1))" <<< "$files")
# 앞의 실행이 지우지 못한 확인 전 파일. 하루가 안 된 것은 지금 겹쳐 도는 실행의 것일 수 있다
left=$(awk -v limit="db/unverified-$(date -u -d '1 day ago' +%Y%m%dT%H%M%SZ)" \
  '/^db\/unverified-[0-9]+T[0-9]+Z-[0-9A-Za-z]+\.dump$/ && $0 < limit' <<< "$listed")
for file in $old $left; do
  aws s3 rm "s3://$BACKUP_BUCKET/$file" --only-show-errors
  echo "삭제: $file"
done

# 봇의 /health가 읽는다 (maple_mate/notification/scheduler.py).
# PGOPTIONS로 읽기 전용으로 돌리면 DB에 쓰지 않는다. 그 기록을 읽는 봇이 운영에 나가기 전까지 그렇게 둔다
step="성공 시각 기록"
read_only=$(psql -X -At -v ON_ERROR_STOP=1 -c "SHOW transaction_read_only")
if [ "$read_only" = on ]; then
  echo "읽기 전용이라 성공 시각은 DB에 적지 않았다"
else
  psql -X -q -v ON_ERROR_STOP=1 -c "INSERT INTO notice_state (category, updated_at)
    VALUES ('job:db_backup', now())
    ON CONFLICT (category) DO UPDATE SET updated_at = excluded.updated_at"
fi

echo "백업 완료: $key"
echo "크기: $(($(wc -c < "$tmp/new")))바이트"
echo "SHA-256: $hash"
