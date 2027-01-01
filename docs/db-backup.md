# DB 백업과 복구

운영 DB를 매일 떠서 Railway 저장소에 올리고 최근 7개를 남긴다. 2026-12-31에 켰다. 받아 두기와 복구는 소유자가 한다. `db-backup`이 되지 않을 때는 [맥미니에서 바로 뜬다](#매일-백업-없이-뜨기).

## 흐름

```mermaid
flowchart LR
  A["매일 04:40<br/>예약 서비스 db-backup"] --> B["DB를 파일로 뜬다"]
  B --> C["저장소에 확인 전 이름으로 올린다"]
  C --> D["다시 받아<br/>해시와 목록 확인"]
  D -->|같다| H["백업 이름으로 복사한다"]
  H --> I["복사한 파일도 다시 받아<br/>해시와 목록 확인"]
  I -->|같다| E["최근 7개만 남긴다"]
  I -->|다르다| X
  E --> F["DB에 성공 시각 기록"]
  F --> G["봇의 /health가 읽는다"]
  D -->|다르다| X["이번에 만든 파일만 지우고<br/>실패로 끝난다"]
```

| 항목 | 내용 |
| --- | --- |
| 파일 이름 | `db/maple-mate-<UTC 시각>.dump`. 같은 날 여러 번 떠도 덮어쓰지 않는다 |
| 확인 전 이름 | `db/unverified-<UTC 시각>-<실행마다 다른 값>.dump`. 끝날 때 지운다. 지우지 못하고 남아도 7개에 세지 않고, 하루가 지나면 다음 백업이 지운다 |
| 보관 | 이름이 위와 같은 것만 세어 최근 7개. 다른 파일은 건드리지 않는다. 손으로 더 뜨면 그만큼 옛 날짜가 먼저 지워진다 |
| 들어 있는 것 | DB 전체. 유저 키의 암호문, 디스코드 ID, 캐릭터 이름 |
| 들어 있지 않은 것 | `FERNET_MASTER_KEY`. 이 키를 잃으면 복구해도 유저 키를 쓸 수 없다. Railway 밖의 안전한 곳에도 둔다 |
| 코드 | [ops/backup/](../ops/backup/). 봇과 다른 이미지다 |

## 켠 기록

| 때 (KST) | 일 | 결과 |
| --- | --- | --- |
| 2026-12-31 19:35 | 소유자가 `db-backup`과 `backup-bucket`을 `Deploy` | 켜졌다. 남은 대기 중인 변경 없음 |
| 2026-12-31 19:39 | 첫 실행 | 성공. 로그 끝에 `백업 완료`, 저장소에 파일 하나(5.9MB). 읽기 전용이라 성공 시각은 DB에 적지 않았다 |
| 2027-01-01 04:40 | 첫 예약 실행 | 아직 보지 못했다 |

남은 일은 둘이다. 0.2.0 베타 전에 [지역 바꾸기](#지역-바꾸기), 베타 뒤에 Branch를 `main`으로 바꾸고 `PGOPTIONS` 지우기([배포 문서 5번의 8](release-1.0.0.md#020-베타)).

### 지역 바꾸기

봇, DB, 저장소는 싱가포르에 있는데 `db-backup`은 미국 서부에서 돈다(2026-12-31 확인). 백업하는 몇 초 동안 DB의 사본이 미국을 거친다. 소유자가 한 번 바꾼다.

1. Railway → `db-backup` → `Settings`의 지역을 싱가포르로 바꾼다. 봇, DB, 저장소는 건드리지 않는다.
2. 대기 중인 변경을 보고 `Deploy`를 누른다([배포 문서의 설정 4·5번](release-1.0.0.md#베타-전에-꼭)).
3. [미리 한 번](#미리-한-번)을 돌려 `백업 완료`가 나오는지 본다.

## 켜기

다시 만들 때만 쓴다. Railway 화면에서 한 번 한다. 봇 서비스는 건드리지 않는다. 화면의 이름은 조금 다를 수 있다.

1. **저장소:** 프로젝트 화면의 `Create` → `Bucket`. 이름은 `backup-bucket`, 지역은 DB와 같은 곳. 지역은 나중에 바꿀 수 없다. `Credentials` 탭의 주소 방식이 virtual-hosted인지 본다.
2. **서비스:** 빈 서비스를 만들고 이름을 `db-backup`으로 한다. 변수는 아직 넣지 않는다.
3. **설정:** `db-backup`의 `Settings`에 넣는다.

   | 설정 | 값 |
   | --- | --- |
   | Source Repo | `mindongdong/maple-mate` |
   | Branch | `renewal`. 자동 배포를 끄고(Railway MCP로 연결할 때는 `commitSha`로 검토한 커밋에 고정한다) 바뀐 것을 검토한 뒤 손으로 배포한다. 켜 두면 `renewal`에 머지한 코드가 저절로 운영 DB를 상대로 돈다. 0.2.0 베타가 main에 나간 뒤 `main`으로 바꾼다 |
   | 지역 | 싱가포르. DB와 같은 곳. 그대로 두면 다른 나라에서 돌 수 있다 |
   | Root Directory | `/ops/backup` |
   | Watch Paths | `/ops/backup/**` |
   | Cron Schedule | `40 19 * * *` (UTC. 한국 시각 04:40) |
   | Restart Policy | `Never` |
   | Healthcheck Path, 공개 도메인 | 비워 둔다 |

4. **빌드 확인:** 대기 중인 변경이 `db-backup`과 `backup-bucket`뿐인지 보고 `Deploy`를 누른다. 봇이나 `maple-mate-db`가 섞여 있으면 멈춘다. 빌드 로그가 `postgres:18`에서 시작해야 한다. 아니면 3번의 Root Directory를 다시 본다.
5. **변수:** `Variables`에 아래 11개를 그대로 넣는다. 값이 아니라 참조라서 비밀번호나 키를 옮겨 적을 일이 없다. `DATABASE_URL`은 만들지 않는다. 넣은 뒤 4번처럼 변경 목록을 보고 `Deploy`를 누른다.

   ```
   PGHOST=${{maple-mate-db.PGHOST}}
   PGPORT=${{maple-mate-db.PGPORT}}
   PGUSER=${{maple-mate-db.PGUSER}}
   PGPASSWORD=${{maple-mate-db.PGPASSWORD}}
   PGDATABASE=${{maple-mate-db.PGDATABASE}}
   AWS_ACCESS_KEY_ID=${{backup-bucket.ACCESS_KEY_ID}}
   AWS_SECRET_ACCESS_KEY=${{backup-bucket.SECRET_ACCESS_KEY}}
   AWS_DEFAULT_REGION=${{backup-bucket.REGION}}
   AWS_ENDPOINT_URL=${{backup-bucket.ENDPOINT}}
   BACKUP_BUCKET=${{backup-bucket.BUCKET}}
   PGOPTIONS=-c default_transaction_read_only=on
   ```

   `PGOPTIONS`는 이 서비스가 DB에 한 줄도 쓰지 못하게 막는다. 성공 시각을 읽는 봇이 운영에 나간 뒤(0.2.0) 지운다.

6. **설정 다시 보기:** 배포 뒤 `Settings`에서 Restart Policy가 `Never`이고 Healthcheck Path가 비어 있는지 다시 본다. `Never`가 아니면 한 번 실패할 때 여러 번 다시 돌아 옛 백업을 밀어낼 수 있다.
7. **맥미니 CLI 준비:** `brew install railway`, `railway login`, 레포 폴더에서 `railway link`로 이 프로젝트와 운영 환경을 고른다.
8. **첫 실행:** `railway cron run --service db-backup`을 실행하고 확인 질문에 `y`로 답한다. 이 명령은 실행을 예약만 하고 로그를 보여 주지 않는다. 다시 누르지 말고 몇 분 뒤 화면의 실행 기록에서 로그를 연다. 끝에 `백업 완료`와 파일 이름, 크기, SHA-256이 나온다. 0.2.0 전에는 그 위에 `읽기 전용이라 성공 시각은 DB에 적지 않았다`가 있어야 한다. 없으면 `PGOPTIONS`를 다시 본다. 보고 나면 `railway logout`을 한다.
9. **다음 날:** 04:40 뒤의 실행이 하나 더 성공했는지 본다.

## 확인

| 보는 곳 | 정상 |
| --- | --- |
| `db-backup`의 실행 기록 | 매일 하나씩 성공 |
| `/health`의 `jobs.db_backup` | `ok`. 05:40까지 그날 백업이 없으면 `late`가 되고 `status`가 `degraded`다. 한 번도 돌지 않았으면 `waiting` |

`/health`의 잡 상태는 0.2.0 베타가 main에 나가고 `PGOPTIONS`를 지운 뒤부터 나온다. 그 전에는 실행 기록만 있다.

실패하면 로그의 `백업 실패:` 뒤에 멈춘 단계가 나온다.

| 단계 | 볼 것 |
| --- | --- |
| 변수 확인 | 바로 윗줄에 비어 있는 변수의 이름이 있다 |
| DB 뜨기 | `maple-mate-db`가 떠 있는지. 운영 DB의 버전을 올렸으면 `ops/backup/Dockerfile`도 올린다 |
| 올리기, 올린 파일 확인, 백업 이름으로 복사, 복사한 파일 확인 | 저장소의 주소 방식과 키. 만든 파일은 스스로 지운다. 로그에 `지우지 못했다: db/maple-mate-…`가 있을 때만 그 파일을 손으로 지운다 |
| 오래된 파일 정리 | 저장소에 미래 시각의 파일이 있는지. 두 번 겹쳐 돌았으면 먼저 시작한 쪽이 여기서 멈춘다. 두 백업은 모두 남아 있다 |
| 성공 시각 기록 | 백업은 끝났다. DB 접속을 본다 |

## 맥미니에 받아 두기

배포 직전 백업 하나를 받는다. 도커와 이 레포의 클론이 필요하다. `db-backup`이 실패하면 [매일 백업 없이 뜨기](#매일-백업-없이-뜨기)로 한다.

1. 봇을 멈춘 **뒤** `railway cron run --service db-backup`으로 백업을 뜬다. 멈추기 전에 뜨면 그사이의 등록이 빠진다. `railway logout`을 했으면 [켜기](#켜기) 7번의 CLI 준비부터 다시 한다.
2. 실행 기록의 로그에서 파일 이름과 SHA-256을 확인한다.
3. 저장소의 `Credentials` 탭에서 **읽기 전용** 키를 만든다.
4. 레포 폴더의 터미널에서 받는다. `<…>`는 `Credentials` 탭과 로그의 값으로 바꾼다. `read` 두 줄은 한 줄씩 실행하고 키를 붙여 넣는다. 화면에는 보이지 않는다.

   ```bash
   docker build -t db-backup ops/backup
   mkdir -p ~/maple-mate-backups && chmod 700 ~/maple-mate-backups
   export AWS_ENDPOINT_URL=<주소> AWS_DEFAULT_REGION=<지역> BACKUP_BUCKET=<버킷 이름>
   FILE=maple-mate-<시각>.dump
   ```

   ```bash
   read -rs AWS_ACCESS_KEY_ID
   ```

   ```bash
   read -rs AWS_SECRET_ACCESS_KEY
   ```

   ```bash
   export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
   docker run --rm -e AWS_ENDPOINT_URL -e AWS_DEFAULT_REGION -e AWS_ACCESS_KEY_ID -e AWS_SECRET_ACCESS_KEY \
     db-backup aws s3 cp "s3://$BACKUP_BUCKET/db/$FILE" - > ~/maple-mate-backups/"$FILE"
   unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
   chmod 600 ~/maple-mate-backups/"$FILE"
   shasum -a 256 ~/maple-mate-backups/"$FILE"
   ```

5. SHA-256이 로그와 같은지 본다. 같아야 main에 병합한다.
6. 3번에서 만든 키를 `Credentials` 탭에서 지운다. 받을 때마다 새로 만들고 지운다.

### 미리 한 번

배포 전날까지 봇이 켜진 채로 해 본다. 봇을 멈춘 뒤에 막히지 않게 하려는 것이다.

1. [켜기](#켜기) 7번의 CLI를 준비하고, 최신 `renewal`을 받은 레포 폴더에서 위 1~6번을 한다. 봇은 멈추지 않는다.
2. 같은 터미널에서 [복구 연습](#복구-연습)을 하고 그 표에 한 줄 적는다. 받은 파일을 지운다: `rm ~/maple-mate-backups/"${FILE:?}"`
3. 예비 방법인 [매일 백업 없이 뜨기](#매일-백업-없이-뜨기)도 1·2번만 해 본다. 임시 주소가 열리고 종료 코드가 0이면 된다. 봇은 멈추지 않고, 견주는 3번은 하지 않는다.
4. 임시 주소를 `Ctrl+C`로 닫고 `railway logout`을 한다. 3번에서 뜬 파일도 지운다: `rm ~/maple-mate-backups/"${FILE:?}"*`

### 파일 다루기

- 레포 클론, 에이전트 폴더(`~/maple-mate-agent/`), iCloud Drive 같은 동기화 폴더에 두지 않는다. 이슈, 채팅, 메일에 올리지 않는다.
- `FERNET_MASTER_KEY`나 `.env`를 같은 컴퓨터에 두지 않는다. FileVault가 켜져 있는지 본다.
- 맥미니에서 에이전트 루프를 켜기 전에 지운다. 같은 사용자라 파일을 읽을 수 있다.
- `railway` 명령을 다 쓰면 `railway logout`을 한다. 로그인이 남아 있으면 에이전트가 운영 변수의 값을 읽을 수 있다.
- 되돌리기 기간이 끝나면 지운다. 리뉴얼 배포의 파일은 2027-01-24다.

## 매일 백업 없이 뜨기

예비 방법이다. `db-backup`이나 저장소가 되지 않을 때 쓴다. 맥미니의 도커가 운영 DB를 읽어 파일로 받는다. 운영 DB에는 쓰지 않는다.

1. [켜기](#켜기) 7번의 CLI를 준비하고, 레포 폴더에서 `docker build -t db-backup ops/backup`을 한다. 봇을 멈춘 **뒤** 소유자 터미널에서 `railway login`, `railway link`를 하고 `railway connect maple-mate-db --tunnel-only`로 임시 주소를 연다. 앞서 `railway logout`을 했으면 로그인이 풀려 있다. 비밀번호가 화면에 나오므로 에이전트 세션에서는 하지 않는다.
2. 레포 폴더의 다른 터미널에서 뜬다. `<…>`는 1번 화면의 값이다. `read` 줄은 따로 실행하고 비밀번호를 붙여 넣는다. 화면에는 보이지 않는다.

   ```bash
   read -rs PGPASSWORD
   ```

   ```bash
   export PGPASSWORD PGHOST=host.docker.internal PGPORT=<포트> PGUSER=<사용자> PGDATABASE=<DB 이름>
   mkdir -p ~/maple-mate-backups && chmod 700 ~/maple-mate-backups
   FILE=maple-mate-$(date -u +%Y%m%dT%H%M%SZ).dump
   db() { docker run --rm -e PGHOST -e PGPORT -e PGUSER -e PGPASSWORD -e PGDATABASE db-backup "$@"; }
   db pg_dump --format=custom > ~/maple-mate-backups/"$FILE" && db psql -X -f check.sql > ~/maple-mate-backups/"$FILE.txt"; echo "종료 코드 $?"
   unset PGPASSWORD PGHOST PGPORT PGUSER PGDATABASE
   chmod 600 ~/maple-mate-backups/"$FILE"*
   ```

   종료 코드가 0이어야 한다. `.txt`에는 운영 DB의 마이그레이션 버전과 테이블마다 건수, 내용 지문이 있다.
3. 같은 터미널에서 새 DB에 넣어 운영 DB와 견준다. [복구 연습](#복구-연습)과 같은 명령에 견주기를 더한 것이다. Postgres 버전은 달라도 되므로 테이블의 줄만 본다. 마이그레이션 버전도 `alembic_version` 줄로 견준다.

   ```bash
   docker run -d --rm --name restore-test -e POSTGRES_PASSWORD=restore postgres:18
   sleep 10
   docker run --rm -u root --network container:restore-test -v ~/maple-mate-backups:/work:ro \
     -e PGHOST=localhost -e PGUSER=postgres -e PGPASSWORD=restore -e PGDATABASE=postgres \
     db-backup bash restore.sh "/work/$FILE" > ~/maple-mate-backups/"$FILE.restored"
   docker stop restore-test
   rows() { grep -E '^ [a-z_]+ +\|' ~/maple-mate-backups/"$FILE.$1"; }
   rows txt > /dev/null && diff <(rows txt) <(rows restored) && echo 같다
   ```

   `같다`가 나와야 main에 병합한다. 다르면 다른 테이블의 줄이 나온다.
4. 1번의 임시 주소를 `Ctrl+C`로 닫고 `railway logout`을 한다. 파일은 [파일 다루기](#파일-다루기)대로 둔다.

## 복구 연습

운영 DB에 닿지 않는다. 받아 둔 파일을 맥미니의 새 DB에 넣어 본다. `FILE`은 위에서 정한 이름이다.

```bash
docker run -d --rm --name restore-test -e POSTGRES_PASSWORD=restore postgres:18
sleep 10
docker run --rm -u root --network container:restore-test -v ~/maple-mate-backups:/work:ro \
  -e PGHOST=localhost -e PGUSER=postgres -e PGPASSWORD=restore -e PGDATABASE=postgres \
  db-backup bash restore.sh "/work/$FILE"
docker stop restore-test
```

첫 줄에 넣을 DB의 이름, 끝에 Postgres 버전, 마이그레이션 버전, 테이블마다 건수와 내용 지문이 나온다. 마이그레이션 버전이 운영과 같고 `registration`과 `character`의 건수가 맞으면 된다. 계정 이관 뒤의 백업이면 `user_profile`과 `user_character`를 본다. 건수와 지문은 공개된 곳에 적지 않는다. 마지막 줄이 연습 DB를 지운다.

| 날짜 | 파일 | 걸린 시간 | 결과 |
| --- | --- | --- | --- |
| 아직 하지 않았다 | | | |

가짜 데이터로는 CI의 `migrations` 잡이 PR마다 백업하고 복구해 비교한다([ci_test.sh](../ops/backup/ci_test.sh)).

## 실제 복구

백업 뒤의 기록은 사라진다. 계정 이관은 먼저 [되돌리기](account-model-migration-plan.md#되돌리기)로 풀고, 그것으로 안 될 때만 한다.

1. 봇을 멈춘다.
2. 넣을 파일을 [맥미니에 받는다](#맥미니에-받아-두기). 다음 백업이 돌면 가장 오래된 파일은 지워지므로 이것부터 한다.
3. 지금 DB를 `railway cron run --service db-backup`으로 한 번 더 뜬다. 실패하면 [매일 백업 없이 뜨기](#매일-백업-없이-뜨기)로 하고, 그것도 안 되면 넘어간다.
4. 소유자의 터미널에서 `railway connect maple-mate-db --tunnel-only`로 임시 주소를 연다. 비밀번호가 화면에 나오므로 에이전트 세션에서는 하지 않는다.
5. 다른 터미널에서 넣는다. 첫 줄에 넣을 DB의 이름과 주소가 나온다. `<…>`는 4번 화면의 값이다. `read` 줄은 따로 실행하고 비밀번호를 붙여 넣는다.

   ```bash
   read -rs PGPASSWORD
   ```

   ```bash
   export PGPASSWORD
   docker run --rm -u root -v ~/maple-mate-backups:/work:ro \
     -e PGHOST=host.docker.internal -e PGPORT=<포트> -e PGUSER=<사용자> -e PGPASSWORD -e PGDATABASE=<DB 이름> \
     db-backup bash restore.sh "/work/$FILE" --replace
   unset PGPASSWORD
   ```

   `--replace`는 지금 있는 테이블을 모두 지우고 넣는다. 한 트랜잭션이라 도중에 실패하면 원래대로 남는다.
6. 끝에 나온 마이그레이션 버전과 건수를 본다.
7. 봇을 켜기 전에 무엇까지 보냈는지의 표시를 지금으로 맞춘다. 하지 않으면 백업 뒤에 나간 공지가 모든 채널에 또 나간다. 비밀번호와 `<…>`는 5번과 같이 넣는다.

   ```bash
   export PGPASSWORD
   docker run --rm -e PGHOST=host.docker.internal -e PGPORT=<포트> -e PGUSER=<사용자> -e PGPASSWORD -e PGDATABASE=<DB 이름> \
     db-backup psql -X -c "DELETE FROM notice_state WHERE category IN ('notice', 'notice-update')"
   unset PGPASSWORD
   ```

   공지는 표시가 없으면 지금 올라와 있는 것까지 본 것으로 치고 그 뒤의 것만 보낸다. 이번 주 썬데이가 이미 나갔으면 같은 명령의 `-c`에 아래 줄을 넣어 한 번 더 실행한다.

   ```sql
   INSERT INTO notice_state (category, last_identifier) VALUES ('sunday', to_char(now() AT TIME ZONE 'Asia/Seoul', 'IYYY') || '-W' || to_char(now() AT TIME ZONE 'Asia/Seoul', 'IW')) ON CONFLICT (category) DO UPDATE SET last_identifier = EXCLUDED.last_identifier
   ```

   [첫날 안내](release-1.0.0.md#기존-서버에-첫날-안내를-한-번-올린다)가 나간 뒤면 `RENEWAL_NOTICE`도 지운다.
8. 그 버전에 맞는 봇을 켠다. 이관 전 백업이면 이전 배포를 켠다. 리뉴얼 봇을 켜면 다시 이관된다.
9. 유저에게 백업 시각을 알린다. 그 뒤에 지운 정보, 취소한 참여, 끈 알림과 강화 운은 되살아났으니 다시 해야 한다.
10. 백업 뒤에 비밀을 교체했으면 [비밀 교체 절차](secret-rotation.md)를 다시 본다.
11. 다음 날 백업이 생겼는지 본다.

## 비용

저장소는 1GB마다 월 0.015달러, 저장소로 보내는 전송은 1GB마다 0.05달러다. DB가 145MB여도 합쳐서 월 0.3달러 아래다. 예약 서비스는 하루에 1~2분만 돈다.

## 출처

기획할 때(2026-12-28~29) 읽은 문서다.

- Railway: [Storage Buckets](https://docs.railway.com/storage-buckets), [요금](https://docs.railway.com/storage-buckets/billing), [Cron Jobs](https://docs.railway.com/cron-jobs), [railway cron](https://docs.railway.com/cli/cron), [Monorepo](https://docs.railway.com/deployments/monorepo), [railway connect](https://docs.railway.com/cli/connect)
- [pg_dump 18](https://www.postgresql.org/docs/18/app-pgdump.html): 자기보다 새 서버는 뜨지 못한다
