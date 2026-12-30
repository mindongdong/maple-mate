# 1.0.0 배포 순서 — 리뉴얼을 운영에 내보내기

메이트 리뉴얼(`renewal` 브랜치)을 운영(`main`)에 내보내는 날까지 소유자가 할 일, 동의할 것, 배포와 되돌리기의 순서다. 목표일은 2027-01-10이다 (#152).

## 요약

```mermaid
flowchart LR
  A["1. 설정<br/>소유자, 약 40분"] --> B["2. 정할 것<br/>처리방침 세 칸 · 릴리즈 글"]
  B --> C["3. 이관 미리 보기<br/>운영 DB를 읽기만"]
  C --> D["4. 동의 두 가지"]
  D --> E["5. 배포<br/>봇 정지 → 백업 → 병합"]
  E --> F["6. 확인<br/>바로 · 1시간 · 다음 날 아침"]
  F -->|데이터가 틀리거나 봇이 뜨지 않음| G["7. 되돌리기<br/>2027-01-24까지"]
```

| 항목 | 내용 |
| --- | --- |
| 바뀌는 것 | 봇, 사이트, 개인정보 처리방침이 함께 나간다. 운영 DB에 마이그레이션 여덟 개가 적용된다 |
| 봇이 멈추는 시간 | 백업을 받아 견주는 시간 + `main`의 CI + 빌드. 그동안 명령과 버튼에 답이 없다 |
| 되돌릴 수 있는 기한 | 2027-01-24. DB를 먼저 내린다 |
| 권하는 시간 | 평일이든 주말이든 11:00~17:00. 04:00~05:00은 백업이 돌아 피하고, 다음 날 08:20과 10:00의 첫 잡을 볼 수 있는 날로 한다 |

## 1. 설정

소유자가 화면에서 한다. 위에서부터 그대로 따라 한다. **비밀 값은 이슈, 채팅, 에이전트와의 대화에 적지 않는다.** 끝나면 총괄 세션에 "1번 했다"처럼 번호만 알린다.

### 배포 전에 꼭 할 것

| 번호 | 화면 | 할 것과 값 | 끝난 모습 |
| --- | --- | --- | --- |
| 1. 넥슨 앱 키 (#112) | 넥슨 Open API → `My Applications` → `Application List` → 메이트 앱 → `Application Details` | 단계를 본다. **서비스 단계**(초당 500회)면 2번으로 간다. **개발 단계**(초당 5회)면 `Register Application`에서 서비스 단계 앱을 새로 등록한다. 서비스 이름, 개발 환경, URL(`https://maplemate.site`), 소개, 대표 이미지를 넣는다. **새 키가 나온다.** 시간이 걸릴 수 있어 가장 먼저 한다 | 쓰는 키가 서비스 단계 앱의 키다 |
| 2. 호출 간격 (#152) | Railway → 봇 서비스 → `Variables` | `NEXON_THROTTLE`이 `0.02`인지 본다. 없으면 `New Variable`로 넣는다. 1번에서 키가 새로 나왔으면 `NEXON_APP_KEY`도 함께 바꾼다. 서비스 단계가 아니면 `0.02`를 넣지 않는다 | `0.02`. 아니면 6명 이상 서버의 첫 `/비교`가 안내만 나온다 |
| 3. CI 기다리기 (#137) | Railway → 봇 서비스 → `Settings` | `Wait for CI`를 켠다. 스위치가 보이지 않으면 Railway GitHub 앱의 새 권한을 먼저 수락한다 | 켜짐 |
| 4. 헬스체크 (#137) | 같은 화면 | `Healthcheck Path`에 `/health`. 칸이 잠겨 있으면 `railway.json` 때문이니 1월 1일이 지난 뒤에 넣는다 | `/health` |
| 5. 그 밖의 배포 값 (#137) | 같은 화면 | 1월 1일부터 `railway.json`이 읽히지 않을 수 있어 화면의 값을 본다: 레플리카 1개, Serverless 꺼짐, 재시작 정책 `On Failure` 10번, 빌드는 `Dockerfile` | 왼쪽과 같다 |
| 6. 변경 적용 | Railway 프로젝트 화면의 대기 중인 변경 | 변경 목록에 2~5번만 있는지 보고 `Deploy`. 봇이 한 번 다시 켜진다 | 봇이 온라인 |
| 7. DB 백업 (#159) | Railway | [DB 백업과 복구의 켜기](db-backup.md#켜기)를 따라 한다. 지금 하나뿐인 백업은 1월 12일에 사라진다 | `db-backup`의 로그 끝에 `백업 완료` |
| 8. DB 빈 공간 (#152) | Railway → `maple-mate-db` → `Metrics` → `Volume Usage` | 이관하는 동안 지금 DB 크기의 약 60%가 더 든다([이관 시험](#이관-시험)) | 500MB 가운데 300MB 아래. 넘으면 총괄에게 알리고 배포하지 않는다 |
| 9. DB 공개 주소와 비밀 (#144, #145) | Railway → `maple-mate-db` → `Settings` / 봇 → `Variables` | DB에 공개 주소(TCP Proxy)가 없다. `OPERATOR_TOKEN`은 무작위 32자 이상이다. 예전 배포처 Render와 개인 컴퓨터의 `.env`에 운영 비밀이 남아 있으면 지운다. `FERNET_MASTER_KEY`는 Railway 밖의 안전한 곳에도 하나 둔다 | 왼쪽과 같다 |
| 10. 봇 권한 (#146) | 디스코드 개발자 포털 → 메이트 앱 → `Installation` | `Installation Contexts`의 `User Install`과 `Guild Install`이 모두 켜짐. `Default Install Settings`의 `Guild Install`은 범위 `applications.commands`, `bot`과 권한 4개 `View Channels`, `Send Messages`, `Embed Links`, `Attach Files`. `User Install`은 범위 `applications.commands`만 | 왼쪽과 같다 |
| 11. 인텐트 (#146) | 같은 앱 → `Bot` → `Privileged Gateway Intents` | `Server Members Intent`만 켠다. **끄면 봇이 뜨지 않는다.** 나머지 둘은 끈다 | 하나만 켜짐 |
| 12. 사이트 (#134, #146) | Vercel → 프로젝트 → `Environment Variables` | `NEXT_PUBLIC_INVITE_URL`이 `https://discord.com/oauth2/authorize?client_id=<봇 ID>&scope=bot%20applications.commands&permissions=52224`, `NEXT_PUBLIC_SITE_URL`이 `https://maplemate.site`. 고쳐도 1.0.0 배포 때 새로 빌드되므로 따로 다시 배포하지 않는다 | `client_id`와 `permissions=52224`가 있다 |
| 13. 사이트의 운영 브랜치 (#134) | Vercel → `Project Settings` → `Environments` → `Production` → `Branch Tracking` / `Domains` | 브랜치 `main`, 도메인 `maplemate.site` | 왼쪽과 같다 |
| 14. 취약점 알림 (#147) | GitHub 레포 → `Settings` → `Security and quality` 아래 `Advanced Security` | `Dependency graph`, `Dependabot alerts`, `Dependabot security updates`를 이 순서로 켠다 | 셋 다 켜짐 |
| 15. CI 토큰 (#147) | GitHub 레포 → `Settings` → `Actions` → `General` → `Workflow permissions` | 읽기 전용(`Read repository contents and packages permissions`)을 고르고 `Save`. `Allow GitHub Actions to create and approve pull requests`는 끈다 | 읽기 전용 |
| 16. Railway 커넥터 (#136) | claude.ai → `Customize` → `Connectors` → `Railway` | `Disconnect` 뒤 다시 연결하고, Railway 동의 화면에서 maple-mate 프로젝트만 고른다. `Tool permissions`에서 전부 `Blocked`로 두고 [부르는 도구](STATE.md#부르는-도구) 표의 13개만 `Always allow`로 바꾼다 | 13개만 허용 |
| 20. 전투력 계산 확인 (#315) | 넥슨 키가 있는 환경의 최신 `renewal` 폴더 | `uv run python -m scripts.check_combat_ratio names.txt --limit 80`. `names.txt`에는 익셉셔널을 낀 사람, 아스트라 아워글라스를 낀 제로, 대검만 낀 제로, 그 밖의 사람을 20명씩 적는다. 결과를 읽는 법은 스크립트의 첫머리에 있다. **하지 못했으면** `combat_power.py`에서 `이 줄만 지운다`, `아래 줄만 지운다`고 적힌 두 줄과 실패하는 테스트(`test_combat_power.py`, `test_check_combat_ratio.py`)를 지우고 배포한다 | `고친 뒤`의 비율이 `고치기 전`보다 `나머지`에 가깝다. 아니면 그 줄을 지웠다. 대검만 낀 제로의 배수가 1.287이다 |

### 1월 8일까지 할 것

| 번호 | 할 것 | 쓰는 곳 |
| --- | --- | --- |
| 17. 테스트 봇 (#101) | [QA 순회표의 준비](qa-checklist.md#준비)를 따라 한다. 테스트 환경이 없으면 개인 컴퓨터에서 띄운다 | 배포 전 QA (#151) |
| 18. 유저 설치 DM (#179) | 함께 있는 서버가 없는 부계정에 유저 설치만 한다. 명령을 쓰기 전, 쓴 직후, 하루 뒤에 DM이 가는지 [작업지시서 §3-4](user-install-work-order.md)대로 적는다 | 봇 DM 안내 화면 |
| 19. 메이플 업적 이름 대조 (#308) | 넥슨에 닿는 컴퓨터의 최신 `renewal` 폴더에서 `uv run python -m scripts.check_game_achievements`를 실행하고, 물으면 본인의 넥슨 개인 키를 붙여 넣는다. 화면의 글만 총괄에게 알린다. 끝 줄의 응답 크기와 걸린 시간은 #309에 댓글로 적는다. 봇은 8초(`_HISTORY_LIMIT`)가 넘으면 그 확인을 건너뛰니, 4초가 넘으면 배포 전에 제한을 늘리고 8초를 넘으면 `GAME_ACHIEVEMENTS=0`으로 배포한다. 키와 계정 정보는 화면에 나오지 않는다 | 이름이 틀린 업적은 소식이 되지 않는다. 배포 전 QA 전에 고친다 |

### 1.0.0 뒤에 해도 되는 것

배포를 막지 않는다. 무인 운영(1월 13일)에 필요하다.

| 할 것 | 값 |
| --- | --- |
| 계약 테스트의 넥슨 키 (#165) | 개발 단계 앱을 **따로** 등록해 받은 키를 GitHub 레포 → `Settings` → `Secrets and variables` → `Actions`에 `NEXON_CONTRACT_KEY`로 넣는다. 운영 키를 쓰지 않는다 |
| 문의용 레포 (#148) | 비공개(Private) 레포 `maple-mate-cs`. 협업자는 넣지 않는다. 배포 전에 문의가 오면 먼저 만든다 |
| 운영 디스코드 서버 (#160) | 이슈의 소유자 순서표: 채널 `문의`, `공지`(읽기만), `장애`(비공개) |

## 2. 정할 것

| 정할 것 | 권하는 답 | 답이 없으면 |
| --- | --- | --- |
| 처리방침: 문의와 삭제 요청을 받을 연락처 (#135) | 메일 주소 하나. 운영 디스코드 서버는 1.0.0 뒤에 생긴다 | 배포하지 않는다 |
| 처리방침: Railway의 지역과 로그 보관 기간 (#135) | 지역은 봇과 DB 서비스의 `Settings`에서 본다. 네 곳 모두 국외(미국 둘, 네덜란드, 싱가포르)라 국외 이전을 적는다. 로그는 Hobby 플랜이면 7일이다 | 배포하지 않는다 |
| 처리방침: 만 14세 미만 (#135) | "만 14세 미만은 쓸 수 없어요" 한 줄 | 배포하지 않는다 |
| 처리방침: 바뀐 날 | 배포일 | 총괄이 병합하기 전에 넣는다 |
| [릴리즈 글 초안](release-notes-1.0.0.md) | 그대로 | 배포하지 않는다 |
| 권하는 답으로 만든 것들 | 그대로 두고 바꿀 것은 1.0.1이나 다음 에픽으로 | 그대로 배포한다 |

## 3. 이관 미리 보기

운영 DB를 읽기만 한다. 봇이 켜져 있어도 된다. 1월 8일쯤 한 번, 배포하는 날 동의하기 직전에 한 번 한다. 마스터 키가 필요해 **소유자의 터미널에서만** 하고 에이전트 세션에서는 하지 않는다.

1. 최신 `renewal`을 받은 레포 폴더에서 `railway login`, `railway link`를 하고 `railway connect maple-mate-db --tunnel-only`로 임시 주소를 연다. 비밀번호가 화면에 나온다. 이 창은 열어 둔다.
2. 다른 터미널에서 한 줄씩 실행한다. 첫 줄에는 1번 화면의 주소 전체를, 둘째 줄에는 마스터 키를 붙여 넣는다. 화면에는 보이지 않는다.

   ```bash
   read -rs DATABASE_URL
   ```

   ```bash
   read -rs FERNET_MASTER_KEY
   ```

   ```bash
   export DATABASE_URL FERNET_MASTER_KEY
   uv run python -m scripts.account_merge_dry_run; echo "종료 코드 $?"
   unset DATABASE_URL FERNET_MASTER_KEY
   ```

3. 임시 주소를 `Ctrl+C`로 닫고 `railway logout`을 한다.

| 출력 | 뜻 | 멈추는 값 |
| --- | --- | --- |
| `이관 뒤의 건수` 7줄 | 새 표에 생길 행 수 | 아는 유저 수와 크게 다르다 |
| `서버마다 키가 다른 유저` | 가장 최근 키 하나만 남고 DM 안내를 받는 사람 | |
| `참여 중이지만 키가 없는 유저` | 비교와 소식에서 빠지는 사람 | |
| `키가 없던 서버에 다른 서버의 키가 쓰이는 유저` | 한 서버에서는 키를 지웠거나 넣지 않았는데, 다른 서버에 남은 키가 그 사람의 키가 되는 사람 | |
| `그중 그 서버에 참여 중이라 강화 운도 비교에 나오는 유저` | 위 사람 가운데 키를 지운 서버에서도 강화 운이 보이는 사람 | 1명 이상이면 소유자가 보고 정한다. 권하는 답은 그대로 두기다. 참여는 본인이 눌렀고, `참여 취소`로 바로 빠질 수 있다 |
| `복호화 실패` | 마스터 키로 풀리지 않는 키 | 1 이상 |
| 종료 코드 | 이대로 배포하면 이관이 멈추는지 | 1 |

건수는 채팅으로만 주고받는다. 복호화 실패 줄에는 서버와 유저의 ID가 있어 이슈와 PR에 붙이지 않는다.

## 4. 동의

총괄이 병합할 커밋, 그 커밋의 CI와 QA 결과, 3번의 건수를 한 글에 붙여 아래 둘을 묻는다. 소유자가 그 글에 직접 답해야 한다. 앞서 받은 "권하는 대로"는 이 동의가 아니다.

### 운영 DB의 구조를 바꾸고 유저 데이터를 옮긴다

> 서버마다 따로 저장하던 키와 캐릭터를 한 사람에 하나로 모아 새 표에 **복사**합니다. 원래 표는 2주 동안 그대로 둡니다. 배포해도 될까요?

| 마이그레이션 | 하는 일 | 지금 있는 데이터 |
| --- | --- | --- |
| 계정 이관 `b4d9e2c7a615` (#105) | 새 표 여섯 개에 키, 캐릭터, 알림, 경험치 기록을 모아 복사한다 | 원래 표는 그대로. 새 표에 사본이 생긴다 |
| 일일 소식 `c5a8f1d3b927` (#126) | 최고값, 보낼 소식, 하루 카드 수를 적을 빈 표 셋 | 그대로 |
| 강화 소식 `d2e7b4a9c613` (#125) | 어디까지 확인했는지 적을 빈 표 하나 | 그대로 |
| 발송 멈춤 `e6b1f4d8c729` (#131) | DM이 막힌 사람을 적을 빈 표 하나, 채널 설정에 빈 칸 하나 | 그대로 |
| 사용 지표 `f7c2a5d9e483` (#133) | 날짜, 항목, 횟수만 적을 빈 표 하나 | 그대로 |
| 캐릭터 정리 `a8d3b6e0f594` (#108) | 캐릭터마다 저장할 순위에서 한 번 빠진 날을 적을 빈 칸 하나 | 그대로 |
| 메이플 업적 `b3f6d8a2c471` (#309) | 업적 105개를 이뤘는지 적을 빈 표 하나, 참여 기록에 업적 소식 스위치 칸 하나 | 그대로. 지금 참여 중인 사람의 스위치는 꺼짐으로 채운다 |
| 강화 운 스위치 `c7e4a1d9b562` (#287) | 참여 기록에 강화 운 스위치 칸 하나 | 그대로. 지금 참여 중인 사람의 스위치는 켜짐으로 채워 전처럼 강화 운에 나온다 |

| 유저가 느끼는 것 | |
| --- | --- |
| 키를 넣고 소식에 참여한 사람 | 키, 캐릭터, 참여, 알림이 그대로다. 정기 경험치 DM만 없어진다 |
| 매일 10시에 경험치 리더보드를 받던 채널 | 더는 올라오지 않는다. 대신 월요일 10시에 **소식 채널**로 지난 7일의 경험치 그래프가 올라온다. 소식 채널을 고르지 않은 서버에는 올라오지 않는다 |
| 서버마다 다른 키를 넣은 사람 | 마지막에 고친 서버의 키 하나만 쓴다. 다른 계정의 강화 이력과 스케줄러 알림은 더 볼 수 없다. DM으로 알리고 본인이 바꿀 수 있다 |
| 등록만 하고 `참여하기`를 누르지 않은 사람 | **비교에 나오지 않는다.** 전에는 등록하면 `/스펙` 비교에 나왔다. `/비교`를 누르면 `참여하기`가 나온다. 배포 직후에는 `/비교`에 사람이 적어 보일 수 있다 |
| 키 없이 닉네임만 등록한 사람 | 키를 넣을 때까지 비교와 소식에서 빠진다. 전에는 소식에 나왔다 |
| 한 서버에서만 키를 지운 사람 | 다른 서버에 남은 키가 그 사람의 키가 된다. 키를 지운 서버에 참여가 남아 있으면 강화 운도 그 서버의 비교에 나온다 |
| 소식에 참여한 사람 | 강화·파괴·업적 소식은 꺼진 채로 시작한다. 업적은 본인이 내 설정에서 켜기 전에는 넥슨에 묻지도 저장하지도 않는다. 강화 운 순위에는 나온다(전에도 `/스타포스`에 키 등록자가 모두 나왔다). 이제 참여를 취소하지 않고 내 설정에서 강화 운만 끌 수 있다 |
| 비공개로 소식을 보던 서버 | 소식이 멈춘다. 관리 권한자가 채널을 다시 고른다 |
| 배포 다음 날 08:20부터 | 매일 갱신이 계정의 레벨 상위 캐릭터를 더 저장한다. 직접 고른 대표가 없으면 대표가 바뀔 수 있다 |
| 배포 뒤 두 번째 08:20부터 | 자동으로 저장한 캐릭터가 매일 08:20 갱신에서 두 번 이어서 순위에서 빠지면 그 캐릭터를 지운다. **전부터 등록한 캐릭터, 직접 고른 대표, 뺀 캐릭터는 지우지 않는다.** 경험치 기록은 90일까지 남는다 |

**되돌릴 수 있나:** 2027-01-24까지 된다. 지어낸 데이터로 올렸다 내려 원래 표의 내용과 구조가 그대로인 것을 봤다([이관 시험](#이관-시험)). 되돌리면 그사이 새로 생긴 강화 운과 강화·파괴·업적 소식 설정, 이룬 메이플 업적, 환영 기록, 최고값, 사용 지표, 자동으로 더 저장한 캐릭터가 사라진다. **기존 유저가 그사이 바꾼 대표와 알림 설정, 새로 쌓인 경험치 기록은 배포 전으로 돌아간다. 그사이 끈 알림은 다시 켜진다. 강화 운을 끈 사람도 이전 봇의 `/스타포스`에는 다시 나온다.** 새 유저와 바꾸거나 지운 키는 남는다. 원래 표를 지우는 것은 2주 뒤에 따로 묻는다.

**메이플 업적 소식을 켠 채로 나간다**(2026-12-30 소유자 결정). 넥슨의 `업적 정보 조회`를 키를 맡긴 서비스에서 써도 되는지는 확인하지 않았다. 끄려면 Railway → 봇 서비스 → `Variables`에 `GAME_ACHIEVEMENTS=0`을 넣는다. 다시 켜질 때 동의 글과 내 설정에서 업적이 빠지고, 다음 소식 확인(08:00~00:45, 15분마다)에서 저장한 업적을 지운다. 사이트와 처리방침, 릴리즈 글의 업적은 PR로 따로 뺀다. 표와 칸은 빈 채로 남아 마이그레이션은 그대로다.

### 봇이 서버에서 나가면 그 서버의 기록을 지운다

> 1.0.0부터 메이트를 내보낸 서버의 채널 설정과 참여 기록을 자동으로 지웁니다. 지운 것은 되돌릴 수 없습니다. 켠 채로 배포해도 될까요? (#149)

| 항목 | 내용 |
| --- | --- |
| 지우는 것 | 그 서버의 소식·공지·썬데이 채널 설정, 참여 여부, 환영 기록, 소식의 직전 비교 값과 보낼 소식 |
| 지우지 않는 것 | 사람마다 저장한 키, 캐릭터, 알림, 경험치 기록. 다른 서버의 기록. 2주 동안 두는 원래 표 |
| 지우는 때 | 나간 신호를 받고 디스코드에 다시 물어 봇이 없다고 답할 때 바로. 봇이 꺼져 있던 동안 나갔으면 한 시간 넘게 떨어진 두 번의 확인 뒤 |
| 지금 데이터 | 배포할 때 지우는 것은 없다. 1.0.0 전에 이미 나간 서버의 기록은 건드리지 않는다 |
| **되돌릴 수 있나** | **없다.** 마이그레이션을 내려도 돌아오지 않는다. 최근 7일의 백업에서 손으로 꺼내는 길만 있다. 다시 초대하면 새 서버로 시작해 채널을 다시 고르고 참여를 다시 누른다 |
| 원하지 않으면 | 이 삭제만 끄는 PR을 먼저 만들고 배포한다. 처리방침의 `지우는 방법`도 고친다 |

## 5. 배포

[main 병합 조건](../CLAUDE.md#main-병합-조건) 여섯 줄이 채워졌고 두 동의를 받은 뒤에 시작한다.

| 차례 | 누가 | 하는 일 | 다음으로 가는 조건 |
| --- | --- | --- | --- |
| 1 | 총괄 | 준비 확인: 병합할 커밋의 CI가 초록(`migration-gate`만 빨강), 보안 점검을 한 커밋과 `maple_mate/`가 같음 | 같다 |
| 2 | 소유자 | **지금 운영에 떠 있는 커밋을 적어 둔다.** Railway → 봇 서비스 → `Deployments`의 활성 배포. 되돌릴 때 쓴다 | 적었다 |
| 3 | 소유자 | **봇을 멈춘다.** 같은 화면에서 활성 배포의 `⋮` → `Remove`. 멈추지 않으면 이관하는 동안의 등록이 새 표에서 빠진다 | 디스코드에서 메이트가 오프라인 |
| 4 | 소유자 | 멈춘 **뒤** 백업을 뜨고 [맥미니에 받아](db-backup.md#맥미니에-받아-두기) SHA-256을 견준다 | 로그와 같다 |
| 5 | 총괄 | `renewal`에서 `main`으로 가는 PR을 **머지 커밋**으로 병합한다 | `main`의 CI가 초록 |
| 6 | Railway | CI를 기다렸다가(`WAITING`) 빌드하고 띄운다. 켜질 때 이관한다. 하나라도 틀리면 전부 취소되고 봇이 뜨지 않는다 | 배포가 `Active` |
| 7 | 총괄 | 아래 명령으로 릴리즈를 만든다 | `v1.0.0` 태그 |
| 8 | 소유자 | `db-backup` 서비스: `Settings`의 Branch를 `main`으로, `Variables`에서 `PGOPTIONS`를 지운다. 변경 목록을 보고 `Deploy` | 다음 날 `jobs.db_backup`이 `ok` |

```bash
gh release create v1.0.0 --target <머지 커밋의 전체 SHA> --title v1.0.0 --generate-notes --notes-file docs/release-notes-1.0.0.md
```

6번에서 두 시간 안에 CI가 끝나지 않거나 실패하면 Railway는 그 배포를 건너뛴다. CI를 다시 돌려 초록이 된 뒤에도 배포되지 않으면 Railway에서 `Cmd+K` → `Deploy Latest Commit`을 누른다.

## 6. 확인

| 때 | 볼 것 | 정상 |
| --- | --- | --- |
| 바로 | `https://<봇 주소>/health` | `status`, `db`, `discord`가 `ok`. `nexon.state`는 처음에 `unknown`일 수 있다 |
| 바로 | 배포 로그 | `Running upgrade a3f8c6d1e520 -> b4d9e2c7a615`부터 `c7e4a1d9b562`까지 여덟 줄 |
| 바로 | 소유자가 자기 서버에서 `/비교` | 카드가 채널에 올라온다 |
| 바로 | 카드의 `레벨`, `아이템` → `다음` | 화면이 바뀐다 |
| 바로 | 아이템 화면의 `자세히` | 보던 화면은 그대로고 나와 친구의 옵션이 새 메시지로 나에게만 보인다 |
| 바로 | 아무나 우클릭 → 앱 → `메이트 설정` | 내 캐릭터와 키가 그대로다. 본인만 보인다 |
| 바로 | 봇 DM에서 `/스케줄러` | 남은 것이 나온다 |
| 1시간 안 | 디스코드의 명령 목록 | 서버에 `/비교`, 봇 DM에 `/스케줄러`만 있다 |
| 1시간 안 | 사이트의 명령 쪽과 처리방침 | 새 글이고, 처리방침의 바뀐 날이 배포일이다 |
| 다음 날 08:20 뒤 | 캐릭터 갱신과 키 통합 안내 DM | `/health`의 `jobs`에 `late`가 없다 |
| 다음 날 10:00 뒤 | 일일 소식 | 소식이 있던 서버에 한 장 |
| 다음 월요일 10:00 뒤 | 주간 경험치 그래프와 로그의 `주간 경험치 그래프: 발송 N` | 소식 채널이 있고 참여자가 두 명 이상인 서버에 월드마다 한 장. 월요일이 아닌 날 배포하면 다음 날 10:00에 처음 올라온다 |
| 다음 날 | `/health`의 `jobs.db_backup` | `ok` |
| 다음 날 | GitHub의 Dependabot | 첫 주간 실행이 보인다 |
| 배포 뒤 | [STATE.md](STATE.md)의 에픽, 확인 필요 표 | 총괄이 리뉴얼을 끝난 것으로, 테스트 봇의 브랜치를 `epic/ops`로 고친다 |
| 2027-01-24 | 맥미니의 백업 파일 | 지운다. 원래 표를 지우는 리비전은 따로 동의를 받는다 |

## 7. 되돌리기

| 일어난 일 | 하는 일 |
| --- | --- |
| 봇이 뜨지 않고 로그에 이관 오류가 있다 | DB는 배포 전 그대로다. 아래 4번만 해서 이전 봇을 켜고 로그의 단계와 오류 코드를 본다 |
| 봇이 뜨지 않고 로그에 `DB에 붙지 못함`이 이어진다 | 되돌리지 않는다. 이관은 시작하지 않았다. `maple-mate-db`가 켜져 있는지 본다. DB가 돌아오면 봇이 저절로 이어서 뜬다. 5분을 넘겨 배포가 실패로 끝났으면 DB를 켠 뒤 봇을 다시 배포한다 |
| 떴지만 유저 데이터가 틀리다: 키나 캐릭터가 사라짐, 남의 것이 보임, 참여하지 않은 사람이 소식에 나옴 | **바로** 되돌린다 |
| `/health`가 `down`이거나 재시작을 되풀이한다 | 30분 안에 원인을 찾지 못하면 되돌린다 |
| 화면, 문구, 소식 한 종류의 버그, 느린 응답 | 되돌리지 않는다. `hotfix/*`로 고쳐 1.0.1로 내보낸다 |

되돌리기는 소유자가 정하고 소유자가 한다. **순서를 바꾸면 이전 봇이 `Can't locate revision`으로 뜨지 않는다.** Railway의 롤백은 DB를 되돌리지 않는다.

1. **봇을 멈춘다.** 활성 배포의 `⋮` → `Remove`.
2. **백업을 뜬다.** 봇이 멈춘 상태에서 [5번의 4](#5-배포)처럼 백업 하나를 뜨고 맥미니에 받는다. 내린 뒤에 잘못을 찾아도 이 시점으로 돌아올 수 있다. 매일 뜨는 백업은 하루 전 것일 수 있다.
3. **DB를 내린다.** 3번의 방법으로 임시 주소를 열고 `DATABASE_URL`을 넣은 뒤, 1.0.0 커밋을 받은 폴더에서 실행한다. 마스터 키는 필요 없다.

   ```bash
   uv run alembic downgrade a3f8c6d1e520
   ```

   `Running downgrade` 여덟 줄이 나오고 `uv run alembic current`가 `a3f8c6d1e520`이면 된다.
4. **이전 봇을 켠다.** 이전 봇을 내린 지 72시간 안이면 5번의 2에서 적어 둔 배포의 `⋮` → `Rollback`. **Hobby 플랜은 내려간 배포의 이미지를 72시간만 보관한다.** 그 뒤에는 총괄이 `main`에서 머지 커밋을 되돌리는 커밋(`git revert -m 1 <머지 커밋>`)을 올리면 CI 뒤에 이전 봇이 배포된다.
5. **총괄이 할 일:** 72시간 안에 `Rollback`을 썼어도 `main`에 되돌리는 커밋을 올린다. 그러지 않으면 다음 병합이나 다시 배포 때 1.0.0이 또 뜨고 다시 이관된다. 사이트도 이 커밋으로 돌아간다. 고쳐서 다시 내보낼 때는 이 되돌림 커밋부터 되돌린다.
6. `db-backup`의 Branch를 `renewal`로 되돌리고 `PGOPTIONS`를 다시 넣는다.

되돌린 뒤 다시 배포하면 이관도 처음부터 다시 된다. 다만 키 통합 안내 DM은 이미 한 바퀴 돌았으면 다시 가지 않고, 본인이 메이트를 쓸 때 본인만 보이게 나온다.

## 이관 시험

2026-12-29에 임시 Postgres 16에서 지어낸 데이터로 `main`의 구조(`a3f8c6d1e520`)부터 1.0.0의 구조(`a8d3b6e0f594`)까지 올리고 내렸다. 운영 DB에는 접속하지 않았다.

마이그레이션 다섯 개로 먼저 쟀고, 여섯째(#108)를 더한 뒤 다시 돌렸다. 72명은 같은 데이터로 같은 시간이었다. 1,500명은 새로 지은 데이터(등록 3,459, 캐릭터 8,168, 경험치 기록 842,026)로 올리기 4.9초, 내리기 0.5초, 174MB → 221MB였고 값이 모두 맞았다. 아래 표는 먼저 잰 값이다.

일곱째(#309)는 빈 표 하나와 기본값이 있는 칸 하나라 이 시험을 다시 돌리지 않았다. 지어낸 데이터를 `main`의 구조에서 끝까지 올리고, 이 리비전만 내렸다 다시 올려 다른 표와 칸이 그대로인 것은 `tests/db/test_news_game_achievement.py`가 본다. 여덟째(#287)도 기본값이 있는 칸 하나라 같다. `tests/db/test_luck_switch.py`가 본다.

| 데이터 | 유저 72명, 서버 8곳과 DM | 유저 1,500명 |
| --- | --- | --- |
| 원래 표의 행 | 등록 165, 캐릭터 387, 경험치 기록 48,895 | 등록 3,492, 캐릭터 8,411, 경험치 기록 819,048 |
| DB 크기 | 72MB | 198MB → 243MB, 쓰는 동안 기록(WAL) 71MB |
| 올리기 | 0.8초 | 6.7초 |
| 내리기 | 0.5초 | 0.5초 |
| 새 표의 값 | 모두 맞음 | 모두 맞음 |

| 본 것 | 결과 |
| --- | --- |
| 서버마다 다른 키, 한 서버만 키 없음, 키 없음, DM에서만 등록, 두 사람이 같은 키, 등록 없이 남은 행 | 이관 코드를 쓰지 않고 따로 계산한 답과 행마다 같다 |
| 1.0.0의 함수로 읽기: 비교 대상, 키 통합 안내, 정시 알림, 공지·썬데이 DM | 참여했고 키가 있는 사람만, 켜 둔 사람만 나온다 |
| 바꾼 것 없이 내리기 | 원래 표 13개의 내용과 구조가 그대로다. 다시 올려도 맞다 |
| 새 유저, 키 교체, 키 삭제, 새 서버 참여 뒤에 내리기 | 손대지 않은 유저는 그대로, 넷은 이관 계획의 되돌리기 표대로다. 이전 봇의 함수가 읽는다 |
| 이관한 유저 모두에게 매일 갱신을 엿새 돌리기(날마다 계정 목록이 바뀜) | 이관된 캐릭터는 하나도 지워지거나 세어지지 않는다. 자동 저장 캐릭터는 두 번 이어서 빠진 날 지워지고 한 사람에 많아야 20개다. 그 뒤에 내려도 원래 표가 맞다 |
| 서버 퇴장 정리 | 그 서버의 설정과 참여만 지워진다. 내려도 돌아오지 않는다 |
| 풀리지 않는 키, 마스터 키 없음, 틀린 마스터 키, 도중에 끊김 | 넷 다 멈추고 DB는 그대로다 |
| 다른 연결이 표를 읽는 중(백업이 도는 중) | 그 연결이 끝날 때까지 기다렸다가 이관한다 |
| 내리지 않고 이전 봇 켜기 | `Can't locate revision`으로 뜨지 않는다 |

보지 못한 것: 운영과 같은 Postgres 18(CI의 `migrations` 잡이 18에서 본다), Railway 볼륨의 속도, 실제 데이터의 모양(3번이 본다).

## 부록: 출처

2026-12-29에 읽었다. 로그인이 필요한 화면은 직접 보지 못해 이름이 조금 다를 수 있다.

| 내용 | 출처 |
| --- | --- |
| `Wait for CI`, 두 시간, `Deploy Latest Commit` | [Railway: GitHub Autodeploys](https://docs.railway.com/deployments/github-autodeploys) |
| 헬스체크 300초, 실패하면 이전 배포 유지 | [Railway: Healthchecks](https://docs.railway.com/deployments/healthchecks) |
| `Remove`, `Rollback` | [Railway: Deployment Actions](https://docs.railway.com/deployments/deployment-actions) |
| 이미지 보관 72시간(Hobby) | [Railway: Plans](https://docs.railway.com/pricing/plans) |
| 로그 보관 7일(Hobby) | [Railway: Logs](https://docs.railway.com/observability/logs) |
| 지역 네 곳 | [Railway: Regions](https://docs.railway.com/reference/deployment-regions) |
| `railway.json`의 기한 2027-01-01 | [Railway: Config as Code](https://docs.railway.com/config-as-code) |
| 변수와 대기 중인 변경 | [Railway: Variables](https://docs.railway.com/variables) |
| `Volume Usage` | [Railway: Metrics](https://docs.railway.com/observability/metrics) |
| `--tunnel-only` | [Railway: railway connect](https://docs.railway.com/cli/connect) |
| 개발 단계와 서비스 단계의 한도, 새 앱 등록 | [넥슨 Open API: 사전 준비](https://openapi.nexon.com/guide/prepare-in-advance) |
| `Installation`의 설정 | [Discord: Getting Started](https://docs.discord.com/developers/quick-start/getting-started) |
| `Privileged Gateway Intents` | [Discord: Privileged Intents](https://docs.discord.com/developers/gateway/getting-started-with-privileged-intent-review) |
| `Branch Tracking` | [Vercel: Git](https://vercel.com/docs/git#production-branch) |
| 환경 변수는 새 배포부터 | [Vercel: Environment Variables](https://vercel.com/docs/environment-variables/managing-environment-variables) |
| `Advanced Security` | [GitHub: Security settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-security-and-analysis-settings-for-your-repository) |
| `Workflow permissions` | [GitHub: Actions settings](https://docs.github.com/en/repositories/managing-your-repositorys-settings-and-features/enabling-features-for-your-repository/managing-github-actions-settings-for-a-repository) |
| `Tool permissions` | [Claude: Connectors](https://claude.com/docs/connectors) |
