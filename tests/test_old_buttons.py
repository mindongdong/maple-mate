"""없어진 옛 버튼 (#120) — 패널, 예전 소식, 등록 안내. 디스코드·넥슨·DB 는 가짜다.

옛 명령은 지웠지만(#124) 채널에 남은 버튼은 눌린다.
"""

from __future__ import annotations

import logging

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.old_buttons import NEW_IDS, NEW_IDS_IN_DM, NEW_IDS_UNINVITED
from maple_mate.compare import commands as compare
from maple_mate.compare import data, ids
from maple_mate.history.luck import Summary
from maple_mate.onboarding import start
from maple_mate.registration.realm import Realm
from maple_mate.scheduler import commands as scheduler
from maple_mate.settings import me

from .card_helpers import texts as drawn_texts
from .compare_helpers import custom_ids, files
from .test_onboarding_start import ME, Start
from .test_onboarding_start import account as account
from .test_settings_me import Press
from .test_settings_me import mine as mine

COMPARE = {
    "mm:panel:my-spec": "mm:compare:power:main",
    "mm:panel:random": "mm:compare:power:main",
    "mm:panel:exp": "mm:compare:level:main",
    "mm:panel:starforce": "mm:compare:luck:-",
    "mm:panel:potential": "mm:compare:luck:-",
    "mm:news:position:main": "mm:compare:level:main",
    "mm:news:position:challengers": "mm:compare:level:chal",
}
START = ["mm:news:join", "mm:register:nickname", "mm:register:key"]
SETTINGS = {  # 옛 버튼 → 그 칸에만 있는 버튼
    "mm:panel:manage": "mm:me:char:level",
    "mm:news:leave": "mm:me:join:leave",
    "mm:news:board": "mm:me:key",
    "mm:panel:homework": "mm:sch:open",
}


class Old(Start):
    """채널에 남은 공개 메시지의 버튼을 누른 가짜 Interaction."""

    def __init__(self, server, custom_id, user_id=ME, *, ephemeral=False, **kwargs):
        super().__init__(server, user_id, custom_id, ephemeral=ephemeral, **kwargs)
        self.response.defer = self._first("defer")


async def _press(server, custom_id: str, *args, **kwargs) -> Old:
    click = Old(server, custom_id, *args, **kwargs)
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


@pytest.fixture(autouse=True)
def history(monkeypatch):
    """강화 운의 이력은 가짜다."""

    async def summarize(deps, target, now):
        return Summary(target.discord_user_id * 5, 37, 18)

    monkeypatch.setattr(data, "summarize", summarize)


def _blue(message: dict) -> str:
    """지금 보고 있는 분야의 버튼."""
    buttons = message["view"].children
    [now] = [b.custom_id for b in buttons if b.style.name == "primary"]
    return now


# ── 표 ──────────────────────────────────────────────────────────────────────


def test_every_old_button_has_a_new_screen():
    assert NEW_IDS.keys() == {*COMPARE, *START, *SETTINGS}


def test_new_ids_are_buttons_of_today():
    assert {*NEW_IDS_UNINVITED.values()} == {scheduler.OPEN_ID}
    for new in {*NEW_IDS.values(), *NEW_IDS_IN_DM.values()}:
        screen, values = ids.split(new)
        if screen == "compare":
            assert ids.read_spot(values) is not None
            assert screen in compare._ROUTES
        else:
            known = {*start._STEPS, *me._STEPS, me.HOME_ID}
            assert new in known
        assert new not in NEW_IDS  # 옛 버튼으로 돌아가지 않는다


# ── 비교 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("custom_id", "now"), COMPARE.items())
async def test_old_results_open_the_comparison_for_me(
    server, monkeypatch, custom_id, now
):
    server.fill(3)
    for uid in (1, 2):
        server.join(uid, 5_000 * uid, 281.0 + uid, Realm.CHALLENGERS)
    drawn = drawn_texts(monkeypatch)
    click = await _press(server, custom_id, 2)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"] is True
    assert len(files(click.result)) == 1 and _blue(click.result) == now
    words = {word for word, *_ in drawn}
    assert ("챌린저스" in words) is now.endswith("chal")


