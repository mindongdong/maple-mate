import sys
from collections.abc import Iterator
from datetime import datetime

import discord
import pytest

from maple_mate import switches
from maple_mate.bot import cooldowns
from maple_mate.character import commands as spec
from maple_mate.character import service as character
from maple_mate.leaderboard import service as leaderboard
from maple_mate.news import messages, newcomer
from maple_mate.nexon.client import KST
from maple_mate.onboarding import renewal_notice, start
from maple_mate.registration import realm
from maple_mate.scheduler import commands as scheduler

from .button_rows import problems
from .compare_helpers import server  # noqa: F401  /비교 테스트의 가짜 서버
from .permission_table import find


@pytest.fixture(autouse=True)
def listed_buttons(monkeypatch) -> Iterator[list[str]]:
    """봇이 만드는 버튼, 메뉴, 입력창의 custom_id 가 모두 권한 표에 있다(#141).

    id 를 어떻게 적거나 이어 붙였든, 어느 글에 달리든 만들 때 본다. 목록은 표에 없는 것이다.
    """
    unlisted: list[str] = []

    def watch(item: type) -> None:
        init = item.__init__

        def __init__(self, *args, **kwargs) -> None:
            init(self, *args, **kwargs)
            maker = sys._getframe(1).f_globals["__name__"]
            custom_id = kwargs.get("custom_id")
            if maker.startswith("maple_mate.") and custom_id is not None:
                if find(custom_id) is None:
                    unlisted.append(custom_id)

        monkeypatch.setattr(item, "__init__", __init__)

    for item in (discord.ui.Button, discord.ui.Modal, *_SELECTS):
        watch(item)
    yield unlisted
    assert unlisted == [], "tests/permission_table.py 에 줄을 더한다"


_SELECTS = [
    *(discord.ui.Select, discord.ui.ChannelSelect, discord.ui.UserSelect),
    *(discord.ui.RoleSelect, discord.ui.MentionableSelect),
]


@pytest.fixture(autouse=True)
def short_rows(monkeypatch) -> Iterator[list[tuple[str, discord.ui.View]]]:
    """봇이 만드는 화면의 버튼 줄이 모두 휴대폰에서 잘리지 않는 폭이고 두 줄 이하다(#404).

    버튼은 만든 뒤에 붙으므로 테스트가 끝날 때 센다. 목록은 (만든 곳, 화면)이다.
    """
    made: list[tuple[str, discord.ui.View]] = []
    init = discord.ui.View.__init__

    def __init__(self, *args, **kwargs) -> None:
        init(self, *args, **kwargs)
        maker = sys._getframe(1)
        module = maker.f_globals["__name__"]
        if module.startswith("maple_mate."):
            made.append((f"{module}.{maker.f_code.co_name}", self))

    monkeypatch.setattr(discord.ui.View, "__init__", __init__)
    yield made
    wide = {f"{where}: {what}" for where, view in made for what in problems(view)}
    assert wide == set(), "줄을 나누거나 버튼을 뺀다(tests/button_rows.py)"


@pytest.fixture(autouse=True)
def forget_presses():
    """앞 테스트가 누른 수를 잊는다. 가짜 클릭은 모두 같은 시각에 누른 것이라 그냥 두면 쌓인다."""
    shared = start._OPENS_IN_GUILD, start._SUBMITS_IN_GUILD, newcomer._ONCE_A_DAY
    mine = start._OPEN_COOLDOWN, start._SUBMITS_OF_ONE, cooldowns.DRAWS
    for cooldown in (*shared, *mine, *scheduler._OPEN_COOLDOWNS.values()):
        cooldown._buckets.clear()
    start._wrong.clear()
    for recent in (character._nothing, spec._partial, leaderboard._unfilled):
        recent.clear()


@pytest.fixture(autouse=True)
def all_switches_on():
    """기능 스위치는 메모리에 남는다. 테스트마다 모두 켠 채로 시작한다."""
    switches._off = {}


@pytest.fixture
def turn_off(monkeypatch):
    """부른 이름만 끈다. 이름 없이 부르면 모두 켠다."""

    def turn(*names: str) -> None:
        off = switches.Off(datetime.now(KST), "운영자만 보는 메모")
        monkeypatch.setattr(switches, "_off", dict.fromkeys(names, off))

    return turn


@pytest.fixture(autouse=True)
def forget_startup(monkeypatch):
    """앞 테스트가 `setup_hook` 으로 켠 첫날 안내를 끈다. 켜진 채면 소식 테스트가 안내까지 확인한다."""
    monkeypatch.setattr(renewal_notice, "_here", renewal_notice._Process())


@pytest.fixture(autouse=True)
def first_titles(monkeypatch):
    """소식의 제목을 늘 첫 문구로 고른다. 돌려 쓰는 것은 `test_news_messages.py` 가 본다."""
    for module in (messages, newcomer):
        monkeypatch.setattr(module, "pick_title", lambda guild, kind, titles: titles[0])


@pytest.fixture
def challengers_enabled(monkeypatch):
    """챌린저스 판정 스위치를 켠다 — 비활성(기본) 상태에서도 챌린저스 경로를 검증하기 위함."""
    monkeypatch.setattr(realm, "CHALLENGERS_ENABLED", True)
