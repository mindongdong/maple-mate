#!/bin/bash
# CI의 migration-gate. PR의 머지 커밋에서 실행한다 (#138).
# 마이그레이션이 든 PR이면 목록을 보이고 실패한다. 동의를 받아도 초록이 되지 않는다.
# 에이전트와 소유자가 같은 계정이라, 동의했는지를 CI가 구분할 수 없다.
# 에픽 브랜치에는 이것만 빨간 채로 머지할 수 있다. main은 소유자의 직접 동의가 먼저다.
set -euo pipefail

# 부모 둘이 다 있어야 한다. 머지 커밋이 아니거나 얕은 클론이면 변경을 놓친다
if ! git rev-parse --verify --quiet 'HEAD^1^{commit}' >/dev/null ||
  ! git rev-parse --verify --quiet 'HEAD^2^{commit}' >/dev/null; then
  echo "::error::PR의 머지 커밋이 아니거나 부모 커밋이 없어 대상 브랜치와 비교할 수 없다"
  exit 1
fi

# 이름 바꾸기는 삭제와 추가로 본다. 폴더 밖으로 옮긴 것도 삭제로 보인다
changed=$(git diff --name-status --no-renames 'HEAD^1' HEAD -- \
  ':/maple_mate/alembic' ':/alembic.ini')
if [ -z "$changed" ]; then
  echo "마이그레이션이 없다"
  exit 0
fi

tee -a "${GITHUB_STEP_SUMMARY:-/dev/null}" <<END
## 이 PR의 마이그레이션

\`\`\`
$changed
\`\`\`

A는 추가, M은 수정, D는 삭제다. main에 병합하면 운영 DB에 바로 적용된다.
END
echo "::error::마이그레이션이 든 PR이다. main에는 소유자가 직접 동의한 뒤에만 병합한다"
exit 1