async def test_whoever_posted_the_panel_does_not_replace_it(server):
    """`/패널` 을 올린 사람이 누르면 '연 사람' 이지만, 패널은 모두가 쓰는 메시지다."""
    server.fill(3)
    for custom_id in COMPARE:
        click = await _press(server, custom_id, 1, opened_by=1)
        assert click.steps == ["defer", "followup"]
        assert click.result["ephemeral"] is True and files(click.result)


async def test_the_screen_that_opened_works_like_a_new_one(server):
    server.fill(3)
    opened = await _press(server, "mm:panel:exp", 2)
    power = custom_ids(opened.result)["전투력"]
    again = await _press(server, power, 2, ephemeral=True)
    assert again.steps == ["defer", "edit"]


async def test_retry_opens_the_new_screen(server):
    server.fill(2)
    server.nexon.fail = {"o1": "OPENAPI00001", "o2": "OPENAPI00001"}
    click = await _press(server, "mm:panel:exp", 2)
    assert custom_ids(click.result) == {"다시 시도": "mm:retry:compare:level:-"}


@pytest.mark.parametrize("custom_id", COMPARE)
async def test_without_a_key_the_way_in_is_shown(server, custom_id, caplog):
    server.fill(3)
    with caplog.at_level(logging.WARNING):
        click = await _press(server, custom_id, 50)
    assert click.steps == ["send", "edit"] and click.log[0][1]["ephemeral"] is True
    assert click.result["embed"].description == texts.COMPARE_NO_KEY
    assert custom_ids(click.result) == {"시작하기": "mm:start:open"}
    assert caplog.records == []


# ── 시작하기 ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", START)
@pytest.mark.parametrize("opened_by", [None, ME])
async def test_old_ways_in_open_the_start(server, account, custom_id, opened_by):
    click = await _press(server, custom_id, opened_by=opened_by)
    assert click.steps == ["send"] and click.result["ephemeral"] is True
    assert click.result["embed"].title == texts.START_KEY_TITLE
    assert account.joined == [] and click.modals == []


async def test_the_registration_guide_in_my_message_turns_into_the_start(
    server, account
):
    click = await _press(server, "mm:register:key", ephemeral=True)
    assert click.steps == ["change"]


@pytest.mark.parametrize("custom_id", ["mm:register:nickname", "mm:register:key"])
async def test_the_registration_guide_in_dm_asks_for_the_key(
    server, account, custom_id
):
    """봇 DM 에서는 키 입력창을 바로 연다."""
    click = Old(server, custom_id)
    click.guild = click.guild_id = None
    click.context = discord.app_commands.AppCommandContext(dm_channel=True)
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    assert click.log == []
    assert [type(modal) for modal in click.modals] == [start.KeyModal]


# ── 내 설정 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("custom_id", "button"), SETTINGS.items())
async def test_old_settings_open_mine(mine, custom_id, button):
    mine.click = click = Press(custom_id, ephemeral=False)
    await MapleMateBot(deps=click.client.deps, dev_guild_id=None).on_interaction(click)
    first, *rest = click.log
    assert first[0] == "send" and first[1]["ephemeral"] is True
    assert {name for name, _ in rest} <= {"edit"}
    assert button in click.buttons.values()
    assert mine.calls == []  # 옛 `참여 취소` 는 바로 취소하지 않는다


# ── 봇이 없는 서버 (유저 설치) ──────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", NEW_IDS)
async def test_without_the_bot_in_the_server_the_scheduler_opens_in_dm(
    server, monkeypatch, custom_id
):
    """비교도 시작하기도 할 수 없는 곳이다. 키가 없으면 DM 의 시작 화면에서 등록한다."""
    opened = []

    async def handle_open(interaction, tab=None):
        opened.append((interaction.user.id, tab))

    monkeypatch.setattr(scheduler, "handle_open", handle_open)
    click = Old(server, custom_id)
    click.is_user_integration, click.is_guild_integration = (
        lambda: True,
        lambda: False,
    )
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    assert opened == [(ME, None)]
    assert click.log == [] and click.modals == []


async def test_unknown_old_buttons_end_quietly(server):
    click = await _press(server, "mm:panel:unknown")
    assert click.log == [] and click.modals == []
