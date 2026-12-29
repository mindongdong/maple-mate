"""스케줄러 숙제 카테고리 필터 — opt-out 4묶음 (ADR-0014). 순수.

8개 [필드 파생 카테고리](ADR-0013)를 사용자 어휘 **4묶음(일일·주간·보스·길드)** 으로 묶어
표시 필터를 건다. 기본은 전부 켜짐 — 제외집합이 비면 8필드 전부 표시(기존과 100% 동일).

- 끈 묶음은 유저에 한 값이고 화면(`/스케줄러`)과 알림에 함께 적용한다(ADR-0036 결정 10).
- 저장은 **EXCLUDED 집합** CSV(NULL/빈=제외 없음=전부 표시) — 하위·상위호환(`to_csv`/`from_csv`).
"""

from __future__ import annotations

# 사용자 어휘 4묶음(ADR-0014 결정 1). 8필드 파생 카테고리를 1:N 매핑한 사용자 묶음.
BUCKET_DAILY = "일일"  # 일일 퀘스트 + 일일 콘텐츠
BUCKET_WEEKLY = "주간"  # 주간 퀘스트 + 주간 콘텐츠
BUCKET_BOSS = "보스"  # 일간·주간·월간 보스 + 기타 cycle 폴백
BUCKET_GUILD = "길드"  # 길드 콘텐츠(점수제)

# 표시·직렬화 순서 고정(사용자 어휘 순).
ALL_BUCKETS: tuple[str, ...] = (BUCKET_DAILY, BUCKET_WEEKLY, BUCKET_BOSS, BUCKET_GUILD)


def to_csv(excluded: frozenset[str]) -> str | None:
    """제외집합 → CSV(빈 집합→None=제외 없음). ALL_BUCKETS 순서로 안정 직렬화. 순수."""
    ordered = [b for b in ALL_BUCKETS if b in excluded]
    return ",".join(ordered) if ordered else None


def from_csv(value: str | None) -> frozenset[str]:
    """CSV → 제외집합. None/빈=빈 집합, 미상 토큰은 무시(상위호환). 순수."""
    if not value:
        return frozenset()
    tokens = {t.strip() for t in value.split(",")}
    return frozenset(t for t in tokens if t in ALL_BUCKETS)


def is_all_excluded(excluded: frozenset[str]) -> bool:
    """4묶음 전부 제외(극단 가드 — 빈 출력 방지, ADR-0014 결정 5). 순수."""
    return all(b in excluded for b in ALL_BUCKETS)
