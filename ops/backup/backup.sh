#!/bin/bash
# 운영 DB를 떠서 저장소에 올리고 최근 7개를 남긴다 (#159). Railway의 예약 서비스가 매일 실행한다.
# 접속 정보와 키는 환경 변수로만 받는다. 인자로 넘기면 프로세스 목록에 보인다.
set -euo pipefail
umask 077

KEEP=7
# 확인하기 전의 이름. 아래에서 세는 이름과 달라, 지우지 못해도 확인된 백업을 밀어내지 않는다
UNVERIFIED=db/unverified.dump

step="변수 확인"
uploaded=""
tmp=$(mktemp -d)
finish() {
  local code=$?
  rm -rf "$tmp"
  [ -z "$uploaded" ] || aws s3 rm "s3://$BACKUP_BUCKET/$UNVERIFIED" --only-show-errors ||
    echo "확인 전 파일을 지우지 못했다: $UNVERIFIED. 다음 백업이 덮어쓰고 지운다" >&2
  [ "$code" = 0 ] || echo "백업 실패: $step" >&2
}
trap finish EXIT

fail() {
  echo "$1" >&2
  exit 1
}

hash_of() { sha256sum < "$1" | cut -d ' ' -f 1; }

missing=""
for name in PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE AWS_ACCESS_KEY_ID \
  AWS_SECRET_ACCESS_KEY AWS_DEFAULT_REGION AWS_ENDPOINT_URL BACKUP_BUCKET; do
  [ -n "${!name:-}" ] || missing="$missing $name"
done
[ -z "$missing" ] || fail "비어 있는 변수:$missing"

step="DB 뜨기"
key="db/maple-mate-$(date -u +%Y%m%dT%H%M%SZ).dump"
pg_dump --format=custom --file="$tmp/new"
pg_restore --list "$tmp/new" > /dev/null
hash=$(hash_of "$tmp/new")

step="올리기"
uploaded=1
aws s3 cp "$tmp/new" "s3://$BACKUP_BUCKET/$UNVERIFIED" --only-show-errors

step="올린 파일 확인"
aws s3 cp "s3://$BACKUP_BUCKET/$UNVERIFIED" "$tmp/back" --only-show-errors
[ "$(hash_of "$tmp/back")" = "$hash" ] || fail "다시 받은 파일이 올린 파일과 다르다"
pg_restore --list "$tmp/back" > /dev/null

step="확인된 이름으로 복사 ($key)"
aws s3api copy-object --bucket "$BACKUP_BUCKET" --copy-source "$BACKUP_BUCKET/$UNVERIFIED" \
  --key "$key" > /dev/null

# 여기까지 와야 지운다. 이름이 우리 것인 파일만 본다. 이름순이 시간순이다
step="오래된 파일 정리"
files=$(aws s3api list-objects-v2 --bucket "$BACKUP_BUCKET" --prefix db/ \
  --query 'Contents[].Key' --output text | tr '\t' '\n' |
  grep -E '^db/maple-mate-[0-9]{8}T[0-9]{6}Z\.dump$' | sort -r)
[ "$(head -n 1 <<< "$files")" = "$key" ] || fail "새 파일이 목록에서 가장 최근이 아니다"
old=$(tail -n "+$((KEEP + 1))" <<< "$files")
for file in $old; do
  aws s3 rm "s3://$BACKUP_BUCKET/$file" --only-show-errors
  echo "삭제: $file"
done

# 봇의 /health가 읽는다 (maple_mate/notification/scheduler.py)
step="성공 시각 기록"
psql -X -q -v ON_ERROR_STOP=1 -c "INSERT INTO notice_state (category, updated_at)
  VALUES ('job:db_backup', now())
  ON CONFLICT (category) DO UPDATE SET updated_at = excluded.updated_at"

echo "백업 완료: $key"
echo "크기: $(($(wc -c < "$tmp/new")))바이트"
echo "SHA-256: $hash"
