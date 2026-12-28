"""history_cache TTL 판정 순수함수 단위테스트 (handoff §6, design §5②).

오늘(KST)=5분 TTL. 과거 일자는 그 날이 끝나고 30분 뒤에 받은 것만 확정본이다.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from maple_mate.history.cache import KST, is_cache_fresh

# KST 기준 고정 '현재': 2026-06-04 14:30
NOW = datetime(2026, 6, 4, 14, 30, tzinfo=KST)
TODAY = NOW.date()
YESTERDAY = TODAY - timedelta(days=1)
TOMORROW = TODAY + timedelta(days=1)


def test_past_date_fetched_after_settled_is_fresh():
    # 6/3 기록을 6/4 00:30 이후에 받았으면 더 늘어나지 않는다 → 계속 유효.
    settled = datetime(2026, 6, 4, 0, 30, tzinfo=KST)
    assert is_cache_fresh(YESTERDAY, settled, NOW) is True
    assert is_cache_fresh(YESTERDAY, settled, NOW + timedelta(days=300)) is True


def test_past_date_fetched_during_that_day_is_stale():
    # 6/3 14:00 에 받은 6/3 기록에는 14시 이후 강화가 없다 → 다음 날 다시 받아야 한다.
    fetched = datetime(2026, 6, 3, 14, 0, tzinfo=KST)
    assert is_cache_fresh(YESTERDAY, fetched, NOW) is False


def test_past_date_fetched_before_settled_uses_ttl():
    # 자정 직후에는 전날 막판 기록이 아직 덜 들어왔을 수 있다 → 오늘처럼 5분 TTL.
    fetched = datetime(2026, 6, 4, 0, 10, tzinfo=KST)
    assert is_cache_fresh(YESTERDAY, fetched, fetched + timedelta(minutes=1)) is True
    assert is_cache_fresh(YESTERDAY, fetched, fetched + timedelta(minutes=10)) is False


def test_today_within_ttl_is_fresh():
    fetched = NOW - timedelta(minutes=1)
    assert is_cache_fresh(TODAY, fetched, NOW) is True


def test_today_past_ttl_is_stale():
    fetched = NOW - timedelta(minutes=10)
    assert is_cache_fresh(TODAY, fetched, NOW) is False


def test_today_exactly_at_ttl_boundary_is_stale():
    fetched = NOW - timedelta(minutes=5)
    assert is_cache_fresh(TODAY, fetched, NOW) is False


def test_future_date_not_fresh():
    assert is_cache_fresh(TOMORROW, NOW, NOW) is False


def test_today_judgment_uses_kst_not_utc():
    # UTC 로는 아직 6/3 23:30 이지만 KST 로는 6/4 08:30 → '오늘'은 6/4.
    from datetime import timezone

    now_utc = datetime(2026, 6, 3, 23, 30, tzinfo=timezone.utc)  # = 6/4 08:30 KST
    fetched = now_utc - timedelta(minutes=1)
    assert is_cache_fresh(datetime(2026, 6, 4).date(), fetched, now_utc) is True
