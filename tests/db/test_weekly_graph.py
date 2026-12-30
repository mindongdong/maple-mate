"""주간 경험치 그래프를 실제 Postgres 에서 (#269) — 끝낸 주를 적는 값과, 잡이 올리는 데까지."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.leaderboard import broadcast
from maple_mate.leaderboard import service as exp
from maple_mate.news import service
from maple_mate.nexon.client import KST

from ..news_helpers import news_in
from .helpers import bot, fetch, insert
from .test_accounts import add_characters, add_profile, join

pytestmark = pytest.mark.db

GUILD, OTHER_GUILD = 1, 2**63 - 1
MONDAY = datetime(2027, 1, 11, 10, tzinfo=KST)
WEEK, NEXT = date(2027, 1, 11), date(2027, 1, 18)


def marks(url: str) -> dict[str, str]:
    return dict(
        fetch(
            url,
            "SELECT category, last_identifier FROM notice_state"
            " WHERE category LIKE 'exp-graph:%'",
        )
    )


def end(url: str, week: date, guild: int = GUILD) -> bool:
    return bot(url, lambda sf: service.end_graph_week(sf, guild, week))


def switch(url: str, on: bool) -> tuple[bool, date | None]:
    async def go(sf):
        await service.set_graph(sf, GUILD, on)
        return await service.graph_state(sf, GUILD)

    return bot(url, go)


def test_a_week_ends_once_even_together(user_db):
    async def go(sf):
        return await asyncio.gather(
            *(service.end_graph_week(sf, OTHER_GUILD, WEEK) for _ in range(5))
        )

    assert sum(bot(user_db, go)) == 1
    assert marks(user_db) == {f"exp-graph:{OTHER_GUILD}": "2027-01-11"}
    assert not end(user_db, WEEK, OTHER_GUILD)
    assert end(user_db, WEEK) and end(user_db, NEXT)
    assert marks(user_db)[f"exp-graph:{GUILD}"] == "2027-01-18"


def test_off_and_on_keeps_the_week(user_db):
    key = f"exp-graph:{GUILD}"
    assert bot(user_db, lambda sf: service.graph_state(sf, GUILD)) == (True, None)
    assert switch(user_db, False) == (False, None) and marks(user_db)[key] == "off"
    assert switch(user_db, True) == (True, None)
    assert end(user_db, WEEK)
    for _ in range(2):
        assert switch(user_db, False) == (False, WEEK)
        assert marks(user_db)[key] == "off 2027-01-11"
    assert not end(user_db, NEXT)  # 꺼진 동안에도 주는 지나간다
    assert marks(user_db)[key] == "off 2027-01-18"
    for _ in range(2):
        assert switch(user_db, True) == (True, NEXT)
        assert marks(user_db)[key] == "2027-01-18"
    assert not end(user_db, NEXT)


def _at(monkeypatch, module, now: datetime) -> None:
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz)

    monkeypatch.setattr(module, "datetime", Clock)


@pytest.mark.parametrize(
    ("when", "done"),
    [(MONDAY - timedelta(hours=1), "2027-01-04"), (MONDAY, "2027-01-11")],
    ids=["월요일 9시", "월요일 10시"],
)
def test_a_channel_picked_mid_week_waits_for_monday(user_db, monkeypatch, when, done):
    key = f"exp-graph:{GUILD}"
    _at(monkeypatch, service, when)

    def pick(channel):
        bot(user_db, lambda sf: service.enable_channel(sf, GUILD, channel))

    pick(100)
    assert marks(user_db) == {key: done}
    # 이미 소식을 받던 서버가 채널만 바꾸면 그대로다
    _at(monkeypatch, service, when + timedelta(days=7))
    pick(200)
    assert marks(user_db) == {key: done}
    # 껐던 것은 채널을 다시 골라도 꺼져 있다
    switch(user_db, False)
    bot(user_db, lambda sf: service.disable_channel(sf, GUILD))
    pick(100)
    assert marks(user_db)[key].startswith("off ")


class Nexon:
    async def character_basic(self, ocid, date=None, *, fresh=False):
        level, day = {"a": 288, "b": 287, "c": 289}[ocid], date and int(date[-2:])
        return {"character_level": level, "character_exp_rate": f"{day or 11}.0"}


class Discord:
    def __init__(self) -> None:
        self.sent: dict[int, list[str]] = {}

    def get_guild(self, guild_id):
        def get_member(user):
            return SimpleNamespace(display_name=f"별명{user}")

        return SimpleNamespace(id=guild_id, chunked=True, get_member=get_member)

    def get_channel(self, channel_id):
        async def send(**message):
            [(title, _)] = news_in(message)
            self.sent.setdefault(channel_id, []).append(title)

        return SimpleNamespace(id=channel_id, send=send)


def test_the_job_posts_only_to_the_news_channel_and_keeps_the_news(
    user_db, monkeypatch
):
    """`exp_alert` 만 켜진 채널, 소식이 없는 서버, 참여하지 않은 사람."""
    drawn: list[str] = []
    entries = broadcast._entries

    async def spy(*args, **kwargs):
        found = await entries(*args, **kwargs)
        drawn.extend(entry.name for entry in found)
        return found

    monkeypatch.setattr(broadcast, "_entries", spy)
    for module in (broadcast, exp):
        _at(monkeypatch, module, MONDAY)
    for user, ocid in ((101, "a"), (102, "b"), (103, "c")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아")
    join(user_db, (GUILD, 101), (GUILD, 102), (2, 101), (2, 102), (3, 101), (3, 102))
    for guild, channel, news, old in (
        (GUILD, 100, True, False),
        (GUILD, 150, False, True),
        (2, 200, False, True),
        (3, 300, True, False),
    ):
        row = {"guild_id": guild, "channel_id": channel, "news_alert": news}
        insert(user_db, "channel_settings", [{**row, "exp_alert": old}])
    state = {"realm": "본서버", "ocid": "zz", "level": 280, "progress": 280.1}
    insert(user_db, "news_state", [{"guild_id": GUILD, **state}])
    bot(user_db, lambda sf: service.set_graph(sf, 3, False))

    discord = Discord()
    for _ in range(2):  # 봇이 다시 떠도 한 번이다
        bot(
            user_db,
            lambda sf: broadcast.run_exp_snapshot_job(
                discord,
                SimpleNamespace(
                    session_factory=sf,
                    nexon=Nexon(),
                    config=SimpleNamespace(card_motion=True),
                ),
            ),
        )
    assert discord.sent == {100: ["지난 7일 동안 친구들이 오른 모습이에요"]}
    assert drawn == ["별명101", "별명102"]
    assert marks(user_db) == {
        "exp-graph:1": "2027-01-11",
        "exp-graph:3": "off 2027-01-11",
    }
    assert fetch(user_db, "SELECT ocid FROM news_state") == [("zz",)]
