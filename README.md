# maple-mate

친구 그룹용 메이플스토리 디스코드 봇 (discord.py + FastAPI 단일 프로세스).

## 한 줄 실행 (앱+DB 전체)

```bash
cp .env.example .env              # 최초 1회 — 시크릿 5종을 채운다(없으면 기동 거부)
docker compose up --build         # db + app(봇·FastAPI·스케줄러) 동시 기동
```

`app` 컨테이너가 `alembic upgrade head` → 봇 기동까지 자동 처리한다. `/health` 는 `localhost:8080`.

## 개발 루프 (호스트에서 직접 실행)

```bash
docker compose up -d db           # 로컬 Postgres만 (호스트 :5433)
uv run alembic upgrade head       # 스키마 마이그레이션
uv run pytest                     # 오프라인 테스트 (live 마커 기본 제외)
uv run ruff check . && uv run ruff format --check .   # 린트·포맷 (CI 와 동일)
```

로컬 봇 실행은 `.env` 에 `DEV_GUILD_ID` 를 채우면 길드 커맨드가 즉시 동기화된다. 봇 DM에서 쓰는 `/스케줄러`만 글로벌로 올라가고 그 봇의 다른 글로벌 커맨드는 지워지므로 테스트 봇에서만 채운다.

CI는 `main`·`renewal`·`epic/*`로 가는 PR과 푸시에서 돈다. 브랜치 보호를 걸지 않으므로 `lint`·`test`·`migrations`·`secrets`가 모두 통과한 PR만 머지한다. 잠금 파일이 바뀌면 `deps`도 통과해야 한다.

배포: main에 병합하면 Railway가 바로 운영에 배포한다.
