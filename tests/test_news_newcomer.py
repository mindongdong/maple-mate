"""새 친구 환영 (#175, #301) — 처음 참여할 때 새 친구 카드, 둘이 되면 첫 비교 카드. 디스코드·넥슨·DB 는 가짜다.

한 번만 적는 SQL 은 `tests/db/test_news_newcomer.py` 가 실제 Postgres 에서 본다.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import podium_card
from maple_mate.compare.fields import power
from maple_mate.news import newcomer, service
from maple_mate.onboarding import start
from maple_mate.registration.realm import Realm

from .compare_helpers import CHANNEL_ID, GUILD_ID, custom_ids
from .news_helpers import news_in
from .test_onboarding_start import ME, Start, _submit, _text, account  # noqa: F401

LINE, PAIR = "반가워요!", "반가워요! 이제 둘이 비교할 수 있어요"


class News:
    """소식 채널과 환영 기록."""

    def __init__(self, server, monkeypatch) -> None:
        self.server = server
        self.channels = [(GUILD_ID, CHANNEL_ID)]
        self.welcomed: set[tuple[int, int]] = set()
        self.first_pairs: set[int] = set()
        self.sent: list[dict] = []
        self.broken = False

        async def enabled_channels(sf, guild_id=None):
            return self.channels

        async def welcome(sf, guild_id, user_id):
            new = (guild_id, user_id) not in self.welcomed
            self.welcomed.add((guild_id, user_id))
            return new

        async def mark_first_pair(sf, guild_id):
            new = guild_id not in self.first_pairs
            self.first_pairs.add(guild_id)
            return new

        monkeypatch.setattr(service, "enabled_channels", enabled_channels)
        monkeypatch.setattr(service, "welcome", welcome)
        monkeypatch.setattr(service, "mark_first_pair", mark_first_pair)

    def get_channel(self, channel_id):
        async def send(**kwargs):
            if self.broken:
                raise discord.ClientException("막힘")
            self.sent.append(kwargs)

        return SimpleNamespace(id=channel_id, send=send)

    async def join(self, user_id=ME, name="민지") -> Start:
        """참여하기를 누른다."""
        click = Start(self.server, user_id, start.JOIN_ID)
        click.user.display_name = name
        click.client.get_channel = self.get_channel
        await start.handle_component(click)
        return click

    @property
    def lines(self) -> list[tuple[str, str, int]]:
        """(제목, 글, 그림 수)."""
        return [(*news, len(m["files"])) for m in self.sent for news in news_in(m)]


@pytest.fixture
def news(server, account, monkeypatch):  # noqa: F811
    server.has_key.add(ME)
    return News(server, monkeypatch)


def _leave(server, user_id) -> None:
    for targets in server.targets.values():
        targets[:] = [t for t in targets if t.discord_user_id != user_id]


def _is_comparison(click) -> bool:
    return custom_ids(click.result).keys() >= {"전투력", "레벨"}


def _files(message) -> list[str]:
    return [file.filename for file in message["files"]]


@pytest.fixture
def cards(monkeypatch) -> list[tuple]:
    """그린 새 친구 카드의 (별명, 캐릭터, 레벨, 표시)."""
    drawn = []
    render = newcomer.render_newcomer

    def spy(name, character, level, **kwargs):
        drawn.append((name, character, level, kwargs["badge"]))
        return render(name, character, level, **kwargs)

    monkeypatch.setattr(newcomer, "render_newcomer", spy)
    return drawn


# ── 환영 글과 새 친구 카드 ──────────────────────────────────────────────────


@pytest.mark.parametrize("friends", [0, 2, 9])
async def test_a_newcomer_is_welcomed_with_their_card(server, news, cards, friends):
    for uid in range(20, 20 + friends):
        server.join(uid, 1_000_000)
    await news.join()
    assert news.lines == [("민지 님이 참여했어요", LINE, 1)]
    [message] = news.sent
    assert _files(message) == ["newcomer.gif"]
    assert custom_ids(message) == {
        "비교하기": "mm:compare:power:-",
        "내 설정": "mm:me:home",
    }
    first, second, last = message["content"].split("\n")
    assert (first, second) == ("**민지 님이 참여했어요**", LINE)
    assert re.fullmatch(r"-# <t:\d+:R> 기준 · NEXON Open API", last)  # 레벨의 시각
    assert "embeds" not in message and message["silent"] is False
    assert cards == [("민지", f"캐릭{ME}", 280, None)]


async def test_the_card_uses_what_my_screen_already_got(server, news, monkeypatch):
    calls = []
    greet = newcomer._own_card

    async def spy(*args):
        before = server.nexon.total
        card = await greet(*args)
        calls.append(server.nexon.total - before)
        return card

    monkeypatch.setattr(newcomer, "_own_card", spy)
    await news.join()
    assert calls == [0]


@pytest.mark.parametrize("both", [True, False])
async def test_the_main_world_comes_before_challengers(
    server, news, cards, monkeypatch, both
):
    join = start.join

    async def joined(*args, **kwargs):
        await join(*args, **kwargs)
        if not both:
            _leave(server, ME)
        server.join(ME, 1, 287.5, world=Realm.CHALLENGERS)

    monkeypatch.setattr(start, "join", joined)
    await news.join()
    [(_, _, level, badge)] = cards
    assert (level, badge) == ((280, None) if both else (287, "챌린저스"))


async def test_a_still_picture_without_motion(server, news):
    server.deps.config.card_motion = False
    await news.join()
    assert _files(news.sent[0]) == ["newcomer.png"]


async def _no_character(server, monkeypatch):
    async def nobody(*args):
        return {world: [] for world in Realm}

    monkeypatch.setattr(newcomer.data, "participants", nobody)


async def _no_level(server, monkeypatch):
    server.nexon.fail[f"o{ME}"] = "OPENAPI00001"


async def _no_picture(server, monkeypatch):
    async def nothing(*args):
        return None

    monkeypatch.setattr(newcomer, "pose_image", nothing)


async def _too_slow(server, monkeypatch):
    async def forever(*args):
        await asyncio.sleep(60)

    monkeypatch.setattr(newcomer, "walk_frames", forever)
    monkeypatch.setattr(newcomer, "_CARD_LIMIT", 0.05)


async def _not_drawn(server, monkeypatch):
    monkeypatch.setattr(newcomer, "render_newcomer", None)


@pytest.mark.parametrize(
    "trouble", [_no_character, _no_level, _no_picture, _too_slow, _not_drawn]
)
async def test_without_the_card_there_are_still_words(
    server, news, monkeypatch, trouble
):
    await trouble(server, monkeypatch)
    await news.join()
    assert news.lines == [("민지 님이 참여했어요", LINE, 0)]
    # 넥슨의 값이 없어 기준 줄도 없다
    assert news.sent[0]["content"] == f"**민지 님이 참여했어요**\n{LINE}"


async def test_the_name_is_only_letters(server, news):
    await news.join(name="@everyone **<@1>**")
    [message] = news.sent
    title = message["content"].split("\n")[0]
    assert "@everyone" not in title and r"\*\*\<@" in title
    allowed = message["allowed_mentions"]
    assert (allowed.everyone, allowed.users, allowed.roles) == (False, False, False)


# ── 첫 비교 카드 ────────────────────────────────────────────────────────────


async def test_the_second_person_brings_the_first_card(server, news, monkeypatch):
    server.fill(1)
    drawn, calls = [], []
    render = podium_card.render_podium

    def spy(stands, **kwargs):
        assert kwargs["title"] == "전투력"
        drawn.append(stands)
        calls.append(server.nexon.total)
        return render(stands, **kwargs)

    monkeypatch.setattr(power, "render_podium", spy)
    assert _is_comparison(await news.join())
    assert news.lines == [("민지 님이 참여했어요", PAIR, 1)]
    [message] = news.sent
    [file] = message["files"]
    assert "embeds" not in message
    last = message["content"].split("\n")[-1]
    assert re.fullmatch(r"-# <t:\d+:R> 기준 · NEXON Open API", last)
    assert len(file.fp.read()) < 1_000_000
    assert custom_ids(message)["비교하기"] == "mm:compare:power:main"
    # 내 화면에는 (나)가 있고 채널의 카드에는 없다. 앞선 사람이 오른쪽이다
    mine, public = drawn
    assert [stand.mine for stand in mine] == [True, False]
    assert [stand.mine for stand in public] == [False, False]
    assert [stand.owner for stand in public] == ["별명9", "별명1"]
    assert calls == [server.nexon.total] * 2  # 방금 받은 값으로 그린다


async def test_the_first_card_is_once_per_server(server, news):
    server.fill(1)
    await news.join()
    _leave(server, 1)
    server.has_key.add(30)
    await news.join(30, "하늘")
    assert news.lines == [
        ("민지 님이 참여했어요", PAIR, 1),
        ("하늘 님이 참여했어요", LINE, 1),
    ]
    assert [_files(m) for m in news.sent] == [["first-pair.gif"], ["newcomer.gif"]]


async def _far_apart(server, monkeypatch):
    server.join(1, 1, world=Realm.CHALLENGERS)


async def _unknown_friend(server, monkeypatch):
    server.nexon.fail[server.join(1, 1)] = "OPENAPI00001"


async def _cannot_draw(server, monkeypatch):
    server.fill(1)

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(power, "render_podium", boom)


@pytest.mark.parametrize("trouble", [_far_apart, _unknown_friend, _cannot_draw])
async def test_without_the_first_pair_it_is_my_own_card(
    server, news, monkeypatch, trouble
):
    await trouble(server, monkeypatch)
    await news.join()
    assert news.lines == [("민지 님이 참여했어요", LINE, 1)]
    assert _files(news.sent[0]) == ["newcomer.gif"]
    assert news.first_pairs == set()  # 다음에 둘이 되면 올릴 수 있다


async def test_the_card_does_not_depend_on_my_own_screen(server, news, monkeypatch):
    """`/비교` 를 방금 써서 내 화면이 간격 안내로 끝나도 채널의 카드는 나온다."""
    from maple_mate.compare import limits

    server.fill(1)

    def spend(*args):
        raise limits.TooSoon(5)

    monkeypatch.setattr(limits, "spend", spend)
    click = await news.join()
    assert not click.result["attachments"]
    assert news.lines == [("민지 님이 참여했어요", PAIR, 1)]


# ── 한 사람에 한 번 ─────────────────────────────────────────────────────────


async def test_pressing_again_or_coming_back_is_quiet(server, news):
    server.fill(3)
    await news.join()
    await news.join()
    _leave(server, ME)
    await news.join()
    assert len(news.sent) == 1


async def test_deleting_the_key_does_not_bring_another_welcome_that_day(server, news):
    """키를 지우면 환영한 기록도 지워진다. 되풀이해도 채널에는 하루 한 번만 올라간다."""
    server.fill(3)
    for _ in range(3):
        await news.join()
        _leave(server, ME)
        news.welcomed.clear()
    server.has_key.add(30)
    await news.join(30, "하늘")
    assert [title for title, *_ in news.lines] == [
        "민지 님이 참여했어요",
        "하늘 님이 참여했어요",
    ]


async def test_the_first_pair_goes_up_even_for_someone_back_the_same_day(server, news):
    """첫 비교 카드는 서버에 한 번뿐이다. 그날 다시 온 사람이라고 버리면 영영 올라가지 않는다."""
    await news.join()
    _leave(server, ME)
    news.welcomed.clear()
    server.fill(1)
    await news.join()
    assert [body for _, body, _ in news.lines] == [LINE, PAIR]


async def test_a_new_key_of_a_member_is_quiet(server, news):
    server.fill(2)
    server.join(ME, 90_000_000)
    assert _is_comparison(await _submit(server))
    assert news.sent == [] and news.welcomed == set()


async def test_a_member_who_presses_an_old_button_is_quiet(server, news):
    server.join(ME, 90_000_000)
    assert _is_comparison(await news.join())
    assert news.sent == [] and news.welcomed == set()


async def test_someone_who_was_here_before_is_quiet(server, news):
    news.welcomed.add((GUILD_ID, ME))  # 이관 때 넣은 기록
    await news.join()
    assert news.sent == []


# ── 실패해도 참여한 사람의 화면은 그대로 ────────────────────────────────────


async def test_no_channel_is_quiet_but_remembered(server, news):
    server.fill(1)
    news.channels = []
    assert _is_comparison(await news.join())
    news.channels = [(GUILD_ID, CHANNEL_ID)]
    _leave(server, ME)
    await news.join()
    assert news.sent == [] and news.first_pairs == set()


@pytest.mark.parametrize("trouble", ["send", "database"])
async def test_my_screen_survives_trouble_in_the_channel(
    server,
    news,
    monkeypatch,
    trouble,
):
    server.fill(1)
    if trouble == "send":
        news.broken = True
    else:
        monkeypatch.setattr(service, "welcome", None)
    click = await news.join()
    assert _is_comparison(click) and news.sent == []


async def test_closing_my_screen_does_not_cancel_the_welcome(server, news, monkeypatch):
    async def closed(deps, interaction):
        response = SimpleNamespace(status=404, reason="Not Found")
        raise discord.NotFound(response, "Unknown Message")

    monkeypatch.setattr(start, "after_join", closed)
    await news.join()
    assert news.lines == [("민지 님이 참여했어요", LINE, 1)]
    assert _text((await news.join()).log[0][1])
    assert len(news.sent) == 1
