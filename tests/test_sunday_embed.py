"""썬데이 임베드 빌드 단위테스트 (순수 — 작업지시서 Q6). discord 발송은 안 함."""

from __future__ import annotations

import pytest

from maple_mate.bot.embeds import BRAND_COLOR, DATA_SOURCE
from maple_mate.notification.notice_service import NoticeItem
from maple_mate.notification.scheduler import (
    build_event_embeds,
    build_notice_embeds,
)
from maple_mate.notification.service import SundayEvent


def _event(
    thumbnail_url: str | None = "https://file.nexon.com/thumb.jpg",
    detail_image_url: str | None = "https://lwi.nexon.com/banner.png",
    url: str = "https://maplestory.nexon.com/News/Event/1",
) -> SundayEvent:
    return SundayEvent(
        title="썬데이 메이플 이벤트",
        url=url,
        thumbnail_url=thumbnail_url,
        period_text="2026-05-14 10:00 ~ 2026-05-17 23:59",
        detail_image_url=detail_image_url,
    )


def test_embed_has_hyperlinked_title_period_thumbnail_and_banner():
    [embed] = build_event_embeds([_event()])
    assert (
        embed.title == "🎉 썬데이 메이플 이벤트"
    )  # 마스코트(미동기화 = 대체, ADR-0029)
    assert (
        embed.url == "https://maplestory.nexon.com/News/Event/1"
    )  # 제목=클릭 하이퍼링크
    assert embed.description == "2026-05-14 10:00 ~ 2026-05-17 23:59"  # 기간
    assert embed.thumbnail.url == "https://file.nexon.com/thumb.jpg"  # 목록 작은 썸네일
    assert embed.image.url == "https://lwi.nexon.com/banner.png"  # 상세 본문 큰 배너
    assert embed.color == BRAND_COLOR
    assert embed.footer.text == DATA_SOURCE  # 넥슨 출처표시(제6조④)


def test_embed_omits_thumbnail_when_none():
    [embed] = build_event_embeds([_event(thumbnail_url=None)])
    assert embed.thumbnail.url is None


def test_embed_omits_banner_when_detail_image_none():
    [embed] = build_event_embeds([_event(detail_image_url=None)])
    assert embed.image.url is None


def test_embed_empty_url_becomes_none():
    event = SundayEvent(
        title="썬데이 메이플", url="", thumbnail_url=None, period_text="기간 미정"
    )
    [embed] = build_event_embeds([event])
    assert embed.url is None


def test_multi_match_builds_one_embed_each():
    embeds = build_event_embeds([_event(), _event(thumbnail_url=None)])
    assert len(embeds) == 2


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/News",
        "https://nexon.com.example.com/",
        "https://notnexon.com/",
        "https://maplestory.nexon.com@example.com/",
        "https://example.com\\@maplestory.nexon.com/",
        "https://maplestory.nexon.com /x",
        "javascript:alert(1)//maplestory.nexon.com",
        "//maplestory.nexon.com/x",
        "https://[",
        "https://xn--a.nexon.com/x",
        "",
        None,
        3,
    ],
)
def test_only_nexon_is_linked_and_shown(url):
    """링크와 그림은 넥슨의 주소만 쓴다. 아니면 제목과 기간만 보낸다."""
    event = _event(url=url, thumbnail_url=url, detail_image_url=url)
    [embed] = build_event_embeds([event])
    assert embed.url is None and embed.thumbnail.url is None and embed.image.url is None
    assert embed.title and embed.description
    [notice] = build_notice_embeds([NoticeItem(1, "점검", url, "오늘")])
    assert notice.url is None and notice.title


@pytest.mark.parametrize(
    "url", ["https://nexon.com/x", "http://maplestory.nexon.com/News/Notice/1?a=1"]
)
def test_every_nexon_address_is_linked(url):
    [embed] = build_event_embeds([_event(url=url)])
    assert embed.url == url
