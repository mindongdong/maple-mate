# 비밀 교체 절차

비밀 값은 Railway 변수(봇과 백업 예약 서비스 `db-backup`)에만 둔다. 장애 채널과 공지 채널의 웹후크 주소는 GitHub의 Actions 비밀에(장애 채널은 Railway의 웹후크 설정에도), 스위치 토큰은 Railway와 Actions 비밀 두 곳에 둔다. 레포, 이슈, 채팅, 에이전트 작업 폴더에는 적지 않는다. 교체는 소유자가 한다.

## 순서

샜거나 샌 것 같으면 바로 바꾼다. 샌 곳의 글을 지우는 것은 바꾼 다음이다. 지워도 이미 읽혔을 수 있다.

1. 새 값을 만든다.
2. Railway의 봇 서비스 변수에 넣는다.
3. 다시 배포하고 `/health`의 `status`를 본다.
4. 옛 값이 더는 통하지 않는지 확인한다.

## 비밀별 방법

| 비밀 | 변수 | 새 값 | 바꾼 뒤 확인 |
| --- | --- | --- | --- |
| 봇 토큰 | `DISCORD_BOT_TOKEN` | 디스코드 개발자 포털의 Bot에서 다시 발급한다. 옛 토큰은 바로 죽고, 새 토큰으로 배포할 때까지 봇이 꺼진다 | `/health`의 `discord`가 `ok` |
| 넥슨 앱 키 | `NEXON_APP_KEY` | 넥슨 Open API에서 새 키를 발급하고 옛 키를 없앤다 | 서버에서 `/비교`의 `전투력`을 연 뒤 `/health`의 `nexon.state`가 `ok`. 새 키가 서비스 단계인지 본다. 개발 단계면 `NEXON_THROTTLE`을 비운다 |
| 운영자 토큰 | `OPERATOR_TOKEN` | 임의의 긴 문자열 | 아래 [운영자 토큰 확인](#운영자-토큰-확인) |
| 스위치 토큰 | `SWITCH_TOKEN`과 [환경 `ops`](STATE.md#비밀을-두는-곳)의 비밀 `OPS_SWITCH_TOKEN` | 임의의 긴 문자열. 두 곳에 같은 값을 넣는다. 이 토큰으로는 기능을 끄고 켜는 것만 된다 | [운영자 토큰 확인](#운영자-토큰-확인)과 같은 방법으로 옛 토큰을 `/ops/switches`에 보내면 401 |
| DB 비밀번호 | `DATABASE_URL` | Railway의 Postgres 서비스에서 비밀번호를 다시 만든다. 변수가 참조가 아니라 직접 넣은 값이면 새 주소로 바꾼다 | `/health`의 `db`가 `ok`. 옛 주소로는 접속되지 않는다. `db-backup`을 한 번 돌려 백업도 되는지 본다 |
| 백업 저장소 키 | `db-backup`의 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | 저장소 `backup-bucket`의 Credentials 탭에서 다시 만든다. 변수는 참조라 그대로 두고 `db-backup`을 다시 배포한다. 이 키로 백업 전체를 읽을 수 있으므로, 샜으면 아래 [암호화 키](#암호화-키)도 함께 샜는지 본다 | `db-backup`을 한 번 돌려 `백업 완료`가 나온다([확인](db-backup.md#확인)) |
| 장애 채널 웹후크 | Actions 비밀 `OPS_DISCORD_WEBHOOK` | 디스코드 채널 편집의 연동에서 옛 웹후크를 지우고 새로 만든다. Railway 프로젝트의 Webhooks에 넣은 주소도 함께 바꾼다. 봇은 다시 배포하지 않는다 | GitHub Actions의 `Watch`를 `시험 글 보내기`로 실행하면 장애 채널에 한 줄이 온다 |
| 공지 채널 웹후크 | [환경 `ops`](STATE.md#비밀을-두는-곳)의 비밀 `OPS_NOTICE_WEBHOOK` | 디스코드 채널 편집의 연동에서 옛 웹후크를 지우고 새로 만든다. 봇은 다시 배포하지 않는다 | 다음 공지 때 확인된다. 옛 주소로는 올라가지 않는다 |
| 문의 레포 토큰 | `CS_GITHUB_TOKEN` | GitHub의 Settings → Developer settings에서 옛 토큰을 지우고, 비공개 문의 레포 하나만 여는 세분화 토큰을 만든다. 권한은 Issues 읽기·쓰기만. 이 토큰으로 문의 글을 모두 읽을 수 있다 | 문의 채널에서 문의를 하나 보내면 비공개 레포에 이슈가 생긴다 |
| 공유 저장소 키 | `SHARE_BUCKET_ACCESS_KEY_ID`, `SHARE_BUCKET_SECRET_ACCESS_KEY` | 공유용 저장소의 Credentials 탭에서 다시 만든다. 읽고 쓰는 키라, 샜으면 남이 링크의 그림과 글을 바꾸거나 모두 읽을 수 있다. 읽기만 되는 키가 샜을 때도 모든 링크를 읽을 수 있으니 그 키를 다시 만들어 사이트(Vercel)의 `SHARE_BUCKET_READ_ACCESS_KEY_ID`, `SHARE_BUCKET_READ_SECRET_ACCESS_KEY`에 넣고 다시 배포한다. 어느 쪽이든 `SHARE_LINKS=close`로 열린 링크를 모두 닫고 다시 켠다 | 새 링크가 만들어지고 지워진다. 로그에 `공유 링크의 파일을 지우지 못해`가 없다 |
| 암호화 키 | `FERNET_MASTER_KEY` | 새 Fernet 키 | 아래 [암호화 키](#암호화-키) |

임의의 긴 문자열과 Fernet 키는 개인 컴퓨터에서 만들어 바로 Railway에 붙여 넣는다.

```bash
uv run python -c "import secrets; print(secrets.token_urlsafe(32))"
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 운영자 토큰 확인

옛 토큰으로 부르면 401이어야 한다. 본문이 비어 있어 토큰이 살아 있어도 422로 끝나고 아무것도 발송되지 않는다. 옛 토큰은 입력해도 화면에 나오지 않는다.

```bash
read -rs OLD
printf 'header = "Authorization: Bearer %s"\n' "$OLD" |
  curl -s -o /dev/null -w '%{http_code}\n' -K - -X POST -d '{}' https://<봇 주소>/sunday/broadcast
unset OLD
```

## 암호화 키

저장된 개인 키를 새 키로 다시 암호화하지 않는다. 옛 암호문은 백업에 남아 옛 키로 계속 풀린다. 그래서 저장된 키를 모두 비우고, 유저가 넥슨에서 새 키를 발급받아 다시 등록한다.

1. `FERNET_MASTER_KEY`를 새 키로 바꾸고 배포한다.
2. 배포가 끝나면 바로 DB에서 아래를 실행한다. 그 전까지는 옛 키로 저장한 값을 읽지 못해 기록 조회와 스케줄러 DM이 실패한다. 배포와 실행 사이에 등록한 사람도 다시 등록해야 한다.

   ```sql
   BEGIN;
   UPDATE user_profile SET api_key_encrypted = NULL, key_registered_at = NULL,
          key_invalid_at = NULL, key_merge_notice = false
    WHERE api_key_encrypted IS NOT NULL;
   UPDATE registration SET api_key_encrypted = NULL
    WHERE api_key_encrypted IS NOT NULL;
   DELETE FROM history_cache;
   COMMIT;
   ```

3. `/스타포스`를 실행해 키 등록 안내가 나오는지 본다.
4. 유저에게 알린다: 넥슨 Open API에서 쓰던 키를 없애고 새 키를 발급받아 `/키등록`으로 다시 등록한다. 옛 키는 유저가 없애야 죽는다.

캐릭터, 대표, 소식 참여, 알림 설정은 남고 키를 다시 등록하면 이어진다. 교체 전 백업으로 되돌리면 2번을 다시 실행한다.

`registration`은 [이관](account-model-migration-plan.md#보관과-삭제) 뒤 보관 중인 옛 테이블이다. 지운 뒤에는 그 줄을 뺀다.

## 유저 한 명의 개인 키

유저가 넥슨 Open API에서 새 키를 발급받고 옛 키를 없앤 뒤 `/키등록`으로 다시 등록한다. 새 키가 옛 키를 덮어쓴다. 소유자가 할 일은 없다.
