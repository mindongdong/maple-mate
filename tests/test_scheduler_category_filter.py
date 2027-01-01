"""category_filter 단위테스트 — 묶음·CSV·가드 (ADR-0014)."""

from __future__ import annotations

from maple_mate.scheduler import category_filter as cf

# ── 묶음 상수 ────────────────────────────────────────────────────────────────


def test_all_buckets_order_and_membership():
    assert cf.ALL_BUCKETS == (
        cf.BUCKET_DAILY,
        cf.BUCKET_WEEKLY,
        cf.BUCKET_BOSS,
        cf.BUCKET_GUILD,
    )
    assert cf.ALL_BUCKETS == ("일일", "주간", "보스", "길드")


# ── CSV 라운드트립 + 상위호환 ─────────────────────────────────────────────────


def test_to_csv_empty_is_none():
    assert cf.to_csv(frozenset()) is None


def test_to_csv_stable_order():
    assert cf.to_csv(frozenset({cf.BUCKET_GUILD, cf.BUCKET_DAILY})) == "일일,길드"


def test_from_csv_none_and_blank_empty():
    assert cf.from_csv(None) == frozenset()
    assert cf.from_csv("") == frozenset()
    assert cf.from_csv("  ") == frozenset()


def test_csv_roundtrip():
    excluded = frozenset({cf.BUCKET_BOSS, cf.BUCKET_GUILD})
    assert cf.from_csv(cf.to_csv(excluded)) == excluded


def test_from_csv_ignores_unknown_tokens():
    assert cf.from_csv("보스,미상,길드") == frozenset({cf.BUCKET_BOSS, cf.BUCKET_GUILD})


# ── 가드 ─────────────────────────────────────────────────────────────────


def test_is_all_excluded():
    assert cf.is_all_excluded(frozenset(cf.ALL_BUCKETS)) is True
    assert cf.is_all_excluded(frozenset({"일일", "주간", "보스"})) is False
    assert cf.is_all_excluded(frozenset()) is False
