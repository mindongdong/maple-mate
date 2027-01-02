# maple-mate 현재 상태

운영 환경과 진행 중인 에픽의 기준 문서다. 규칙은 [CLAUDE.md](../CLAUDE.md), 이슈별 진행은 GitHub 이슈에 있다. 값이 바뀌면 바꾸는 PR에서 같이 고친다.

마지막 확인: 2027-01-02

## 운영 환경

| 항목 | 상태 | 근거 |
| --- | --- | --- |
| 봇 배포 | Railway, 싱가포르 지역. main에 병합하면 바로 운영에 배포된다. `Wait for CI`가 켜져 있어 main의 CI가 끝난 뒤에 나간다([설정 3번](release-1.0.0.md#베타-전에-꼭), 2027-01-01 소유자가 켬). 지금 떠 있는 커밋은 0.2.2의 `f73fc1f`(#407)이고, 그 앞은 0.2.1의 `f1debc5`(#402)이다 | #178, #136, #137 (2027-01-02 총괄이 Railway에서 확인) |
| 빌드 | `Dockerfile`(2027-01-01 소유자가 배포 화면에서 확인). `railway.json`의 기한이 이날이라 [배포마다 다시 본다](release-1.0.0.md#6-확인). 봇은 root가 아닌 `mate` 사용자로 돌고 `/app`은 읽기만 한다 | [railway.json](../railway.json), [Dockerfile](../Dockerfile) |
| 실행 | 인스턴스 1개. 디스코드 봇, FastAPI, 스케줄러가 한 프로세스에서 돈다. 늘리지 않는다. 봇이 둘이면 디스코드 버튼과 명령을 둘 다 받아 두 번 처리하고, 넥슨 호출 간격도 따로 센다. 스케줄러 잡은 DB 잠금이 동시에 도는 것을 막지만, 한쪽이 끝난 뒤 다른 쪽이 시작하면 또 돈다. 정시 스케줄러 알림만은 사람마다 그날 보냈다는 표시를 남겨 다시 돌아도 한 번만 간다 | [railway.json](../railway.json), [main.py](../maple_mate/main.py), [bot/core.py](../maple_mate/bot/core.py), [notification/scheduler.py](../maple_mate/notification/scheduler.py) |
| 마이그레이션 | 컨테이너가 뜰 때 설정을 먼저 읽고, DB에 붙은 뒤 `alembic upgrade head`가 자동으로 돈다. 설정이 틀리면 DB에 닿기 전에 `기동 거부`와 변수의 이름을 남기고 코드 1로 끝난다. SQL 시간 상한(10초)은 봇의 연결에만 있어 긴 마이그레이션을 끊지 않는다. 레포에서 운영 DB에 적용하는 곳은 여기뿐이다. 그래서 마이그레이션이 든 main 병합은 [소유자의 직접 동의](../CLAUDE.md#소유자의-직접-동의)를 받은 뒤에만 한다. 마이그레이션이 든 PR은 CI의 `migration-gate`가 늘 빨갛고, 실행 요약에 목록이 있다. 에픽 브랜치에는 그 하나만 빨간 채로 머지할 수 있다 | [Dockerfile](../Dockerfile), [migration_gate.sh](../ops/migration_gate.sh) |
| 헬스체크 | `/health`. DB, 디스코드, 넥슨, 잡별 마지막 실행을 본다. DB와 디스코드가 함께 준비될 때까지 503이라 그 전에는 새 배포로 바뀌지 않는다. 한 번 준비된 뒤에는 고장이 나도 200이고 본문의 `status`가 `degraded`나 `down`이 된다 | [railway.json](../railway.json), [api/health.py](../maple_mate/api/health.py) |
| 재시작 | 실패로 끝나면 10회까지 자동으로 다시 시작한다. 뜰 때 DB에 붙지 못하면 1초부터 30초까지 간격을 늘리며 5분 기다린 뒤 코드 1로 끝나므로, 재시작 10번이면 55분쯤 버틴다. 틀린 설정과 비밀번호, 마이그레이션 오류는 바로 실패한다. **기다리는 동안에는 `/health`에 답이 없다.** 새 배포라면 300초 안에 뜨지 못할 때 실패로 끝나고 이전 배포가 남는다. 떠 있던 배포가 기다릴 때는 Railway가 답 없음을 보고 먼저 다시 켜 55분보다 빨리 다 쓸 수 있다. 간격은 모른다(#164) | [railway.json](../railway.json), [database/wait.py](../maple_mate/database/wait.py), #266 |
| 종료 | 배포가 바뀌면 Railway가 옛 봇에 SIGTERM을 보낸다. 봇은 잡, 강화 운을 기다리는 화면, 강화 기록 받기, 넥슨, 공유 링크의 저장소, DB의 순서로 정리하고 코드 0으로 끝난다. Railway가 기다리는 시간은 따로 넣지 않으면 0초([문서](https://docs.railway.com/variables/reference))라 정리하기 전에 끊길 수 있다. 저장된 것은 잃지 않는다. 강화 기록은 받던 하루치 둘까지를 다시 받고, 기다리던 화면은 마지막 퍼센트에서 멈춰 저절로 순위로 바뀌지 않는다. 받기는 새 봇이 바로 잇고, 그 화면의 `새로고침`을 누르면 다시 이어진다. 올리지 못한 다음 주 일정 카드는 새 봇의 1분 잡이 올린다. 누른 직후에 끊긴 일정 카드는 저장만 되고, 다음에 누가 누르거나 시작 30분 전이나 시작할 때 맞춰진다. 보냈다고 먼저 적는 알림(정시 스케줄러, 일정의 30분 전)은 적고 보내기 전의 몇 초에 끊기면 나가지 않는다 | [main.py](../maple_mate/main.py), [Dockerfile](../Dockerfile) |
| 롤백 | 수동. 이미지와 변수만 되돌아가고 DB 변경은 되돌아가지 않는다. 마이그레이션이 나간 뒤 이미지만 되돌리면 봇이 뜨지 않으므로 [DB를 먼저 내린다](account-model-migration-plan.md#되돌리기) | #138, #157 |
| DB | Railway 서비스 `maple-mate-db`, 싱가포르 지역. Postgres 18(`postgres-ssl:18`), 볼륨 500MB 가운데 146MB 사용, 공개 주소(TCP Proxy)와 도메인 없음. CI도 18이다. 로컬(`docker-compose.yml`)은 16으로 둔다. 올리면 이미 만든 로컬 볼륨이 뜨지 않는다 | #159 (2026-12-31 총괄이 Railway에서 확인) |
| DB 백업 | **켜져 있다**(2026-12-31 19:35 소유자가 켬). 예약 서비스 `db-backup`이 매일 04:40(KST)에 `pg_dump`로 떠서 저장소 `backup-bucket`(싱가포르)에 올리고 최근 7개를 남긴다. 첫 백업은 19:39에 성공했다. `db-backup`은 미국 서부에서 돌고 있어 소유자가 싱가포르로 바꾼다([지역 바꾸기](db-backup.md#지역-바꾸기)). 0.2.0 베타까지는 읽기 전용이라 성공 시각을 DB에 적지 않는다. 그 뒤로는 다음 예정 시각에서 1시간이 지나도 없으면 `/health`의 `jobs.db_backup`이 `late`다. 앞서 뜬 Railway 자체 백업 하나는 2027-01-12에 만료된다. **지금 운영 중인 사이트의 처리방침(`main`)에는 백업과 Railway가 없다.** 0.2.0 베타가 나가면 적힌다. 베타가 미뤄지면 총괄이 소유자에게 알린다 | [DB 백업과 복구](db-backup.md), #159 |
| 공유 링크 | 꺼져 있다(`SHARE_LINKS`가 비어 있음). 저장소는 아직 없고 소유자가 만든다. DB 백업용 `backup-bucket`과 따로 둔다. 파일을 지우는 규칙은 31일, 읽고 쓰는 키는 봇에, 읽기만 되는 키는 사이트에 넣는다([배포 런북](website-deploy-runbook.md#공유-링크의-저장소)). 사이트에 변수가 없으면 `/s/<코드>`만 503이다. 잡 `share_links`가 봇이 뜨고 1분 뒤와 그 뒤 10분마다 돌아 30일이 지났거나 닫힌 링크를 지운다. 한 번에 200개까지다. 이 일은 스위치와 상관없이 돈다. 켜는 순서는 [공유 링크 켜기](#공유-링크-켜기)에 있다. 지우지 못한 파일이 있으면 실패로 남고, 1시간 넘게 이어지면 `/health`의 `jobs.share_links`가 `late`다. `SHARE_LINKS`가 `1`이나 `close`면 저장소의 변수 다섯 개가 모두 있어야 하고, 일부만 있으면 어느 값이어도 봇이 뜨지 않는다 | #367, #368, [ADR-0038](adr/0038-share-links.md) |
| Railway 접근 | 에이전트는 1.0.0까지 읽기만 한다. 재배포와 되돌리기도 하지 않고 로그는 읽지 않는다. 도구와 범위는 [Railway 접근](#railway-접근)에 있다 | #136 (2026-12-29 소유자 결정). 로그를 읽지 않는 것은 총괄이 고른 좁은 쪽이다(2026-12-31, #135) |
| 환경 변수 | 이름과 설명은 `.env.example`에 있다. 값은 문서에 적지 않는다. 샜을 때는 [비밀 교체 절차](secret-rotation.md)를 따른다 | [.env.example](../.env.example) |
| 봇 권한 | 채널 보기, 메시지 보내기, 링크 첨부, 파일 첨부. 초대 링크에 `permissions=52224`로 적는다. 바꾸는 PR은 승인 없이 에픽 브랜치에 머지하고 `나중에 검토할 것`에 적는다 | [site.ts](../site/lib/site.ts), [test_bot_permissions.py](../tests/test_bot_permissions.py) |
| 인텐트 | `guilds`와 `members` 2개. `members`는 특권이라 개발자 포털의 Server Members Intent를 켜 둔다. 끄면 봇이 뜨지 않는다 | [bot/core.py](../maple_mate/bot/core.py) |
| 캐릭터 갱신 | 매일 08:20(KST)에 키가 있는 사람마다 넥슨을 한 번 부른다. 이 갱신에서 서로 다른 날 두 번 이어서 저장할 순위에서 빠진 자동 저장 캐릭터는 행을 지운다. 키를 등록할 때의 갱신은 세지 않는다. 직접 등록한 것, 직접 고른 대표, 뺀 것은 지우지 않는다. 0.2.0부터 돌고, 처음 지우는 것은 빨라도 배포 뒤 두 번째 08:20 갱신이다 | #108 (2026-12-29 소유자 결정), [ADR-0035](adr/0035-user-level-account-model.md) 결정 4 |
| 강화 기록 미리 받기 | 참여하거나 강화 운을 켜거나 누르면 그 사람의 개인 키로 지난 1년의 스타포스 기록을 바로 받기 시작한다. 한 사람에 약 73초이고 하루 400번까지다. 봇이 뜨면 받다 만 사람을 바로 잇는다. 잡 `luck_backfill`이 봇이 뜨고 2분 뒤와 매시 5분, 35분(KST, 04시대는 쉰다)에 돌아, 멈춘 사람을 이어서 받고 값을 계산해 메모리에 둔다. 받는 동안 본인이 보는 메시지는 5초마다 DB를 보고 14분까지 고친다([compare/luck_wait.py](../maple_mate/compare/luck_wait.py), #416). 별 막대의 별 두 개는 봇이 뜰 때 앱 이모지로 올린다. 넥슨의 하루 한도에 걸린 사람은 다음 날 0시 5분에 잇는다. 저장한 날짜가 곧 진행 상태라 봇이 다시 떠도 이어서 받는다. `LUCK_BACKFILL=0`이면 받지 않고, 이미 다 받은 사람만 강화 운에 나온다 | #400, [ADR-0040](adr/0040-luck-year-fill.md), [compare/luck_fill.py](../maple_mate/compare/luck_fill.py) |
| 일정 | 잡 `plans`가 매분 돈다. 시작 30분 전인 일정에 들어온 사람을 부르고, 시작한 일정의 카드를 고치고, 시작한 지 24시간이 지난 일정을 지운다. 넥슨은 부르지 않는다. 봇이 멘션을 울리는 것은 일정뿐이고 봇 권한은 그대로다 | #413 (2027-01-02 소유자 결정), [ADR-0039](adr/0039-plans.md) |
| 썬데이 알림 | 매일 10:10~21:10(KST)에 매시 넥슨의 이벤트 목록을 보고, 이번 주에 시작하는 썬데이가 있으면 한 주에 한 번 보낸다. 휴일 주간에도 직접 보내지 않는다. 금요일 21:10까지 못 보낸 주는 토요일 09:00 운영 요약에 `sunday_missing`으로 나온다. 직접 보내기(`scripts/trigger_sunday.py`)는 제목이 바뀌었거나 넥슨이 하루 종일 안 될 때만 쓴다 | #380, [notification/scheduler.py](../maple_mate/notification/scheduler.py) |
| 사용 지표 | 날짜, 항목, 횟수만 센다. 유저와 서버의 ID는 저장하지 않고 밖으로 보내지 않는다. 운영자 토큰으로 `GET /usage?days=30`(1~365)을 부르면 날짜별 횟수, 기간의 합, 판단 지표 `follow_ratio`(남이 한 번이라도 이어 누른 비교 카드 ÷ 채널에 올라간 비교 카드)가 나온다 | #133 (2026-12-29 소유자 결정), [metrics/service.py](../maple_mate/metrics/service.py) |
| 문의 글 | 디스코드로 받는다. 저장할 때는 비공개 레포에만 둔다. 공개 레포에는 [규칙](cs-privacy.md)대로 가린 버그와 제안의 내용만 옮긴다 | #148 (2026-12-29 소유자 결정), #135 (2026-12-31 소유자 결정) |
| 사이트 | `site/` 폴더를 Vercel에 배포한다 | #134, [배포 런북](website-deploy-runbook.md) |

## 확인 필요

아직 확인하지 못한 값이다. 추측하지 않고, 확인하면 근거와 함께 위 표로 옮긴다.

| 항목 | 참고 | 이슈 |
| --- | --- | --- |
| `NEXON_THROTTLE` 운영 값 | 변수가 있는 것은 확인했다(2026-12-31). 값은 읽지 않았다. 앱 키가 서비스 단계라([ADR-0031](adr/0031-server-news.md) 결정 10) 0.02여야 한다. 코드 기본값은 0.25다 (`PRODUCT.md`의 성능 예산, `.env.example`) | #152 |
| 매일 백업이 예약대로 도는지 | 첫 실행은 봤고 04:40의 실행은 아직 못 봤다. 2027-01-01 04:40 뒤 `db-backup`의 실행 기록을 본다 | #159 |
| Vercel의 운영 브랜치와 도메인 | | #134 |
| 문의용 비공개 레포를 만들었는지 | 이름 제안은 `maple-mate-cs`. 소유자가 만든다 | #148 |
| Railway 커넥터의 범위가 maple-mate 프로젝트뿐인지 | 소유자가 커넥터를 다시 연결한 뒤 `list-workspaces`와 `list-projects`로 본다 | #136 |
| 막은 Railway 도구가 클라우드 세션에서 빠지는지 | 소유자가 도구 권한을 정한 뒤 새 세션의 도구 목록에 `delete-service`, `restore-service-backup`, `reset-database-password`, `list-variables`, `set-variables`, `redeploy`가 없어야 한다. 그대로 보이면 커넥터를 끈다 | #136 |

## 공유 링크 켜기

소유자가 한다. 차례를 바꾸지 않는다 (#372). 0.3.0은 공유 링크를 끈 채로 나간다. 마이그레이션도 그때 끝난다. 1~3은 1.0.0을 `main`에 병합하기 전에 마친다. 병합하면 봇이 바로 배포된다. 1번의 `Deploy`는 운영 봇을 한 번 다시 켠다.

1. 저장소, 31일 삭제 규칙, 봇의 변수 다섯 개를 [배포 런북](website-deploy-runbook.md#저장소와-봇의-변수)대로 만든다.
2. 읽기만 되는 키를 만들어 [사이트의 변수](website-deploy-runbook.md#사이트의-변수) 다섯 개를 Vercel에 넣는다(1~3번).
3. 처리방침에 저장소와 Vercel 서버가 있는 나라를 적는다. 아직 모르는 값이라 `밖으로 나가는 것`의 호스팅 문장과 `사이트` 절에 비어 있다. 해외면 개인정보 보호법 제28조의8(국외 이전)을 함께 본다. `site/content/getting-started.mdx`의 비교하기와 내 설정에도 공유 링크를 적는다.
4. 사이트를 배포하고 [a 22개인 주소](website-deploy-runbook.md#사이트의-변수)가 `이 링크는 끝났어요`로 열리는지 본다. `지금은 열 수 없어요`면 변수가 틀렸다.
5. `SHARE_LINKS`를 비운 채 1.0.0을 배포한다.
6. 봇 서비스의 `Variables`에서 `SHARE_LINKS=1`로 켜고 바로 [순회표의 공유 링크](qa-checklist.md#공유-링크)를 본다.
7. 글을 보고 [기존 참여자에게 알린다](release-1.0.0.md#기존-참여자에게-공유-링크를-알린다). `SHARE_NOTICE=1`.

| 하고 싶은 것 | `SHARE_LINKS` | 되는 것 |
| --- | --- | --- |
| 새 링크만 막기 | `0`이나 비움 | 이미 나간 링크는 만료될 때까지 열려 있다. 버튼과 내 설정의 공유 링크 칸이 없어진다. 받아 둔 답의 `링크 지우기`는 된다 |
| 나간 링크까지 모두 닫기 | `close` | 1분 뒤부터 닫고 파일을 지운다. 저장소의 변수 다섯 개는 그대로 둔다 |

### 나가지 않은 안내를 다시 올리기

안내는 표시를 먼저 적고 올린다. 그 사이에 봇이 꺼졌거나 디스코드의 답을 받지 못한 서버에는 다시 나가지 않고, 기존 참여자는 가려진 채로 있다. 그런 서버가 있으면 봇이 켜질 때 로그에 `공유 링크 안내: 올라갔는지 몰라 가린 채로 둔 서버 N곳`이 남는다. 로그는 소유자가 본다.

1. 안내가 두 번 올라가도 괜찮은지 정한다. 그 서버 가운데에는 이미 올라간 곳이 있을 수 있다. 그대로 두면 참여자가 내 설정에서 켤 수 있다.
2. [실제 복구](db-backup.md#실제-복구)의 4번처럼 임시 주소를 열고, 5번처럼 비밀번호를 읽어 둔 뒤 표시를 지운다. 한 시간 안에 적은 표시와 안내가 나간 서버의 표시는 남는다. 저장된 유저 데이터는 바뀌지 않는다.

   ```bash
   export PGPASSWORD
   docker run --rm -e PGHOST=host.docker.internal -e PGPORT=<포트> -e PGUSER=<사용자> -e PGPASSWORD -e PGDATABASE=<DB 이름> \
     db-backup psql -X -c "DELETE FROM notice_state WHERE category LIKE 'share-told:%' AND last_identifier IS NULL AND updated_at < now() - interval '1 hour'"
   unset PGPASSWORD
   ```

3. 봇은 다시 켜지 않아도 된다. `SHARE_LINKS=1`, `SHARE_NOTICE=1`이고 켜진 지 1시간이 지났으면 10~22시의 다음 소식 확인(15분마다)이 올린다.

## Railway 접근

1.0.0까지 읽기만 한다 (2026-12-29 소유자 결정, #136). 재배포와 되돌리기는 무인 운영을 시작하기 전에 #157에서 더한다.

| 항목 | 결정 |
| --- | --- |
| 붙는 길 | 계정의 Railway 커넥터(OAuth) 하나. `railway` CLI와 `railway mcp`는 쓰지 않는다. CLI 로그인이나 API 토큰으로 붙으면 변수 값이 평문으로 읽힌다 |
| 범위 | maple-mate 프로젝트만. 커넥터를 연결할 때 Railway 동의 화면에서 소유자가 고른다. 프로젝트 토큰은 쓸 수 없다([문서](https://docs.railway.com/reference/mcp-server)) |
| 읽는 세션 | 총괄 세션과 아침 보고. 단계 세션은 읽지 않는다 |
| 로그 | 총괄 세션과 아침 보고도 읽지 않는다. `/health`와 배포 상태만 본다(2026-12-31 총괄이 고름, #135). 로그로만 알 수 있는 것은 [소유자가 본다](release-1.0.0.md#로그-선택). 소유자가 알려 준 것도 원문을 이슈, PR, 문서에 옮기지 않는다. 닉네임과 디스코드 ID가 있고 레포가 공개다 |

### 부르는 도구

| 볼 것 | 도구 |
| --- | --- |
| 연결 | `whoami`, `list-workspaces`, `list-projects` |
| 상태 | `list-services`, `get-status`, `environment-status` |
| 배포 목록 | `list-deployments` |
| 로그. 지금은 부르지 않는다 | `railql-schema`, `railql-validate`, `railql-query` |
| 백업 목록 | `list-service-backups` |
| Railway 문서 | `search-docs`, `fetch-docs` |

표에 없는 도구는 부르지 않는다. 변수(`list-variables`), 설정 읽기(`describe-*`, `get-service-config`), 바꾸는 도구, `railway-agent`가 모두 들어간다. 설정 읽기는 변수 이름을 함께 준다. Railway가 도구를 더해도 이 표에 적기 전에는 쓰지 않는다. 응답에 변수 값이나 비밀이 보이면 옮겨 적지 않고 그 도구를 표에서 뺀다.

### 세션별 차단

| 세션 | 막는 곳 |
| --- | --- |
| 맥미니의 단계 세션 | `ops/agent_loop.py`의 `BANNED`. MCP 도구 전부와 `railway` 명령을 뺀다 |
| 클라우드의 총괄 세션, 아침 보고, 거기서 띄운 단계 세션 | 소유자의 커넥터 설정(프로젝트 범위와 도구 권한). 이 세션들은 레포의 권한 설정을 읽지 않는다([문서](https://code.claude.com/docs/en/claude-projects#what-threads-pick-up-from-your-repositories)). 설정하기 전에는 위 표와 `CLAUDE.md`의 규칙으로만 지킨다 |
| 소유자가 직접 연 세션 | 같은 커넥터 설정 |

## 진행 중인 에픽

리뉴얼을 `main`에 내보내는 순서와 소유자의 설정, 되돌리기는 [0.2.0 베타, 0.3.0 베타, 1.0.0 배포 순서](release-1.0.0.md)에 있다.

지금은 **리뉴얼** 에픽의 마지막 마일스톤 "배포"다. 처음 계획한 코드는 끝났고(2026-12-30), 그 뒤에 더한 공유 링크(#367~#371), 일정(#413~#415), 지난 기록(#191), 강화 운의 1년 받기(#400)는 마이그레이션 세 개와 함께 0.3.0 베타로 나간다. 목표는 2027-01-08이고 [소유자가 동의한 뒤](release-1.0.0.md#030의-마이그레이션)에 병합한다. 공유 링크는 끈 채로 낸다. 테스트 봇을 만들지 않고 운영 봇에 0.2.0 베타를 먼저 낸다(2026-12-31 소유자 결정, #364). 보안 점검(#150)은 끝났고 막을 문제가 없었다. **0.2.0 베타는 2027-01-01 21:35에 나갔다**(#152). 이관 여덟 개도 적용됐다. [이번만 건너뛴 것](release-1.0.0.md#이번-베타만-다른-것)이 있다. 그다음은 차례로 [소유자의 순회](qa-checklist.md)(#151), [0.3.0 전의 설정](release-1.0.0.md#030-전에), 0.3.0 베타, [1.0.0 전의 설정](release-1.0.0.md#100-전에), 1.0.0이다. 1.0.0에는 마이그레이션이 없다.

| 에픽 | 마일스톤 | 브랜치 | main 병합 | 버전 |
| --- | --- | --- | --- | --- |
| 리뉴얼 | 기반, 온보딩, 비교와 화면, 스케줄러, 소식, 사이트와 지표, Railway, 보안, 배포 | `renewal` | 0.2.0 베타는 2027-01-01에 나감, 0.3.0 베타는 목표 2027-01-08(동의 뒤), 정식은 2027-01-10 | 0.2.0 베타 → 0.3.0 베타 → 1.0.0 |
| 무인 운영 | 무인 운영, 넥슨 업데이트 대응 | `epic/ops` (2026-12-29에 `renewal`에서 땄다) | 2027-01-13 | 1.1.0 |
| 이후의 에픽 | 에픽마다 새 마일스톤 | `epic/<이름>` | 에픽이 끝날 때 | 1.2.0부터 |

테스트 봇은 없다. 리뉴얼에는 만들지 않는다. 다음 에픽에서 만들면(#101) `epic/ops`를 따라간다. 개발 단계 앱 키(하루 1,000회)를 쓰므로 환경 변수 `COMPARE_WARM=0`으로 `/비교`의 값 미리 받기를 끈다(한 명에 하루 약 720회, #142). 운영 봇에는 넣지 않는다.

## 작업 현황

```bash
# 지금 마일스톤("배포", 8번)의 열린 이슈
gh api --paginate 'repos/mindongdong/maple-mate/issues?milestone=8&per_page=100' --jq '.[] | select(.pull_request | not) | "#\(.number) \(.title)"'
# 소유자의 답이나 승인을 기다리는 이슈
gh api --paginate 'repos/mindongdong/maple-mate/issues?labels=blocked&per_page=100' --jq '.[] | select(.pull_request | not) | "#\(.number) \(.title)"'
```

`gh issue list`는 클라우드의 Claude Code 세션에서 막혀 있어 쓰지 않는다. 마일스톤 번호는 `gh api repos/mindongdong/maple-mate/milestones --jq '.[] | "\(.number) \(.title)"'`로 본다.

소유자가 준비하는 이슈: #101 (테스트 봇 토큰과 Railway 테스트 환경. 리뉴얼 뒤), #179 (유저 설치 DM 확인)

## 에이전트 루프

이슈의 `stage:` 라벨을 보고 `plan` → `design` → `dev` → `review` → 머지를 돌린다. 판단과 GitHub 쓰기는 [ops/agent_loop.py](../ops/agent_loop.py), 단계의 일은 [.claude/skills/](../.claude/skills/)의 `stage-*`가 한다. `blocked`를 붙이면 멈추고, 떼면 그 단계부터 이어진다.

스크립트의 자동 머지 판단은 [승인 규칙](../CLAUDE.md#승인)이 바뀌기 전 그대로다. "사람 승인: 머지 전에" 이슈, 마이그레이션, 키·암호화, 봇 권한, `.github/`·`.claude/`·`ops/` 변경은 `승인 대기`로 멈추고, 총괄 세션이 검토와 CI를 확인하고 직접 머지한다. 승인 규칙을 느슨하게 하는 변경은 [소유자의 직접 동의](../CLAUDE.md#소유자의-직접-동의)를 받은 뒤에만 머지한다.

지금은 클라우드의 총괄 세션이 돌린다. 맥미니에는 아직 등록하지 않았다 (#162). **한 번에 한 곳에서만 돌린다.** 두 곳에서 돌면 같은 이슈를 함께 잡는다. 같은 클론에서 겹쳐 실행하는 것은 파일 잠금이 막는다.

### 클라우드

최신 `renewal`에서 명령을 실행한다. 작업 브랜치의 스크립트를 쓰지 않는다.

1. `uv run --frozen python ops/agent_loop.py next`의 첫 이슈를 고른다.
2. `git worktree add --detach <폴더> <시작점>`. 시작점은 `origin/issue-<번호>`, 없으면 `origin/<머지할 브랜치>`다.
3. 새 세션에 폴더와 이슈 번호를 주고 `.claude/skills/stage-<단계>/SKILL.md`를 읽고 따르게 한다.
4. `uv run --frozen python ops/agent_loop.py finish <번호> <단계> <폴더>/.loop/result.json`. CI를 최대 60분 기다린다. 끊기면 같은 명령을 다시 실행한다. "이 결과는 쓰지 않는다"로 끝나면 이슈가 바뀐 것이다. 폴더를 지우고 처음부터 다시 한다.

앞 단계의 `finish`가 끝난 뒤에 다음 단계의 세션을 연다. 먼저 열면 라벨이 바뀌기 전에 쓴 결과라 거절된다.

### 맥미니

켜기 전에 클라우드 쪽을 멈춘다. 전용 클론에는 `.env`를 두지 않는다.

```bash
git clone -b renewal https://github.com/mindongdong/maple-mate.git ~/maple-mate-agent/repo
cp ~/maple-mate-agent/repo/ops/com.maple-mate.agent-loop.plist ~/Library/LaunchAgents/
# 켜기
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.maple-mate.agent-loop.plist
# 끄기. 돌던 세션도 끝난다. 다시 켜면 이어서 한다
launchctl bootout gui/$(id -u)/com.maple-mate.agent-loop
```

로그는 `~/maple-mate-agent/logs/`에, 돌고 있는 작업은 `~/maple-mate-agent/work/`에 있다. 로그인이나 네트워크 오류는 이슈의 실패로 세지 않고 풀릴 때까지 다시 해 본다. 진행이 없으면 `loop.log`를 본다.

### 사용률

- 5시간과 주간 중 높은 쪽이 85%면 새 세션을 열지 않는다(`ops/agent_loop.py`의 `CAP`). 돌던 세션이 더 쓰는 몫을 빼 90% 부근에서 멈추려는 값이다. 초기화되면 저절로 이어진다.
- 맥미니는 세션 기록의 `rate_limit_event`에서 읽는다. 실제 값과 맞는지는 아직 확인하지 않았다 (#100).
- 클라우드에는 세션 기록이 없어 총괄 세션이 직접 읽고 지킨다.
- 읽지 못하면 멈추지 않고 한 번에 한 세션만 돌리며, 보고에 읽지 못했다고 적는다.

### 보고

`uv run --frozen python ops/agent_loop.py report`가 사실을 모으고 [dev-report](../.claude/skills/dev-report/SKILL.md) 스킬이 글로 다듬는다. 매일 09:00에 총괄 세션이 보낸다. 맥미니는 상한에서 멈출 때 `logs/stopped-<다시 시작할 시각>.md`를 남긴다.

## 낡은 문서

아래는 지금과 다르다. #153에서 정리한다.

- `render.yaml`, `docs/deploy-*.md`, `docs/cicd-*.md`: 예전 배포처인 Render 기준이다.
- `maple-discord-bot-design.md`: 호스팅이 자체 서버(Mac Mini)로 적혀 있다.
