"""채널의 일정 카드에 붙는 그림 (#415). 넥슨과 디스코드는 가짜이고 저장은 실제 Postgres 다."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta
from types import SimpleNamespace

import discord
import pytest
import sqlalchemy as sa

from maple_mate.bot import plan_card
from maple_mate.bot.cooldowns import TooSoon
from maple_mate.compare import data
from maple_mate.nexon.client import KST
from maple_mate.plan import broadcast, picture, post, rules, service
from maple_mate.plan.rules import BOSSES, What

from ..compare_helpers import FakeNexon
from ..plan_helpers import GUILD, Click, Server, make_bot
from .helpers import bot as with_db
from .test_accounts import CIPHER, add_characters, add_profile, join
from .test_plan_press import forget_presses

pytestmark = pytest.mark.db

ME, FRIEND, THIRD, STRANGER = 101, 102, 103, 104
SEREN = What(BOSSES["seren"], "hard")


class World:
    def __init__(self, sf, nexon, client) -> None:
        self.sf, self.nexon, self.server = sf, nexon, Server(ME, FRIEND, THIRD, 104)
        config = SimpleNamespace(card_motion=True)
        given = {"nexon": client, "cipher": CIPHER, "config": config}
        self.bot = make_bot(sf, self.server, **given)

    async def make(self, *people, what=SEREN) -> tuple[int, int]:
        day = datetime.now(KST).date() + timedelta(days=2)
        start = rules.start_at(day, 1290)
        made = await post.publish(self.bot, self.server.channel, what, start, people[0])
        plan = made.saved.plan
        for user in people[1:]:
            await self.press(user, f"mm:plan:join:{plan.id}", plan.message_id)
        return plan.id, plan.message_id

    async def press(self, user: int, custom_id: str, card: int) -> Click:
        click = Click(self.bot, self.server, user, custom_id, card=card)
        await self.bot.on_interaction(click)
        return click

    async def start(self, plan_id: int) -> None:
        """시각이 지나 1분 잡이 카드를 고친다."""
        async with self.sf() as session:
            await session.execute(
                sa.text("UPDATE plan SET start_at = now() - interval '1 minute'")
            )
            await session.commit()
        broadcast._begun.clear()
        await broadcast.run_plan_job(self.bot, self.bot.deps)


@pytest.fixture(autouse=True)
def fresh():
    forget_presses()
    data._values.clear()
    data._failed.clear()


@pytest.fixture
def drawn(monkeypatch) -> list[tuple]:
    """그린 카드마다 (제목, 사람들, 나머지 인자)."""
    calls, real = [], plan_card.render_plan

    def render(title, at, people, **kwargs):
        calls.append((title, people, kwargs))
        return real(title, at, people, **kwargs)

    monkeypatch.setattr(picture, "render_plan", render)
    return calls


@pytest.fixture
def run(user_db):
    """키를 넣고 참여한 사람은 ME 와 FRIEND, 키만 넣은 사람은 THIRD, 아무것도 안 한 사람은 STRANGER."""
    for user in (ME, FRIEND, THIRD):
        add_profile(user_db, user)
        add_characters(user_db, user, f"o{user}")
    join(user_db, (GUILD, ME), (GUILD, FRIEND))

    def go(work):
        async def wrapped(sf):
            nexon = FakeNexon()
            async with nexon.client() as client:
                return await work(World(sf, nexon, client))

        return with_db(user_db, wrapped)

    return go


def _lines(world: World, card: int) -> list[str]:
    return world.server.text(card).split("\n")


def test_everyone_stands_in_the_order_they_came(run, drawn):
    async def go(world):
        _, card = await world.make(ME, STRANGER, THIRD, FRIEND)
        file = world.server.picture(card)
        assert file.filename == "plan.webp"
        assert file.description.startswith("일정 카드. 하드 세렌 약속, ")
        # 이름 줄 없이 머리, 시각, 작은 글씨뿐이다
        head, at, foot = _lines(world, card)
        assert head == "**하드 세렌 약속 · 4/6명**" and foot.startswith("-# ")

    run(go)
    title, people, given = drawn[-1]
    assert (title, given["capacity"], given["started"]) == ("하드 세렌 약속", 6, False)
    # 참여하지 않았거나 키가 없으면 서버 별명뿐이고 캐릭터 이름도 나오지 않는다
    assert [(p.owner, p.name, p.image is not None) for p in people] == [
        (f"별명{ME}", f"닉o{ME}", True),
        (f"별명{STRANGER}", "", False),
        (f"별명{THIRD}", "", False),
        (f"별명{FRIEND}", f"닉o{FRIEND}", True),
    ]
    assert not any(p.walk for p in people)


def test_the_character_is_what_the_comparison_keeps(run):
    """40분 안에 받은 값이면 넥슨의 API 를 다시 부르지 않는다."""

    async def go(world):
        plan_id, card = await world.make(ME, FRIEND)
        calls = world.nexon.total
        await world.press(THIRD, f"mm:plan:join:{plan_id}", card)
        return calls, world.nexon.total

    assert run(go) == (2, 2)


def test_the_main_world_comes_first(run, drawn, user_db):
    add_characters(user_db, ME, "chal", world="챌린저스")
    run(lambda world: world.make(ME))
    assert [p.name for p in drawn[-1][1]] == [f"닉o{ME}"]


def test_everyone_walks_when_it_starts(run, drawn):
    async def go(world):
        plan_id, card = await world.make(ME, STRANGER)
        await world.start(plan_id)
        assert _lines(world, card)[0] == "**하드 세렌 약속이 시작했어요**"
        assert world.server.labels(card) == ["일정 추가"]
        assert world.server.picture(card)

    run(go)
    _, people, given = drawn[-1]
    assert given["started"] and given["motion"]
    assert [len(p.walk) for p in people] == [4, 0]


def test_a_cancelled_card_has_no_picture(run):
    async def go(world):
        plan_id, card = await world.make(ME)
        assert world.server.picture(card)
        await world.press(ME, f"mm:plan:leave:{plan_id}", card)
        return world.server.picture(card), _lines(world, card)[0]

    assert run(go) == (None, "**하드 세렌 약속이 취소됐어요**")


# ── 그림이 없을 때 ──────────────────────────────────────────────────────────


def _broken(*args, **kwargs):
    raise RuntimeError("boom")


async def _crowded(*args, **kwargs):
    raise TooSoon(5.0)


@pytest.mark.parametrize(
    ("where", "what"), [("render_plan", _broken), ("_draw", _crowded)]
)
def test_when_it_cannot_be_drawn_the_card_is_words(run, monkeypatch, where, what):
    async def go(world):
        plan_id, card = await world.make(ME)
        monkeypatch.setattr(picture, where, what)
        await world.press(FRIEND, f"mm:plan:join:{plan_id}", card)
        return world.server.picture(card), _lines(world, card)[2]

    # 앞의 그림은 남기지 않는다. 남기면 사람 수가 틀리다
    assert run(go) == (None, f"별명{ME} · 별명{FRIEND}")


def test_a_late_picture_is_words(run, monkeypatch):
    async def go(world):
        monkeypatch.setattr(picture, "LIMIT", 0.2)
        world.nexon.picture_latency = 5
        began = time.monotonic()
        _, card = await world.make(ME)
        return world.server.picture(card), time.monotonic() - began

    found, took = run(go)
    assert found is None and took < 2


def test_when_nexon_is_down_everyone_wears_a_hood(run, drawn):
    async def go(world):
        world.nexon.fail = dict.fromkeys((f"o{ME}", f"o{FRIEND}"), "OPENAPI00010")
        _, card = await world.make(ME, FRIEND)
        return world.server.picture(card) is not None

    assert run(go)
    assert [(p.name, p.image) for p in drawn[-1][1]] == [
        (f"닉o{ME}", None),
        (f"닉o{FRIEND}", None),
    ]


def test_without_the_permission_to_attach_it_is_words(run):
    """글은 올릴 수 있는 채널이다. 그림 때문에 통째로 막히지 않는다."""

    async def go(world):
        world.server.mate = discord.Permissions(view_channel=True, send_messages=True)
        plan_id, card = await world.make(ME, FRIEND)
        return world.server.picture(card), _lines(world, card)[2]

    assert run(go) == (None, f"별명{ME} · 별명{FRIEND}")


# ── 몰릴 때 ─────────────────────────────────────────────────────────────────


def test_many_at_once_are_drawn_together(run, drawn):
    """한꺼번에 눌러도 카드는 몇 번만 고치고, 마지막 모습이 맞다."""

    async def go(world):
        plan_id, card = await world.make(ME)
        edits, pictures = world.server.edits, len(drawn)
        join_id = f"mm:plan:join:{plan_id}"
        await asyncio.gather(
            *(world.press(u, join_id, card) for u in (FRIEND, THIRD, STRANGER))
        )
        assert _lines(world, card)[0] == "**하드 세렌 약속 · 4/6명**"
        assert len((await service.load(world.sf, plan_id)).people) == 4
        assert post.stale == set()
        return world.server.edits - edits, len(drawn) - pictures

    edits, pictures = run(go)
    assert edits == pictures < 3


def test_a_skipped_card_is_mended_by_the_job(run):
    """뒤에 기다리던 것이 카드를 고치지 않고 끝나도 1분 잡이 고친다."""

    async def go(world):
        plan_id, card = await world.make(ME)
        other, other_card = await world.make(FRIEND, what=What(title="길드"))
        await asyncio.gather(
            world.press(THIRD, f"mm:plan:join:{plan_id}", card),
            world.press(STRANGER, f"mm:plan:join:{plan_id}", other_card),
        )
        assert post.stale <= {plan_id}
        await broadcast.run_plan_job(world.bot, world.bot.deps)
        return post.stale, _lines(world, card)[0]

    assert run(go) == (set(), "**하드 세렌 약속 · 2/6명**")
