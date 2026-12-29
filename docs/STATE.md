# maple-mate 현재 상태

운영 환경과 진행 중인 에픽의 기준 문서다. 규칙은 [CLAUDE.md](../CLAUDE.md), 이슈별 진행은 GitHub 이슈에 있다. 값이 바뀌면 바꾸는 PR에서 같이 고친다.

마지막 확인: 2026-12-28

## 운영 환경

| 항목 | 상태 | 근거 |
| --- | --- | --- |
| 봇 배포 | Railway. main에 병합하면 바로 운영에 배포된다 | #178 |
| 빌드 | `Dockerfile` | [railway.json](../railway.json) |
| 실행 | 인스턴스 1개. 디스코드 봇, FastAPI, 스케줄러가 한 프로세스에서 돈다. 늘리지 않는다. 봇이 둘이면 디스코드 버튼과 명령을 둘 다 받아 두 번 처리하고, 넥슨 호출 간격도 따로 센다. 스케줄러 잡은 DB 잠금이 동시에 도는 것을 막지만, 한쪽이 끝난 뒤 다른 쪽이 시작하면 또 돈다 | [railway.json](../railway.json), [main.py](../maple_mate/main.py), [bot/core.py](../maple_mate/bot/core.py), [notification/scheduler.py](../maple_mate/notification/scheduler.py) |
| 마이그레이션 | 컨테이너가 뜰 때 `alembic upgrade head`가 자동으로 돈다 | [Dockerfile](../Dockerfile) |
| 헬스체크 | `/health`. DB, 디스코드, 넥슨, 잡별 마지막 실행을 본다. DB와 디스코드가 함께 준비될 때까지 503이라 그 전에는 새 배포로 바뀌지 않는다. 한 번 준비된 뒤에는 고장이 나도 200이고 본문의 `status`가 `degraded`나 `down`이 된다 | [railway.json](../railway.json), [api/health.py](../maple_mate/api/health.py) |
| 재시작 | 실패로 끝나면 10회까지 자동으로 다시 시작한다 | [railway.json](../railway.json) |
| 롤백 | 수동. 이미지와 변수만 되돌아가고 DB 변경은 되돌아가지 않는다 | #138, #157 |
| DB 백업 | **백업 일정이 없다.** 백업은 1개뿐이고 2027-01-12에 만료된다 | #159 (2026-12-28 확인) |
| Railway 접근 | 권한은 계정 단위이고 프로젝트 토큰은 쓸 수 없다. 커넥터로 상태, 배포 목록, 로그, 웹훅, 백업 일정을 다룰 수 있고 롤백 도구는 없다. 에이전트에게 여는 범위는 아직 정하지 않았다 | #136 (2026-12-28 확인) |
| 환경 변수 | 이름과 설명은 `.env.example`에 있다. 값은 문서에 적지 않는다 | [.env.example](../.env.example) |
| 사이트 | `site/` 폴더를 Vercel에 배포한다 | #134, [배포 런북](website-deploy-runbook.md) |

## 확인 필요

아직 확인하지 못한 값이다. 추측하지 않고, 확인하면 근거와 함께 위 표로 옮긴다.

| 항목 | 참고 | 이슈 |
| --- | --- | --- |
| 지금 운영에 배포된 커밋 | | #136 |
| `NEXON_THROTTLE` 운영 값 | 넥슨 서비스 단계 앱 키라면 0.02여야 한다. 코드 기본값은 0.25다 (`PRODUCT.md`의 성능 예산, `.env.example`) | #152 |
| 운영 DB의 위치와 버전 | 로컬과 CI는 Postgres 16이다 | #153, #159 |
| Railway가 CI 통과를 기다리는지 | | #137 |
| Vercel의 운영 브랜치와 도메인 | | #134 |

## 진행 중인 에픽

지금은 **리뉴얼** 에픽의 "기반" 마일스톤이다.

| 에픽 | 마일스톤 | 브랜치 | main 병합 | 버전 |
| --- | --- | --- | --- | --- |
| 리뉴얼 | 기반, 온보딩, 비교와 화면, 스케줄러, 소식, 사이트와 지표, Railway, 보안, 배포 | `renewal` | 2027-01-10 | 1.0.0 |
| 무인 운영 | 무인 운영, 넥슨 업데이트 대응 | `epic/ops` (`renewal`에서 땄다) | 2027-01-13 | 1.1.0 |
| 이후의 에픽 | 에픽마다 새 마일스톤 | `epic/<이름>` | 에픽이 끝날 때 | 1.2.0부터 |

