"""봇 DM 에서 일정을 만들고 고치는 길 (#414). 봇 전체와 실제 Postgres 이고 디스코드는 가짜다."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.compare import limits
from maple_mate.nexon.client import KST
from maple_mate.plan import picture, places, post, rules, service
from maple_mate.plan.rules import ALONE, BOSSES, Draft, What
from maple_mate.scheduler import fetch as fetched
from maple_mate.scheduler import service as scheduler
from maple_mate.scheduler.category_filter import BUCKET_BOSS
from maple_mate.scheduler.service import CYCLE_WEEKLY, BossItem, Homework

from ..plan_helpers import CHANNEL, GUILD, NO_ACCESS, Click, Server, labels, make_bot
from .helpers import bot as with_db
from .helpers import fetch, insert
from .test_accounts import add_characters, add_profile
from .test_plan_press import forget_presses, no_picture

pytestmark = pytest.mark.db

ME, FRIEND, NO_KEY = 101, 102, 103
SEREN, RACE = What(BOSSES["seren"], "hard"), What(title="길드 플래그 레이스")
CAN, CANNOT = discord.Permissions.all(), discord.Permissions(view_channel=True)


class World:
    def __init__(self, sf) -> None:
        self.sf, self.server = sf, Server(ME, FRIEND, NO_KEY)
        self.bot = make_bot(sf, self.server)

    async def press(self, custom_id, *values, user=ME, **how) -> Click:
        click = Click(
            self.bot, self.server, user, custom_id, *values, **{"dm": True} | how
        )
        await self.bot.on_interaction(click)
        return click

    async def keep(self, user=ME, what=RACE, days=2) -> int:
        """나만 보는 일정의 번호."""
        made = await service.create(self.sf, what, _start(days), user, _now())
        return made.saved.plan.id

    async def post(self, *people, what=SEREN, days=2) -> int:
        """채널에 올린 일정의 번호. 만든 사람 뒤의 사람들이 들어간다."""
        channel = self.server.channel
        made = await post.publish(self.bot, channel, what, _start(days), people[0])
        plan = made.saved.plan
        for user in people[1:]:
            join = f"mm:plan:join:{plan.id}"
            await self.press(join, user=user, dm=False, card=plan.message_id)
        return plan.id


def _now() -> datetime:
    return datetime.now(KST)


def _start(days: int) -> datetime:
    return rules.start_at(_now().date() + timedelta(days=days), 1290)


def _code(what=SEREN, place=None, days=1) -> str:
    return Draft(what, _now().date() + timedelta(days=days), 1290, place).code


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    forget_presses()
    monkeypatch.setattr(picture, "draw", no_picture)


@pytest.fixture
def run(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, f"o{user}")
    return lambda work: with_db(user_db, lambda sf: work(World(sf)))


def _menu(click: Click, name: str) -> list[tuple[str, str | None, bool]]:
    """메뉴의 (글, 설명, 골라져 있는지)."""
    return [(o.label, o.description, o.default) for o in click.items[name].options]


def _picked(click: Click, name: str = "place") -> list[str]:
    return [label for label, _, default in _menu(click, name) if default]


# ── 만들기 ──────────────────────────────────────────────────────────────────


def test_from_the_scheduler_to_the_channel(run, user_db):
    async def go(world):
        seen = await world.press("mm:plan:new")
        assert seen.screens[-1]["attachments"] == []  # 스케줄러의 그림이 없어진다
        assert seen.buttons == ["스케줄러로"]
        seen = await world.press(seen.items["what"].custom_id, "seren")
        seen = await world.press(seen.items["level"].custom_id, "hard")
        # 처음 쓰는 사람에게는 골라져 있지 않다. 모르고 공개되지 않는다
        assert _menu(seen, "place") == [
            ("올리지 않고 나만 보기", None, False),
            ("단풍마을 · #보스-파티", None, False),
        ]
        day = f"{_now().date() + timedelta(days=1):%Y%m%d}"
        seen = await world.press(seen.items["day"].custom_id, day)
        seen = await world.press(seen.items["time"].custom_id, "1290")
        assert seen.items["make"].disabled and texts.PLAN_PICK_PLACE in seen.said
        seen = await world.press(seen.items["place"].custom_id, str(CHANNEL))
        assert _picked(seen) == ["단풍마을 · #보스-파티"]
        assert seen.buttons == ["매주 같은 때", "만들기", "처음으로"]
        assert not seen.items["make"].disabled and world.server.sent == []
        return await world.press(seen.items["make"].custom_id), world.server

    done, server = run(go)
    assert done.said == "하드 세렌 약속을 단풍마을 #보스-파티에 올렸어요"
    assert done.buttons == ["일정 카드 보기", "스케줄러로"]
    assert server.text(900).startswith("**하드 세렌 약속 · 1/6명**")
    assert fetch(user_db, "SELECT guild_id, channel_id, message_id FROM plan") == [
        (GUILD, CHANNEL, 900)
    ]
    assert fetch(user_db, "SELECT item, count FROM usage_metric") == [("plan_new", 1)]


def test_only_for_me(run, user_db):
    async def go(world):
        seen = await world.press("mm:plan:title", typed="이벤트 코인 쓰기")
        seen = await world.press(
            f"mm:plan:place:{_code(What(title='이벤트 코인 쓰기'))}", str(ALONE)
        )
        assert _picked(seen) == ["올리지 않고 나만 보기"]
        done = await world.press(seen.items["make"].custom_id)
        again = await world.press(seen.items["make"].custom_id)
        assert world.server.sent == [] and again.said == done.said
        return done

    done = run(go)
    assert done.said == "이벤트 코인 쓰기를 내 스케줄러에 넣었어요"
    assert done.buttons == ["스케줄러로"]
    rows = fetch(user_db, "SELECT guild_id, channel_id, message_id, title FROM plan")
    assert rows == [(None, None, None, "이벤트 코인 쓰기")]
    assert fetch(user_db, "SELECT count FROM usage_metric") == [(1,)]


def test_the_last_place_is_already_picked(run):
    async def go(world):
        await world.post(ME)
        seen = await world.press("mm:plan:level:seren", "hard")
        [_, mine] = _menu(seen, "place")
        # 남이 올린 곳은 내가 고른 곳이 아니다
        other = await world.press("mm:plan:level:seren", "hard", user=FRIEND)
        return mine, _picked(other)

    assert run(go) == (("단풍마을 · #보스-파티", "지난번에 올린 곳", True), [])


@pytest.mark.parametrize("chosen", ["1200000000000000999", "9" * 20, "x", "٣"])
def test_a_choice_that_is_not_in_the_menu_leaves_it_empty(run, chosen):
    """지난번에 올린 곳으로 바꾸지 않는다. 고른 적 없는 채널에 올라간다."""

    async def go(world):
        await world.post(ME)
        seen = await world.press(f"mm:plan:place:{_code(place=CHANNEL)}", chosen)
        said = [_picked(seen), seen.items["make"].disabled]
        # 날짜를 고쳐도 비어 있다
        day = f"{_now().date() + timedelta(days=3):%Y%m%d}"
        seen = await world.press(seen.items["day"].custom_id, day)
        return [*said, _picked(seen), texts.PLAN_PICK_PLACE in seen.said]

    assert run(go) == [[], True, [], True]


def test_a_channel_with_a_twenty_digit_id(run):
    async def go(world):
        number = world.server.channel.id = 2**64 - 1
        seen = await world.press(f"mm:plan:place:{_code()}", str(number))
        seen = await world.press(seen.items["time"].custom_id, "1320")
        return _picked(seen)

    assert run(go) == ["단풍마을 · #보스-파티"]


def test_after_one_for_me_no_channel_is_picked(run):
    """마지막에 나만 보는 일정을 만들었으면 모르고 채널에 올리지 않게 비워 둔다."""

    async def go(world):
        said = []
        for make in (world.post, world.keep, world.post):
            await make(ME, days=len(said) + 2)
            seen = await world.press("mm:plan:level:seren", "hard")
            said.append(_picked(seen))
        return said

    there = ["단풍마을 · #보스-파티"]
    assert run(go) == [there, [], there]


def test_a_weekly_plan_going_on_is_not_what_i_made_last(run):
    """나만 보는 일정을 만든 뒤에 봇이 이어 올린 매주 일정은 내가 고른 곳이 아니다."""

    async def go(world):
        where = {"guild_id": GUILD, "channel_id": CHANNEL, "weekly": True}
        made = await service.create(world.sf, SEREN, _start(2), ME, _now(), **where)
        await service.posted(world.sf, made.saved.plan.id, 900)
        await world.keep()
        new = await service.renew(world.sf, made.saved.plan.id, _start(3))
        await service.posted(world.sf, new.plan.id, 901)
        return _picked(await world.press("mm:plan:level:seren", "hard"))

    assert run(go) == []


def test_without_a_server_it_is_only_for_me(run, user_db):
    async def go(world):
        world.bot.guilds = []
        seen = await world.press("mm:plan:level:seren", "hard")
        assert "place" not in seen.items and texts.PLAN_NO_PLACE in seen.said
        day = f"{_now().date() + timedelta(days=1):%Y%m%d}"
        seen = await world.press(seen.items["day"].custom_id, day)
        seen = await world.press(seen.items["time"].custom_id, "1290")
        return (await world.press(seen.items["make"].custom_id)).said

    assert run(go) == "하드 세렌 약속을 내 스케줄러에 넣었어요"
    assert fetch(user_db, "SELECT guild_id FROM plan") == [(None,)]


# ── 올릴 곳 ─────────────────────────────────────────────────────────────────


def _close_to_me(server):
    server.may = CANNOT


def _close_to_mate(server):
    server.mate = CANNOT


def _hide(server):
    server.may = discord.Permissions(send_messages=True)


def _leave(server):
    del server.members[ME]


def _pending(server):
    server.members[ME].pending = True


def _outage(server):
    server.guild.unavailable = True


@pytest.mark.parametrize(
    "change", [_close_to_me, _close_to_mate, _hide, _leave, _pending, _outage]
)
def test_a_channel_i_or_mate_cannot_write_in(run, user_db, change):
    """메뉴에 나오지 않고, 고른 뒤에 바뀌었으면 올리지 않는다."""

    async def go(world):
        assert texts.PLAN_NO_PLACE not in (await world.press("mm:plan:new")).said
        change(world.server)
        first = await world.press("mm:plan:new")  # 고르기 전에 알린다
        assert "what" in first.items and texts.PLAN_NO_PLACE in first.said
        menu = await world.press("mm:plan:level:seren", "hard")
        made = await world.press(f"mm:plan:make:{_code(place=CHANNEL)}")
        assert world.server.sent == []
        return "place" in menu.items, "make" in made.items

    assert run(go) == (False, True)
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


@pytest.mark.parametrize("place", [None, 999, 10**18])
def test_a_place_that_was_not_offered(run, user_db, place):
    async def go(world):
        seen = await world.press(f"mm:plan:make:{_code(place=place)}")
        assert seen.items["make"].disabled and world.server.sent == []
        return seen.said

    assert texts.PLAN_PLACE_CLOSED in run(go)
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_discord_says_no(run, user_db):
    async def go(world):
        await world.post(ME)
        world.server.fails["send"] = NO_ACCESS
        seen = await world.press(f"mm:plan:make:{_code(place=CHANNEL)}")
        return seen.said, _picked(seen)

    said, picked = run(go)
    assert (
        texts.PLAN_PLACE_CLOSED in said and picked == []
    )  # 막힌 곳을 또 고르지 않는다
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(1,)]


def test_the_channel_counts_presses_from_both_sides(run):
    """봇 DM 에서 올린 것도 그 채널에 올린 것이다."""

    async def go(world):
        said = []
        for days in range(1, 5):
            code = _code(place=CHANNEL, days=days)
            seen = await world.press(f"mm:plan:make:{code}", dm=days % 2 == 0)
            said.append("잠시 뒤에" in seen.said)
        return said, "place" in seen.items

    assert run(go) == ([False, False, False, True], True)


def _channel(number: int, guild, name="채널", kind=discord.ChannelType.text):
    everything = lambda who: CAN  # noqa: E731
    return SimpleNamespace(
        id=number, name=name, type=kind, guild=guild, permissions_for=everything
    )


def _guild(number: int, count: int) -> SimpleNamespace:
    """채널이 count 개인 서버. 음성 채널도 하나 있다."""
    people = {ME: SimpleNamespace(id=ME, pending=False)}
    guild = SimpleNamespace(id=number, name=f"서버{number}", unavailable=False)
    guild.me, guild.get_member = SimpleNamespace(id=900), people.get
    made = [_channel(number * 100 + i, guild) for i in range(count)]
    voice = _channel(number * 100 + 99, guild, kind=discord.ChannelType.voice)
    guild.by_category = lambda: [(None, [voice]), ("모험", made)]
    return guild


def test_the_order_of_the_channels(run, user_db):
    """내가 지난번에 올린 곳과 그 서버가 맨 앞이고, 서버마다 최근에 올라간 곳, 소식 채널, 서버의 순서다."""
    row = {"kind": "other", "title": "가", "capacity": None, "message_id": 1}
    later = {"start_at": _now() + timedelta(days=1)}
    made = [(2, 202, FRIEND, 3), (3, 301, ME, 2), (3, 303, FRIEND, 1), (9, 901, ME, 0)]
    rows = [
        row
        | later
        | {"guild_id": g, "channel_id": c, "creator_id": who}
        | {"created_at": _now() - timedelta(minutes=ago)}
        for g, c, who, ago in made
    ]
    insert(user_db, "plan", rows)
    news = {"news_alert": True, "notice_alert": False, "sunday_alert": False}
    insert(user_db, "channel_settings", [{"guild_id": 3, "channel_id": 302, **news}])

    async def go(world):
        world.bot.guilds = [_guild(1, 2), _guild(2, 3), _guild(3, 5)]
        shown, last = await places.choose(world.bot.deps, world.bot, ME)
        return [channel.id for channel in shown], last

    # 마지막에 올린 9번 서버에는 이제 봇이 없다
    assert run(go) == (
        [301, 303, 302, 300, 304, 202, 200, 201, 100, 101],
        301,
    )


@pytest.mark.parametrize(
    ("counts", "shown"), [((60,), [24]), ((60, 3), [21, 3]), ((60, 60, 60), [8, 8, 8])]
)
def test_many_channels_are_shared_evenly(run, counts, shown):
    async def go(world):
        world.bot.guilds = [_guild(n, c) for n, c in enumerate(counts, 1)]
        found, _ = await places.choose(world.bot.deps, world.bot, ME)
        menu = await world.press("mm:plan:level:seren", "hard")
        assert len(menu.items["place"].options) == 25
        return [sum(c.guild is g for c in found) for g in world.bot.guilds]

    assert run(go) == shown


# ── 고치기와 지우기 ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("dm", [True, False])
def test_the_menu_has_what_i_can_change(run, dm):
    """어디에서 열든 내가 맡은 일정만. 남이 올린 일정은 들어가 있어도 나오지 않는다."""

    async def go(world):
        await world.keep()
        await world.post(ME, days=3)
        await world.post(FRIEND, ME, days=4)
        await world.keep(FRIEND)
        mine = await world.press("mm:plan:new", dm=dm)
        none = await world.press("mm:plan:new", dm=dm, user=NO_KEY)
        return mine, "pick" in none.items

    mine, none = run(go)
    first, second = (label for label, _, _ in _menu(mine, "pick"))
    assert first.endswith("오후 9:30 길드 플래그 레이스 · 나만")
    assert second.endswith("오후 9:30 하드 세렌 · 1/6명")
    assert mine.items["pick"].placeholder == "고치거나 지울 일정 고르기" and not none
    assert mine.said.count("\n") == 2  # 위에는 가까운 둘만


@pytest.mark.parametrize("dm", [True, False])
def test_my_own_plan_is_changed_and_deleted(run, user_db, dm):
    async def go(world):
        plan_id = await world.keep()
        seen = await world.press("mm:plan:pick", str(plan_id), dm=dm)
        end = "스케줄러로" if dm else "닫기"
        assert seen.buttons == ["시각 바꾸기", "일정 취소", end]
        assert "더 바꿀 수" not in seen.said  # 부를 사람이 없어 몇 번이든 바꾼다
        for minute in (1260, 1290, 1320, 1350):
            seen = await world.press(f"mm:plan:manage:{plan_id}", dm=dm)
            seen = await world.press(seen.items["mtime"].custom_id, str(minute), dm=dm)
            seen = await world.press(seen.items["move"].custom_id, dm=dm)
            assert (seen.said, seen.buttons) == (texts.PLAN_MOVE_DONE, [end])
        start = (await service.load(world.sf, plan_id)).plan.start_at
        assert rules.split(start)[1] == 1350
        seen = await world.press(f"mm:plan:cancel:{plan_id}", dm=dm)
        assert seen.said == "길드 플래그 레이스를 취소할까요?"
        seen = await world.press(seen.items["drop"].custom_id, dm=dm)
        assert (seen.said, seen.buttons) == (texts.PLAN_CANCEL_DONE, [end])
        return world.server.sent

    assert run(go) == []
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


def test_a_plan_in_a_channel_is_changed_from_the_dm(run):
    """채널의 카드가 바뀌고 들어온 사람만 그 채널에서 불린다."""

    async def go(world):
        plan_id = await world.post(ME, FRIEND)
        seen = await world.press("mm:plan:pick", str(plan_id))
        assert "3번 더" in seen.said
        seen = await world.press(seen.items["mtime"].custom_id, "1320")
        await world.press(seen.items["move"].custom_id)
        called = world.server.sent[-1]["mentions"]["users"]
        seen = await world.press(f"mm:plan:cancel:{plan_id}")
        assert texts.PLAN_CANCEL_GUIDE in seen.said
        await world.press(seen.items["drop"].custom_id)
        return (
            called,
            world.server.sent[-1]["mentions"]["users"],
            world.server.text(900),
        )

    moved, cancelled, card = run(go)
    assert moved == cancelled == [FRIEND] and "취소됐어요" in card


# ── 나만 보는 일정과 남 ─────────────────────────────────────────────────────

_TOUCHES = ["pick", "manage", "cancel", "drop", "move", "mday", "mtime"]


@pytest.mark.parametrize("dm", [True, False])
@pytest.mark.parametrize("step", [*_TOUCHES, "join", "leave"])
def test_nobody_else_sees_or_touches_it(run, user_db, step, dm):
    """번호를 지어내 눌러도, 서버 관리 권한자여도 있다는 것조차 알 수 없다."""

    async def go(world):
        plan_id = await world.keep()
        value = f":{plan_id}:20270105:1290" if step[0] == "m" else f":{plan_id}"
        custom_id = f"mm:plan:{step}{value}"
        if step == "manage":
            custom_id = f"mm:plan:manage:{plan_id}"
        if step == "pick":
            custom_id = "mm:plan:pick"
        how = {"card": 77} if step in ("join", "leave") and not dm else {}
        seen = await world.press(
            custom_id, str(plan_id), user=FRIEND, dm=dm, manager=True, **how
        )
        assert (await service.load(world.sf, plan_id)).people == (ME,)
        assert await service.upcoming(world.sf, FRIEND, _now()) == []
        return seen.said

    said = run(go)
    assert said == ("" if dm and step in ("join", "leave") else texts.PLAN_GONE)
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(1,)]


def test_a_plan_of_another_server_is_not_told(run):
    """다른 서버의 관리 권한자에게는 없는 일정이다."""

    async def go(world):
        plan_id = await world.post(FRIEND)
        world.server.guild.id = 2
        here = await world.press(
            f"mm:plan:manage:{plan_id}", dm=False, manager=True, user=NO_KEY
        )
        dm = await world.press(f"mm:plan:manage:{plan_id}", manager=True)
        return here.said, dm.said

    assert run(go) == (texts.PLAN_GONE, texts.PLAN_GONE)


# ── 키와 장소 ───────────────────────────────────────────────────────────────


def test_without_a_key_it_starts_over(run, user_db):
    """키를 지운 뒤에도 앞의 메시지에 버튼이 남아 있다."""

    async def go(world):
        opened = await world.press("mm:plan:new", user=NO_KEY)
        made = await world.press(f"mm:plan:make:{_code(place=ALONE)}", user=NO_KEY)
        return opened, made

    for seen in run(go):
        assert labels(seen.screens[-1]["view"])[0] == texts.KEY_REGISTER
    assert fetch(user_db, "SELECT count(*) FROM plan") == [(0,)]


@pytest.mark.parametrize(
    "custom_id",
    ["mm:plan:new", "mm:plan:what", f"mm:plan:make:{_code(place=CHANNEL)}"],
)
def test_a_group_dm_is_not_mine_alone(run, custom_id):
    async def go(world):
        seen = await world.press(custom_id, "seren", dm=False, group_dm=True)
        return seen.screens, world.server.sent

    assert run(go) == ([], [])


def test_the_place_menu_is_only_in_the_dm(run):
    async def go(world):
        code = _code(place=CHANNEL)
        return (await world.press(f"mm:plan:place:{code}", "0", dm=False)).screens

    assert run(go) == []


def test_posting_limits_are_told(run):
    async def go(world):
        said = []
        for days in range(1, 5):
            for cooldown in limits._POSTS:
                cooldown._buckets.clear()
            code = _code(place=CHANNEL, days=days)
            said.append((await world.press(f"mm:plan:make:{code}")).said)
        for days in range(1, 8):
            await world.keep(days=days)
        code = _code(place=ALONE, days=12)
        said.append((await world.press(f"mm:plan:make:{code}")).said)
        return said

    *_, here, mine = run(go)
    assert here == "한 서버에는 다가오는 일정을 3개까지 올릴 수 있어요"
    assert mine == "다가오는 일정은 한 사람이 10개까지 만들 수 있어요"


# ── 넥슨 스케줄러에 남은 보스 (#415) ────────────────────────────────────────


def _kept(*bosses: tuple[str, str], name="별사탕", days=0) -> dict:
    """홈이 받아 둔 값 하나. bosses = (이름, 난이도)."""
    items = [BossItem(boss, level, False, CYCLE_WEEKLY) for boss, level in bosses]
    homework = Homework(name, "스카니아", 285, [], [], items, 0, 12)
    at = _now() + timedelta(days=days)
    return {f"o{name}": fetched.Fetched(f"o{name}", homework, None, at)}


@pytest.fixture
def kept(monkeypatch) -> dict:
    """유저 → 받아 둔 값. 봇에 넥슨이 없어 새로 부르면 실패한다."""
    values: dict = {}
    monkeypatch.setattr(fetched, "_today", values)
    return values


def test_a_boss_i_have_left_goes_straight_to_the_time(run, kept):
    kept[ME] = _kept(("선택받은 세렌", "hard"))

    async def go(world):
        seen = await world.press("mm:plan:new")
        option = seen.items["what"].options[1]
        picked = await world.press("mm:plan:what", option.value)
        other = await world.press("mm:plan:new", user=FRIEND)
        here = await world.press("mm:plan:new", dm=False)
        counts = [len(s.items["what"].options) for s in (seen, other, here)]
        return (option.label, option.description), picked, counts

    option, picked, counts = run(go)
    assert option == ("하드 세렌", "별사탕이 이번 주에 남겼어요")
    assert picked.said.startswith("**하드 세렌 약속**") and "day" in picked.items
    assert counts == [23, 22, 22]  # 남에게도, 서버에서도 나오지 않는다


def test_the_bosses_stay_while_i_pick_a_level(run, kept):
    kept[ME] = _kept(("루시드", "hard")) | _kept(("루시드", "easy"), name="단풍잎")

    async def go(world):
        seen = await world.press("mm:plan:what", "lucid")
        return seen.items["what"].options[1], "level" in seen.items

    option, level = run(go)
    assert (option.value, option.default, level) == ("lucid", True, True)


def test_values_of_yesterday_and_hidden_bosses_are_not_used(run, kept):
    kept[ME] = _kept(("세렌", "hard"), days=-1)
    kept[FRIEND] = _kept(("세렌", "hard"))

    async def go(world):
        await scheduler.set_subscription(
            world.sf,
            discord_user_id=FRIEND,
            hour=21,
            excluded=frozenset({BUCKET_BOSS}),
        )
        seen = [await world.press("mm:plan:new", user=u) for u in (ME, FRIEND)]
        return [len(s.items["what"].options) for s in seen]

    assert run(go) == [22, 22]
