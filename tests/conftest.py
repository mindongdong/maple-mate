import pytest

from maple_mate.onboarding import start
from maple_mate.registration import realm
from maple_mate.scheduler import commands as scheduler

from .compare_helpers import server  # noqa: F401  /비교 테스트의 가짜 서버


@pytest.fixture(autouse=True)
def forget_presses():
    """앞 테스트가 누른 수를 잊는다. 가짜 클릭은 모두 같은 시각에 누른 것이라 그냥 두면 쌓인다."""
    shared = start._OPENS_IN_GUILD, start._SUBMITS_IN_GUILD
    for cooldown in (*shared, *scheduler._OPEN_COOLDOWNS.values()):
        cooldown._buckets.clear()


@pytest.fixture
def challengers_enabled(monkeypatch):
    """챌린저스 판정 스위치를 켠다 — 비활성(기본) 상태에서도 챌린저스 경로를 검증하기 위함."""
    monkeypatch.setattr(realm, "CHALLENGERS_ENABLED", True)
