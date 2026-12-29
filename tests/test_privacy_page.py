"""처리방침에 적힌 기간이 코드의 값과 같은지 (#149)."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from maple_mate.error_log.summary import RETENTION_DAYS as ERROR_DAYS
from maple_mate.guilds.service import CONFIRM_GAP
from maple_mate.history.service import HISTORY_CACHE_RETENTION_DAYS
from maple_mate.leaderboard.service import RETENTION_DAYS as EXP_DAYS
from maple_mate.notification.scheduler import OPS_SUMMARY_HOUR, OPS_SUMMARY_MINUTE

_DAILY = f"다음 날 {OPS_SUMMARY_HOUR:02}:{OPS_SUMMARY_MINUTE:02}까지"
_PAGE = Path(__file__).parents[1] / "site/content/privacy.mdx"


def _lines(title: str) -> list[str]:
    """title 로 시작하는 표의 줄과 문단. 저장하는 것과 보관 기간의 표에 같은 이름이 있다."""
    return [
        line
        for line in _PAGE.read_text().splitlines()
        if line.removeprefix("| ").startswith(title)
    ]


@pytest.mark.parametrize(
    ("title", "text"),
    [
        ("레벨과 경험치 기록 | ", f"{EXP_DAYS}일 뒤"),
        ("스타포스·잠재 조회 기록 | ", f"{HISTORY_CACHE_RETENTION_DAYS}일 뒤"),
        ("오류 기록(", f"{ERROR_DAYS}일 뒤"),
        ("메이트를 서버에서 내보내면", "그 서버의 채널 설정과 소식 참여 기록을 지워요"),
        ("메이트를 서버에서 내보내면", f"늦어도 {_DAILY}"),
        (
            "메이트를 서버에서 내보내면",
            f"오프라인이었으면 다시 연결된 {_DAILY}",
        ),
    ],
)
def test_the_page_tells_the_real_retention(title, text):
    assert any(text in line for line in _lines(title))


def test_the_second_check_fits_in_a_day():
    """켜질 때의 첫 확인과 다음 날의 확인 사이가 이보다 짧으면 지우는 날이 하루 밀린다."""
    assert CONFIRM_GAP < timedelta(hours=OPS_SUMMARY_HOUR)
