"""사용 지표 (#133) — 어떤 버튼이 어느 항목인지, 어디서 세는지, 세다가 실패해도 답은 그대로인지.

DB 는 가짜다. 저장하는 SQL 과 표의 열은 `tests/db/test_metrics.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from maple_mate.bot.core import MapleMateBot
from maple_mate.compare import commands
from maple_mate.compare.ids import gear_key
from maple_mate.metrics import service as metrics
from maple_mate.metrics.service import Item, follow_ratio, press_kind
from maple_mate.news import broadcast
from maple_mate.news.commands import message_view
from maple_mate.news.messages import Message
from maple_mate.onboarding import welcome

from .compare_helpers import Click, forget_limits
from .test_news_exceptions import CLOSED, PASSING, _Channel

ME, FRIEND = 1, 2
POWER = "mm:compare:power:main"

_compare = commands.handle_compare
_count = metrics.count  # 가짜로 바꾸기 전의 것


# ── 버튼 판정 ───────────────────────────────────────────────────────────────

COMPARE_BUTTONS = [
    POWER,
    "mm:compare:luck:-",
    "mm:rank:power:main:0",
    "mm:graph:main:30:0",
    "mm:pair:level:main:1.2",
    "mm:item:compare:power:main:2.1.3:weapon",
    "mm:info:compare:power:main:2.1.3:weapon",
    "mm:retry:compare:power:main",
    "mm:invite",
]
OTHER_BUTTONS = [
    "mm:start:open",
    "mm:start:join",
    "mm:server:news",
    "mm:sch:open",
    "mm:me:alert",
    "mm:panel:my-spec",
    "mm:register:key",
    "모르는 버튼",
    "",
]


@pytest.mark.parametrize("custom_id", COMPARE_BUTTONS)
def test_a_compare_button_counts_unless_it_is_my_own_card(custom_id):
    assert press_kind(custom_id, ME, FRIEND) is Item.FOLLOW_PRESS
    assert press_kind(custom_id, ME, ME) is None
    assert press_kind(custom_id, ME, None) is Item.NEWS_REACTION


def test_the_brag_card_is_not_a_compare_card():
    """자랑 카드는 버튼의 답이라 연 사람이 있다. 이어 누름이 아니라 `내 것과 비교` 로 센다."""
    for presser in (ME, FRIEND):
        assert press_kind("mm:gear:main:2:b:abcdef", presser, FRIEND) is Item.ITEM_NEWS
    assert press_kind("mm:gear:main:2:s22:abcdef", ME, None) is Item.NEWS_REACTION


@pytest.mark.parametrize("custom_id", OTHER_BUTTONS)
@pytest.mark.parametrize("opener", [ME, FRIEND, None])
def test_other_buttons_are_not_counted(custom_id, opener):
    assert press_kind(custom_id, ME, opener) is None


def test_buttons_of_the_news_and_not_of_the_welcome():
    def ids(view):
        return [item.custom_id for item in view.children if item.custom_id]

    news = ids(message_view(POWER, "mm:gear:main:2:s22:abcdef", "mm:graph:main:30:0"))
    assert [press_kind(i, ME, None, news) for i in news] == [Item.NEWS_REACTION] * 4
    old = "mm:news:position:main"
    assert press_kind(old, ME, None) is Item.NEWS_REACTION
    greeting = ids(welcome._message([])["view"])
    assert "mm:me:home" in greeting  # 소식과 같은 `내 설정` 이 있다
    assert {press_kind(i, ME, None, greeting) for i in greeting} == {None}
    assert press_kind("mm:me:home", ME, FRIEND, news) is None


# ── 누르기 ──────────────────────────────────────────────────────────────────


async def _press(server, user_id, custom_id=POWER, **kwargs) -> Click:
    forget_limits()
    click = Click(server, user_id, custom_id, **kwargs)
    click.message.components = []
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


async def test_one_card_is_followed_once_no_matter_how_often(server):
    server.fill(3)
    for user_id in (2, 2, 3):
        await _press(server, user_id, opened_by=1, message_id=70)
    assert server.counted == {"follow_press": 3, "followed_card": 1}
    await _press(server, 2, opened_by=1, message_id=71)
    assert server.counted == {"follow_press": 4, "followed_card": 2}


async def test_a_brag_card_does_not_move_the_ratio(server):
    """비교 카드 하나를 남이 한 번 눌렀다. 자랑 카드를 올리고 여럿이 눌러도 그 비율이다."""
    server.fill(3)
    await _compare(server.deps, Click(server, 1))
    await _press(server, 2, opened_by=1, message_id=70)
    before = follow_ratio(server.counted)
    await _press(server, 1, "mm:brag:main:hat", ephemeral=True)
    card = f"mm:gear:main:1:b:{gear_key('o1', '모자')}"
    for user_id in (1, 2, 3):
        await _press(server, user_id, card, opened_by=1, message_id=71)
    assert follow_ratio(server.counted) == before == 1.0
    assert (server.counted["brag"], server.counted["item_news"]) == (1, 3)
    assert server.counted["follow_press"] == server.counted["followed_card"] == 1


async def test_only_the_latest_cards_are_remembered(server, monkeypatch):
    monkeypatch.setattr(metrics, "_KEEP_CARDS", 2)
    server.fill(2)
    for message_id in (70, 71, 72):
        await _press(server, 2, opened_by=1, message_id=message_id)
    assert list(metrics._followed) == [71, 72]


@pytest.mark.parametrize(
    "mine",
    [{"opened_by": 1}, {"opened_by": 2, "ephemeral": True}, {"ephemeral": True}],
    ids=["내가 연 카드", "본인만 보는 답", "소식에서 연 답"],
)
async def test_my_own_screens_are_not_counted(server, mine):
    server.fill(2)
    await _press(server, 1, **mine)
    assert not server.counted


async def test_a_press_in_a_dm_is_not_counted(server):
    click = Click(server, 1, POWER)
    click.guild_id = None
    await metrics.pressed(server.deps, click, POWER)
    assert not server.counted


async def test_a_news_button_is_a_reaction(server):
    server.fill(2)
    await _press(server, 1)
    assert server.counted == {"news_reaction": 1}


@pytest.mark.parametrize(
    ("custom_id", "opened_by", "counted"),
    [
        ("mm:news:position:main", None, {"news_reaction": 1}),
        ("mm:panel:my-spec", 2, {}),
        ("mm:panel:my-spec", None, {}),
    ],
)
async def test_an_old_button_is_what_it_was(server, custom_id, opened_by, counted):
    """패널의 옛 버튼은 비교 화면을 열지만 비교 카드가 아니다."""
    server.fill(2)
    click = await _press(server, 1, custom_id, opened_by=opened_by)
    assert click.data["custom_id"].startswith("mm:compare:")
    assert server.counted == counted


# ── `/비교` 와 카드 ─────────────────────────────────────────────────────────


async def test_the_command_and_the_card_are_counted(server):
    server.fill(2)
    await _compare(server.deps, Click(server, 1))
    assert server.counted == {"compare": 1, "compare_card": 1}


async def test_an_answer_only_for_me_is_not_a_card(server):
    server.fill(2)
    await _compare(server.deps, Click(server, 99))  # 키가 없는 사람
    assert server.counted == {"compare": 1}
    for _ in range(4):  # 도배를 막아 넷째는 본인만 본다(#142)
        await _compare(server.deps, Click(server, 1))
    assert server.counted == {"compare": 5, "compare_card": 3}


async def test_a_right_click_card_is_a_card_and_not_the_command(server):
    server.fill(2)
    friend = SimpleNamespace(id=2, bot=False, display_name="별명2")
    await commands.handle_versus(server.deps, Click(server, 1), friend)
    assert server.counted == {"compare_card": 1}


async def test_counting_waits_until_everything_is_answered(server, monkeypatch):
    server.fill(2)
    click, seen = Click(server, 1), []

    async def count(sf, item, n=1):
        seen.append((item, click.steps))

    monkeypatch.setattr(metrics, "count", count)
    await _compare(server.deps, click)
    answered = ["send", "followup", "delete"]
    assert seen == [(Item.COMPARE_CARD, answered), (Item.COMPARE, answered)]


# ── 서버와 소식 ─────────────────────────────────────────────────────────────


@pytest.fixture
def counted(monkeypatch) -> Counter:
    counts: Counter[str] = Counter()

    async def count(sf, item, n=1):
        counts[item.value] += n

    monkeypatch.setattr(metrics, "count", count)
    return counts


async def test_joins_and_leaves(counted, monkeypatch):
    async def nothing(*args):
        pass

    async def left(*args):
        assert counted["guild_leave"] == 1  # 디스코드의 답을 기다리기 전에 센다

    monkeypatch.setattr("maple_mate.guilds.cleanup.joined", nothing)
    monkeypatch.setattr("maple_mate.guilds.cleanup.left", left)
    monkeypatch.setattr("maple_mate.onboarding.welcome.post", nothing)
    deps = SimpleNamespace(session_factory="DB")
    bot = MapleMateBot(deps=deps, dev_guild_id=None)
    await bot.on_guild_join(SimpleNamespace(id=1))
    await bot.on_guild_remove(SimpleNamespace(id=1))
    assert counted == {"guild_join": 1, "guild_leave": 1}


async def test_only_the_news_that_went_out_is_counted(counted, monkeypatch):
    async def stop_channel(*args):
        pass

    monkeypatch.setattr(broadcast.service, "stop_channel", stop_channel)
    places = {
        1: _Channel(1),
        2: _Channel(2, fail=PASSING["503"]),
        3: _Channel(3, fail=CLOSED["권한 없음"]),
        4: _Channel(4),
    }
    bot, deps = (
        SimpleNamespace(get_channel=places.get),
        SimpleNamespace(session_factory="DB"),
    )
    message = Message("소식")
    channels = [(9, id) for id in places]
    assert await broadcast._send(bot, deps, channels, [message]) == 2
    assert counted == {"news_sent": 2}
    counted.clear()
    assert await broadcast._send(bot, deps, [(9, 2)], [message]) == 0
    assert not counted


# ── 실패와 목록 ─────────────────────────────────────────────────────────────


def _broken_db():
    raise RuntimeError("비밀 주소")


async def test_a_broken_database_changes_no_answer(server, monkeypatch, caplog):
    monkeypatch.setattr(metrics, "count", _count)  # 진짜로 적다가 실패한다
    server.deps.session_factory = _broken_db
    server.fill(2)
    click = Click(server, 1)
    await _compare(server.deps, click)
    assert click.steps == ["send", "followup", "delete"]
    pressed = await _press(server, 2, opened_by=1)
    assert pressed.steps == ["send", "edit"]
    for item in ("compare", "compare_card", "follow_press"):
        assert f"사용 지표를 적지 못함 ({item}): RuntimeError" in caplog.text
    assert "비밀" not in caplog.text


async def test_trouble_with_the_daily_values_does_not_stop_the_job(caplog):
    bot = SimpleNamespace(guilds=[], is_ready=lambda: True)
    deps = SimpleNamespace(session_factory=_broken_db)
    await metrics.daily(bot, deps)
    await metrics.pressed(deps, SimpleNamespace(), POWER)  # 모르는 모양의 클릭
    assert "하루 지표를 세지 못함: RuntimeError" in caplog.text
    assert "비밀" not in caplog.text


@pytest.mark.parametrize("name", ["guild:123", "compare:1", "900000000000000101", ""])
async def test_a_name_outside_the_list_is_refused(name):
    """이름에 ID 를 섞어 넣을 수 없다."""
    for write in (metrics.count, metrics.put):
        with pytest.raises(ValueError):
            await write(_broken_db, name, 1)


def test_the_ratio():
    assert follow_ratio({}) is None
    assert follow_ratio({"compare_card": 0, "followed_card": 0}) is None
    assert follow_ratio({"compare_card": 40, "followed_card": 0}) == 0
    assert follow_ratio({"compare_card": 40, "followed_card": 9}) == 0.225
