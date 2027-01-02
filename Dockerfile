# 공식 uv 이미지(Python 3.12, slim) — uv.lock 고정으로 재현 가능한 빌드. 새 uv 버전은 Dependabot 이 알린다.
FROM ghcr.io/astral-sh/uv:0.11.32-python3.12-trixie-slim@sha256:519357e414a4240af8b3ac657466c20f9d6041b5a3ce999d96fa9d576ef7fd29

WORKDIR /app

# 표 이미지 렌더링용 한글 폰트 — slim 이미지엔 폰트가 없어 폴백(한글 글리프 없음)으로 그려진다.
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends fonts-nanum \
    && rm -rf /var/lib/apt/lists/*

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1

# 1) 의존성만 먼저 설치 — 소스 변경이 의존성 레이어를 무효화하지 않도록 분리.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# 2) 앱 소스 + alembic 설정/마이그레이션.
COPY . .

# root 가 아닌 사용자로 돈다. /app 은 root 소유라 봇이 자기 코드를 바꾸지 못한다.
# 홈은 uv 캐시(~/.cache/uv)에 필요하다 — 없으면 uv run 이 뜨지 않는다.
RUN useradd --create-home mate
USER mate

# 설정이 잘못됐으면 DB 에 닿기 전에 멈춘다. 마이그레이션 뒤에 드러나면 옛 봇도 다시 켜질 때 뜨지 못한다.
# DB 에 붙을 때까지 최대 5분 기다리고(#266), 마이그레이션 적용 후 봇 기동(유료 preDeploy 회피, 단일 인스턴스라 동시성 충돌 없음).
# DATABASE_URL(postgresql://)은 코드/alembic 이 asyncpg 로 정규화한다.
# exec: sh 가 남으면 배포가 바뀔 때의 SIGTERM 을 봇에 넘기지 않는다.
CMD ["sh", "-c", "uv run --no-sync python -m maple_mate.config && uv run --no-sync python -m maple_mate.database.wait && uv run --no-sync alembic upgrade head && exec uv run --no-sync python -m maple_mate"]
