"""푸터 포맷 순수함수 단위테스트 (handoff §6, design §7).

날짜와 시각을 늘 함께 적는다. 시각을 모르는 지난 날짜만 'YYYY-MM-DD 기준'.
"""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from maple_mate.bot.embeds import (
    DATA_SOURCE,
    KST,
    append_source,
    format_footer,
    format_moment,
)

NOW = datetime(2026, 6, 4, 14, 30, tzinfo=KST)


def test_past_date_shows_iso_date():
    assert format_footer(date(2026, 6, 1), NOW) == "2026-06-01 기준"


def test_today_date_shows_the_time_too():
    assert format_footer(date(2026, 6, 4), NOW) == "2026-06-04 14:30 기준"


def test_today_datetime_uses_its_own_time():
    ref = datetime(2026, 6, 4, 9, 5, tzinfo=KST)
    assert format_footer(ref, NOW) == "2026-06-04 09:05 기준"


def test_past_datetime_shows_the_time_too():
    ref = datetime(2026, 6, 2, 23, 0, tzinfo=KST)
    assert format_footer(ref, NOW) == "2026-06-02 23:00 기준"


def test_datetime_is_shown_in_kst():
    # UTC 06-04 02:00 = KST 06-04 11:00
    ref = datetime(2026, 6, 4, 2, 0, tzinfo=timezone.utc)
    assert format_footer(ref, NOW) == "2026-06-04 11:00 기준"


@pytest.mark.parametrize(
    ("at", "shown"),
    [
        (datetime(2026, 12, 31, 20, 5, tzinfo=KST), "2026년 12월 31일 오후 8:05"),
        (datetime(2027, 1, 1, 0, 50, tzinfo=KST), "2027년 1월 1일 오전 12:50"),
        (datetime(2027, 1, 1, 12, 0, tzinfo=KST), "2027년 1월 1일 오후 12:00"),
        (
            datetime(2026, 12, 31, 23, 0, tzinfo=timezone.utc),
            "2027년 1월 1일 오전 8:00",
        ),
    ],
)
def test_news_time_reads_like_discord(at, shown):
    assert format_moment(at) == shown


# ── 출처표시(넥슨 약관 제6조④) ────────────────────────────────────────


def test_append_source_with_existing_footer():
    assert append_source("2026-06-08") == f"2026-06-08 · {DATA_SOURCE}"


def test_append_source_without_footer():
    assert append_source(None) == DATA_SOURCE
    assert append_source("") == DATA_SOURCE
