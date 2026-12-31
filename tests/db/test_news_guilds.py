"""두 서버에 속한 유저의 소식과 경험치 기록을 실제 Postgres 에서 (#130)."""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

import pytest

from maple_mate.leaderboard.broadcast import run_exp_snapshot_job
from maple_mate.news import daily
from maple_mate.news.broadcast import run_news_job

from ..news_helpers import CONFIG, news_in
from .helpers import bot, fetch, insert
from .test_accounts import add_characters, add_profile, join

pytestmark = pytest.mark.db

GUILD, OTHER_GUILD = 1, 2
ME, FRIEND, ONLY_HERE = 101, 102, 103


class Nexon:
    """부른 캐릭터를 센다. 그림 주소를 주지 않아 소식이 글로 나온다."""

    def __init__(self) -> None:
        self.rate = {"me": 10.0, "friend": 20.0, "here": 30.0}
        self.calls: Counter[str] = Counter()

    async def character_basic(self, ocid, date=None, *, fresh=False):
        self.calls[ocid] += 1
        return {
            "character_level": 288,
            "character_exp_rate": self.rate[ocid],
            "world_name": "스카니아",
        }


class Discord:
    """두 서버의 멤버는 같고 별명만 다르다."""

    def __init__(self) -> None:
        self.sent: dict[int, list[str]] = {GUILD: [], OTHER_GUILD: []}

    def get_guild(self, guild_id):
        def get_member(user):
            return SimpleNamespace(display_name=f"별명{guild_id}-{user}")

        return SimpleNamespace(id=guild_id, chunked=True, get_member=get_member)

    def get_channel(self, channel_id):
        async def send(**message):
            self.sent[channel_id] += ["\n".join(news) for news in news_in(message)]

        return SimpleNamespace(id=channel_id, send=send)


@pytest.fixture
def two_guilds(user_db):
    for user, ocid in ((ME, "me"), (FRIEND, "friend"), (ONLY_HERE, "here")):
        add_profile(user_db, user)
        add_characters(user_db, user, ocid, world="스카니아")
    join(
        user_db,
        *((guild, user) for guild in (GUILD, OTHER_GUILD) for user in (ME, FRIEND)),
        (GUILD, ONLY_HERE),
    )
    channels = [
        {"guild_id": guild, "channel_id": guild, "news_alert": True}
        for guild in (GUILD, OTHER_GUILD)
    ]
    insert(user_db, "channel_settings", channels)
    return user_db


def test_one_fetch_and_news_in_every_server_i_joined(two_guilds, monkeypatch):
    # 일일 소식은 test_news_daily.py 가 본다. 돌리는 시각에 따라 끼어들지 않게 한다.
    monkeypatch.setattr(daily, "due", lambda now, last: False)
    nexon, discord = Nexon(), Discord()

    def check():
        nexon.calls.clear()
        bot(
            two_guilds,
            lambda sf: run_news_job(
                discord,
                SimpleNamespace(
                    config=CONFIG, cipher=None, session_factory=sf, nexon=nexon
                ),
            ),
        )
        assert nexon.calls == {"me": 1, "friend": 1, "here": 1}

    check()
    assert discord.sent == {GUILD: [], OTHER_GUILD: []}  # 첫 확인은 조용하다
    assert fetch(
        two_guilds, "SELECT guild_id, ocid FROM news_state ORDER BY guild_id, ocid"
    ) == [
        (GUILD, "friend"),
        (GUILD, "here"),
        (GUILD, "me"),
        (OTHER_GUILD, "friend"),
        (OTHER_GUILD, "me"),
    ]
    nexon.rate["me"] = 25.0  # 두 서버 모두에서 친구를 앞지른다
    check()
    for guild, texts in discord.sent.items():
        [text] = texts
        other = OTHER_GUILD if guild == GUILD else GUILD
        assert f"별명{guild}-{ME}" in text and f"별명{other}-" not in text
    # 참여하지 않은 서버에는 그 서버의 멤버여도 나오지 않는다
    nexon.rate["here"] = 5.0
    check()
    nexon.rate["here"] = 90.0
    check()
    assert any(f"-{ONLY_HERE}" in text for text in discord.sent[GUILD])
    assert not any(f"-{ONLY_HERE}" in text for text in discord.sent[OTHER_GUILD])


def test_exp_is_recorded_once_no_matter_how_many_servers(two_guilds):
    nexon = Nexon()
    bot(
        two_guilds,
        lambda sf: run_exp_snapshot_job(
            None,
            SimpleNamespace(
                config=CONFIG, cipher=None, session_factory=sf, nexon=nexon
            ),
        ),
    )
    # 두 서버에 참여한 사람과 한 서버에만 참여한 사람의 조회 수가 같다
    assert nexon.calls["me"] == nexon.calls["friend"] == nexon.calls["here"] > 0