테스트 봇이 따라갈 브랜치는 `renewal`이다. 자동 배포는 아직 없다 (#101).

## 작업 현황

```bash
# 지금 마일스톤("기반", 1번)의 열린 이슈
gh api --paginate 'repos/mindongdong/maple-mate/issues?milestone=1&per_page=100' --jq '.[] | select(.pull_request | not) | "#\(.number) \(.title)"'
# 소유자의 답이나 승인을 기다리는 이슈
gh api --paginate 'repos/mindongdong/maple-mate/issues?labels=blocked&per_page=100' --jq '.[] | select(.pull_request | not) | "#\(.number) \(.title)"'
```

`gh issue list`는 클라우드의 Claude Code 세션에서 막혀 있어 쓰지 않는다. 마일스톤 번호는 `gh api repos/mindongdong/maple-mate/milestones --jq '.[] | "\(.number) \(.title)"'`로 본다.

소유자가 준비하는 이슈: #101 (테스트 봇 토큰과 Railway 테스트 환경), #179 (유저 설치 DM 확인)

## 에이전트 루프

이슈의 `stage:` 라벨을 보고 `plan` → `design` → `dev` → `review` → 머지를 돌린다. 판단과 GitHub 쓰기는 [ops/agent_loop.py](../ops/agent_loop.py), 단계의 일은 [.claude/skills/](../.claude/skills/)의 `stage-*`가 한다. `blocked`를 붙이면 멈추고, 떼면 그 단계부터 이어진다.

단계별 모델: 기획(`plan`)과 검토(`review`)는 `fable`, 디자인(`design`)과 개발(`dev`)은 `opus`, 모두 effort `high`. `fable`의 한도가 차면 그 단계를 `opus`로 이어 가고 보고의 "모델을 바꾼 이슈"에 적는다. 맥미니는 `ops/agent_loop.py`의 `MODELS`를 쓰고, 클라우드는 총괄 세션이 지킨다.

지금은 클라우드의 총괄 세션이 돌린다. 맥미니는 준비 스크립트만 있고 아직 켜지 않았다 (#162). **한 번에 한 곳에서만 돌린다.** 두 곳에서 돌면 같은 이슈를 함께 잡는다. 같은 클론에서 겹쳐 실행하는 것은 파일 잠금이 막는다.

### 클라우드

최신 `renewal`에서 명령을 실행한다. 작업 브랜치의 스크립트를 쓰지 않는다.

1. `uv run --frozen python ops/agent_loop.py next`의 첫 이슈를 고른다.
2. `git worktree add --detach <폴더> <시작점>`. 시작점은 `origin/issue-<번호>`, 없으면 `origin/<머지할 브랜치>`다.
3. 새 세션에 폴더와 이슈 번호를 주고 `.claude/skills/stage-<단계>/SKILL.md`를 읽고 따르게 한다.
4. `uv run --frozen python ops/agent_loop.py finish <번호> <단계> <폴더>/.loop/result.json`. CI를 최대 60분 기다린다. 끊기면 같은 명령을 다시 실행한다. "이 결과는 쓰지 않는다"로 끝나면 이슈가 바뀐 것이다. 폴더를 지우고 처음부터 다시 한다.

앞 단계의 `finish`가 끝난 뒤에 다음 단계의 세션을 연다. 먼저 열면 라벨이 바뀌기 전에 쓴 결과라 거절된다.

### 맥미니

LaunchDaemon이라 정전 뒤 로그인하지 않아도 소유자 계정으로 돈다. 스크립트는 `epic/ops`에서 받는다. `epic/ops`가 main에 나가면 `ops/agent-loop.sh`가 받는 브랜치를 `main`으로 바꾼다.

**켜기.** 소유자가 한다. 20분쯤 걸린다.

1. `git`, `uv`, `gh`, `claude`를 설치한다. `claude --version`은 2.1.354 이상이어야 한다
2. **시스템 설정 > 개인정보 보호 및 보안**에서 FileVault를 끌지 정하고, **사용자 및 그룹**에서 자동 로그인이 꺼져 있는지 본다

   | 설정 | 권하는 값 | 위험 |
   | --- | --- | --- |
   | FileVault | 끔 | 끄면 맥을 가져간 사람이 디스크를 읽을 수 있다. 켜 두면 정전 뒤 사람이 암호를 넣어야 시작한다. 업무나 개인 자료가 있으면 켜 두고 직접 푼다 |
   | 자동 로그인 | 끔 | 켜면 다시 켜기만 해도 누구나 화면을 쓴다. 루프에는 필요 없다 |

3. 토큰 두 개를 만든다. 채팅이나 이슈에 적지 않는다
   - GitHub의 세분화된 토큰: 레포는 maple-mate 하나, 권한은 Contents·Issues·Pull requests의 읽기와 쓰기, 기한은 1년 이내
   - Claude: 터미널에서 `claude setup-token`. 1년 뒤에 끝난다
4. 클라우드의 개발 루프를 멈춘다. 아침 보고는 끄지 않는다
5. 아래를 실행한다. 전용 클론에는 `.env`를 두지 않는다
   ```bash
   git clone -b epic/ops https://github.com/mindongdong/maple-mate.git ~/maple-mate-agent/repo
   ~/maple-mate-agent/repo/ops/mac.sh install
   ~/maple-mate-agent/repo/ops/mac.sh check
   ```
6. `check`의 안 된 항목을 적힌 대로 고치고, 마지막 사용률을 claude.ai의 설정 > 사용량과 비교한다
7. 전원 코드를 뺐다 꽂고 로그인하지 않은 채 5분 기다린다. 로그인해서 `~/maple-mate-agent/logs/loop.log`에 그사이의 시각이 있는지 본다

| 할 일 | 명령 |
| --- | --- |
| 잠깐 끄기. 돌던 세션도 끝나고, 다시 켜면 이어서 한다. 재시동하면 저절로 켜진다 | `sudo launchctl bootout system/com.maple-mate.agent-loop` |
| 다시 켜기 | `~/maple-mate-agent/repo/ops/mac.sh install` |
| 토큰 바꾸기 | `~/maple-mate-agent/tokens`를 지우고 `mac.sh install` |
| 지우기. 토큰, 전원 설정, 클론은 남고 지우는 방법을 알려 준다 | `~/maple-mate-agent/repo/ops/mac.sh uninstall` |

- 토큰은 `~/maple-mate-agent/tokens`(권한 600)에만 있다. 끝나는 날은 켤 때 여기에 적는다: 아직 없음
- 로그는 `~/maple-mate-agent/logs/`에, 돌고 있는 작업은 `~/maple-mate-agent/work/`에 있다. 진행이 없으면 `loop.log`를 본다
- 로그인이나 네트워크 오류는 이슈의 실패로 세지 않고 풀릴 때까지 다시 해 본다. 한 이슈에서 3시간 넘게 이어지면 그 이슈에 댓글을 남기고 보고의 "막힌 이슈"에 나온다
- GitHub 토큰에 Workflows 권한이 없어 `.github/workflows`를 바꾸는 이슈는 푸시가 거절된다. 클라우드에서 한다
- 카드가 바뀌는 이슈는 맥에 맡기기 전에 `fonts-nanum` 20200506-1의 `NanumGothic.ttf`와 `NanumGothicBold.ttf`를 `/Library/Fonts`에 두고 `uv run pytest tests/test_card_gallery.py`가 건너뛰지 않고 통과하는지 본다. 아니면 클라우드에서 한다

### 사용률

- 모든 모델이 함께 쓰는 5시간과 주간 중 높은 쪽이 85%면 새 세션을 열지 않는다(`ops/agent_loop.py`의 `CAP`). 돌던 세션이 더 쓰는 몫을 빼 90% 부근에서 멈추려는 값이다. 초기화되면 저절로 이어진다.
- `fable`의 주간 한도가 85%면 멈추지 않고 `opus`로 한다. claude.ai의 추가 사용량(usage credits)은 꺼 둔다. 켜져 있으면 한도를 넘은 `fable` 사용이 묻지 않고 청구된다.
- 맥미니는 세션 기록의 `rate_limit_event`에서 읽고 읽은 시각을 함께 적는다. 실제 값과 맞는지는 아직 확인하지 않았다 (#162).
- 클라우드에는 세션 기록이 없어 총괄 세션이 직접 읽고 지킨다.
- 읽지 못하면 멈추지 않고 한 번에 한 세션만 돌리며, 보고에 읽지 못했다고 적는다.

### 보고

최신 `epic/ops`의 `uv run --frozen python ops/agent_loop.py report`가 사실을 모으고 [dev-report](../.claude/skills/dev-report/SKILL.md) 스킬이 글로 다듬는다. 매일 09:00에 총괄 세션이 보낸다. 맥미니는 상한에서 멈출 때 `logs/stopped-<다시 시작할 시각>.md`를 남긴다.

## 낡은 문서

아래는 지금과 다르다. #153에서 정리한다.

- `render.yaml`, `docs/deploy-*.md`, `docs/cicd-*.md`: 예전 배포처인 Render 기준이다.
- `maple-discord-bot-design.md`: 호스팅이 자체 서버(Mac Mini)로 적혀 있다.
