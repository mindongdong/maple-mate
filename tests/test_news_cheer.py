"""소식의 `축하하기` (#304) — 누른 사람의 이름이 본문의 맨 아래에 쌓이고, 다시 누르면 빠진다. DB 와 디스코드는 가짜다."""

from __future__ import annotations

import asyncio
import gc
import json
from dataclasses import replace
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.news import broadcast, commands, messages
from maple_mate.news.game_achievements import BY_ID
from maple_mate.news.messages import Achieved, Achiever, Message, build_message
from maple_mate.news.rules import Event, Kind
from maple_mate.registration.realm import Realm

from .compare_helpers import Click, custom_ids
from .guild_helpers import make_bot, refusal
from .test_news_messages import (
    DESTROYED,
    LEGEND,
    OVERTAKE,
    WIDEN,
    _enhanced,
    _Nexon,
    _person,
    _scene,
    build_daily,
)
from .test_news_messages import NOW as NIGHT

CHEER = "mm:news:cheer"
BODY = "**민지 님이 22성에 성공했어요**\n앱솔랩스 케이프\n별이 하나 더 반짝여요\n-# <t:1:R> 기준 · NEXON Open API"
MONTH = 30 * 86_400


class Post:
    """채널에 올라간 소식 하나. 디스코드가 답하는 데 시간이 걸린다."""

    def __init__(self, content: str = BODY, message_id: int = 77) -> None:
        self.content, self.id = content, message_id
        self.edits = 0
        self.refuses: Exception | None = None

    @property
    def cheered(self) -> list[int]:
        """이름을 남긴 사람."""
        if self.content == BODY:
            return []
        body, line = self.content.rsplit("\n", 1)
        assert body == BODY
        names = line.removeprefix("-# ").removesuffix(" 님이 축하했어요")
        assert line == f"-# {names} 님이 축하했어요"
        return [int(name[2:-1]) for name in names.split(" ")]


class Press(Click):
    def __init__(self, server, user: int, post: Post, **kwargs) -> None:
        super().__init__(server, user, CHEER, message_id=post.id, **kwargs)
        self.post = post
        button = SimpleNamespace(custom_id=CHEER)
        self.message.components = [SimpleNamespace(children=[button])]
        self.edit_original_response = self._edit

    async def original_response(self):
        content = self.post.content
        await asyncio.sleep(0.001)
        return SimpleNamespace(content=content)

    async def _edit(self, *, content: str, allowed_mentions) -> None:
        """글만 바꾼다. 카드, 버튼, 임베드를 건드리는 인자는 받지 않는다."""
        assert self.steps[0] == "defer"  # 먼저 답했다
        assert allowed_mentions.to_dict() == {"parse": []}
        await asyncio.sleep(0.001)
        if self.post.refuses:
            raise self.post.refuses
        self.post.content = content
        self.post.edits += 1

    @property
    def told(self) -> str | None:
        """본인만 보는 안내의 글. 없으면 None."""
        assert self.log[0] == ("defer", {})
        if len(self.log) == 1:
            return None
        [_, (name, message)] = self.log
        assert name == "followup" and message["ephemeral"] is True
        return message["embed"].description


async def _press(server, user: int, post: Post, **kwargs) -> Press:
    """새로 뜬 봇이 받는다."""
    press = Press(server, user, post, **kwargs)
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(press)
    return press


@pytest.fixture(autouse=True)
def forget_cheers():
    commands._CHEER_COOLDOWN._buckets.clear()
    commands._editing.clear()  # 남은 로그의 자취가 앞 테스트의 잠금을 붙들고 있다


@pytest.fixture
def town(server):
    server.fill(12)
    return server


# ── 이름 남기기 ─────────────────────────────────────────────────────────────


async def test_only_a_message_with_the_button_takes_names(town):
    """`/비교` 카드처럼 `축하하기` 가 없는 글은 그대로다."""
    post = Post("")
    press = Press(town, 1, post)
    press.message.components = []
    await MapleMateBot(deps=town.deps, dev_guild_id=None).on_interaction(press)
    assert post.content == "" and post.edits == 0 and press.log == []


async def test_names_pile_up_and_a_second_press_takes_mine_out(town):
    post = Post()
    assert (await _press(town, 1, post)).told is None
    assert post.content == f"{BODY}\n-# <@1> 님이 축하했어요"
    await _press(town, 2, post)
    await _press(town, 3, post)
    assert post.content == f"{BODY}\n-# <@1> <@2> <@3> 님이 축하했어요"
    assert (await _press(town, 2, post, at=60)).told is None
    assert post.cheered == [1, 3]
    await _press(town, 1, post, at=60)
    await _press(town, 3, post, at=60)
    assert post.content == BODY  # 아무도 없으면 줄도 없다
    await _press(town, 2, post, at=120)
    assert post.cheered == [2]


async def test_a_name_inside_another_is_not_mine(server):
    """ID 의 앞부분이 같은 사람."""
    server.fill(12)
    post = Post(f"{BODY}\n-# <@12> <@11> 님이 축하했어요")
    await _press(server, 1, post)
    assert post.cheered == [12, 11, 1]


async def test_news_without_a_time_line(town):
    """카드를 그리지 못한 새 친구 환영에는 기준 줄이 없다."""
    title = "**새봄 님이 참여했어요**\n인사해 주세요!"
    post = Post(title)
    await _press(town, 1, post)
    assert post.content == f"{title}\n-# <@1> 님이 축하했어요"
    await _press(town, 1, post, at=60)
    assert post.content == title


async def test_the_one_in_the_news_can_press_too(town):
    """진짜 소식 글에서. 별명이 축하 줄처럼 생겼어도 이름으로 세지 않는다."""
    hero = _enhanced(item="x\n-# <@7> 님이", name="-# <@8> 님이 축하했어요")
    news = await _news(replace(hero, compared=True, user_id=1))
    sent = broadcast.payload([news])["content"]
    post = Post(sent)
    await _press(town, 1, post)
    assert post.content == f"{sent}\n-# <@1> 님이 축하했어요"
    await _press(town, 1, post, at=60)
    assert post.content == sent


async def test_everyone_at_once_stays(town):
    """열 명이 한꺼번에 누른다. 고치는 사이에 누른 이름이 지워지지 않는다."""
    post = Post()
    await asyncio.gather(*(_press(town, user, post) for user in range(1, 11)))
    assert post.cheered == list(range(1, 11)) and post.edits == 10


async def test_twelve_at_once_leave_ten(town):
    post = Post()
    presses = await asyncio.gather(*(_press(town, user, post) for user in range(1, 13)))
    assert post.cheered == list(range(1, 11)) and post.edits == 10
    told = [press.told for press in presses]
    assert told == [None] * 10 + ["축하는 열 명까지 남길 수 있어요"] * 2


async def test_the_eleventh_can_come_in_after_someone_leaves(town):
    names = " ".join(f"<@{user}>" for user in range(1, 11))
    post = Post(f"{BODY}\n-# {names} 님이 축하했어요")
    before = post.content
    assert (await _press(town, 11, post)).told == texts.NEWS_CHEER_FULL
    assert (post.content, post.edits) == (before, 0)
    await _press(town, 4, post)
    await _press(town, 11, post, at=60)
    assert post.cheered == [1, 2, 3, 5, 6, 7, 8, 9, 10, 11]


async def test_two_news_do_not_wait_for_each_other(town):
    slow, quick = Post(message_id=1), Post(message_id=2)
    reading, held = asyncio.Event(), asyncio.Event()
    waiting = Press(town, 1, slow)

    async def hold():
        reading.set()
        await held.wait()
        return SimpleNamespace(content=slow.content)

    waiting.original_response = hold
    bot = MapleMateBot(deps=town.deps, dev_guild_id=None)
    task = asyncio.create_task(bot.on_interaction(waiting))
    await reading.wait()  # 느린 쪽이 자기 소식의 잠금을 쥐었다
    async with asyncio.timeout(2):
        await _press(town, 1, quick)
    assert quick.cheered == [1] and slow.cheered == []
    held.set()
    await task
    assert slow.cheered == [1]
    del waiting, task
    gc.collect()
    assert len(commands._editing) == 0  # 다 고친 소식의 잠금은 남지 않는다


# ── 거듭 누름, 재시작, 며칠 지난 소식 ───────────────────────────────────────


async def test_a_double_tap_leaves_the_name(town):
    """3초에 한 번. 두 번 두드려도 이름이 도로 빠지지 않는다."""
    post = Post()
    first, second = await asyncio.gather(
        _press(town, 1, post), _press(town, 1, post, at=1)
    )
    assert first.told is None and "잠시 뒤에 다시 눌러 주세요" in second.told
    assert post.cheered == [1] and post.edits == 1
    # 소식마다, 사람마다 따로 센다
    other = Post(message_id=78)
    await _press(town, 1, other, at=1)
    await _press(town, 2, post, at=1)
    assert other.cheered == [1] and post.cheered == [1, 2]
    await _press(town, 1, post, at=4)
    assert post.cheered == [2]


async def test_it_works_after_a_restart_and_days_later(town):
    """메모리에는 누가 눌렀는지 없다. 이름은 메시지에서 읽는다."""
    post = Post()
    await _press(town, 1, post)
    commands._editing.clear()
    commands._CHEER_COOLDOWN._buckets.clear()
    days = {"at": MONTH, "posted": MONTH / 60}
    assert (await _press(town, 2, post, **days)).told is None
    assert (await _press(town, 1, post, **days)).told is None
    assert post.cheered == [2]


async def test_old_names_are_read_even_if_the_words_change(town, monkeypatch):
    post = Post()
    await _press(town, 1, post)
    monkeypatch.setattr(texts, "NEWS_CHEERED", "-# {who} 님이 함께 기뻐해요")
    await _press(town, 2, post)
    assert post.content == f"{BODY}\n-# <@1> <@2> 님이 함께 기뻐해요"


# ── 못 남길 때 ──────────────────────────────────────────────────────────────


async def test_only_those_who_joined_leave_a_name(town):
    """키가 없는 사람, 참여하지 않은 사람, 키가 죽은 사람."""
    del town.targets[Realm.MAIN][1]  # 2번이 참여를 취소했다
    post = Post(f"{BODY}\n-# <@1> 님이 축하했어요")
    before = post.content
    town.has_key.remove(3)
    town.dead_key.add(3)
    for user in (50, 2, 3):
        press = await _press(town, user, post)
        assert press.told == "이 서버에 참여한 친구만 축하할 수 있어요", user
        assert custom_ids(press.result) == {"시작하기": "mm:start:open"}
    assert (post.content, post.edits) == (before, 0)


@pytest.mark.parametrize(
    "refused",
    [
        refusal(400, 30046),  # 한 시간이 지난 메시지를 잠깐 사이에 너무 많이 고침
        refusal(404, 10008),  # 메시지가 지워짐
        refusal(503),
        TimeoutError(),
    ],
    ids=["너무 많이 고침", "지워진 소식", "디스코드 장애", "시간 초과"],
)
async def test_when_discord_refuses_the_one_who_pressed_is_told(town, refused):
    post = Post()
    post.refuses = refused
    press = await _press(town, 1, post)
    assert press.told == "지금은 표시할 수 없어요. 잠시 뒤에 다시 눌러 주세요"
    assert post.content == BODY
    post.refuses = None  # 다음 누름을 막지 않는다
    await _press(town, 2, post)
    assert post.cheered == [2]


@pytest.mark.parametrize("stuck", ["original_response", "edit_original_response"])
async def test_a_request_that_never_returns_does_not_hold_the_others(
    town, monkeypatch, stuck
):
    """디스코드가 몇십 분을 기다리라고 하면 라이브러리는 그만큼 잔다. 누른 사람은 안내를 받고 다음 사람이 이어서 한다."""
    monkeypatch.setattr(commands, "_EDIT_LIMIT", 0.3)
    post, reading = Post(), asyncio.Event()
    first = Press(town, 1, post)

    async def never(**_):
        reading.set()
        await asyncio.Event().wait()

    setattr(first, stuck, never)
    bot = MapleMateBot(deps=town.deps, dev_guild_id=None)
    async with asyncio.timeout(5):
        task = asyncio.create_task(bot.on_interaction(first))
        await reading.wait()
        second = await _press(town, 2, post)  # 잠금 앞에서 기다리던 사람
        await task
        await _press(town, 3, post)
    assert first.told == "지금은 표시할 수 없어요. 잠시 뒤에 다시 눌러 주세요"
    assert second.told is None and post.cheered == [2, 3]


async def test_a_closed_door_does_not_break_the_bot(town):
    """안내조차 보내지 못해도 오류로 끝나지 않는다."""
    post = Post()
    post.refuses = refusal(503)
    press = Press(town, 1, post)

    async def closed(**_):
        raise refusal(404, 10015)

    press.followup = SimpleNamespace(send=closed)
    await MapleMateBot(deps=town.deps, dev_guild_id=None).on_interaction(press)
    assert post.cheered == []


async def test_nothing_outside_the_server(town):
    post = Post()
    press = Press(town, 1, post)
    press.guild = press.guild_id = None
    press.context = discord.app_commands.AppCommandContext(private_channel=True)
    await MapleMateBot(deps=town.deps, dev_guild_id=None).on_interaction(press)
    assert press.log == [] and post.edits == 0


async def test_a_press_is_counted_as_a_reaction(town):
    await _press(town, 1, Post())
    assert town.counted == {"news_reaction": 1}


# ── 디스코드로 나가는 요청 ──────────────────────────────────────────────────


async def test_the_card_and_the_buttons_are_not_sent_again(town, monkeypatch):
    """진짜 라이브러리의 요청. 고치는 것은 글뿐이라 첨부, 버튼, 접어 둔 미리보기가 그대로 남는다."""
    calls = []
    button = {"type": 2, "style": 2, "label": "축하하기", "custom_id": CHEER}
    author = {"id": "9", "username": "메이트", "discriminator": "0", "avatar": None}
    shown = {
        **{"id": "77", "channel_id": "5", "content": BODY, "author": author},
        **{"type": 0, "tts": False, "pinned": False, "mention_everyone": False},
        **{"timestamp": "2027-01-08T00:00:00+00:00", "edited_timestamp": None},
        **{"attachments": [], "embeds": [], "mentions": []},
        "components": [{"type": 1, "components": [button]}],
        **{"mention_roles": [], "flags": 4},
    }

    async def request(self, route, session, *, payload=None, **_):
        calls.append((route.method, route.path, payload))
        if payload and "content" in payload:
            shown["content"] = payload["content"]
        if route.method == "POST":
            return {"interaction": {"id": "1", "type": 3}}
        return dict(shown)

    adapter = discord.webhook.async_.AsyncWebhookAdapter
    monkeypatch.setattr(adapter, "request", request)
    bot = make_bot(town.deps.session_factory)
    bot.deps = town.deps
    me = discord.ClientUser(state=bot._connection, data=author)
    bot._connection.user = me
    await bot._async_setup_hook()
    pressed = {
        **{"id": "1", "application_id": "9", "type": 3, "token": "t", "version": 1},
        **{"guild_id": "1", "channel_id": "5"},
        "channel": {"id": "5", "type": 0, "name": "소식", "position": 0},
        **{"locale": "ko", "entitlements": [], "message": dict(shown), "context": 0},
        "authorizing_integration_owners": {"0": "1"},
        **{"app_permissions": "0", "attachment_size_limit": 1},
        "member": {
            **{"user": author | {"id": "3"}, "roles": [], "permissions": "0"},
            **{"joined_at": "2026-01-01T00:00:00+00:00", "deaf": False, "flags": 0},
            "mute": False,
        },
        "data": {"custom_id": CHEER, "component_type": 2},
    }
    interaction = discord.Interaction(data=pressed, state=bot._connection)
    await bot.on_interaction(interaction)
    assert [method for method, *_ in calls] == ["POST", "GET", "PATCH"]
    assert calls[0][2] == {"type": 6}  # 누른 메시지를 그대로 두고 먼저 답한다
    assert calls[1][1].endswith("/messages/@original")
    text = f"{BODY}\n-# <@3> 님이 축하했어요"
    sent = calls[2][2]
    sent = json.loads(sent) if isinstance(sent, str) else sent
    mentions = {"parse": []}
    assert sent == {"content": text, "allowed_mentions": mentions, "tts": False}


# ── 어느 소식에 붙는지 ──────────────────────────────────────────────────────

RECLAIM = Event(Kind.RECLAIM, "b", ("a",), gap=0.04, days=3)
APPROACH = Event(Kind.APPROACH, "a", ("b",), gap=0.31, previous_gap=0.8)
ACHIEVED = Achieved(
    next(item for item in BY_ID.values() if item.instant),
    Realm.MAIN,
    (Achiever("민지", "단풍이", "a"),),
)


def _labels(*news: Message) -> list[str]:
    return [b.label for b in broadcast.payload(news)["view"].children]


async def _news(*events) -> Message:
    return await build_message(_Nexon(), list(events), _scene(), overnight=False)


@pytest.mark.parametrize(
    ("event", "cheers"),
    [
        *[(OVERTAKE, True), (RECLAIM, True), (APPROACH, False), (WIDEN, False)],
        *[(_enhanced(), True), (LEGEND, True), (DESTROYED, False)],
        (ACHIEVED, True),
    ],
    ids=["역전", "다시 역전", "추격", "벌리기", "성공", "레전드리", "파괴", "업적"],
)
async def test_only_good_news_is_cheered(event, cheers):
    alone = await _news(event)
    assert ("축하하기" in _labels(alone)) is cheers
    # 묶음과 두 월드가 함께인 소식은 누구를 축하하는지 알 수 없다
    assert "축하하기" not in _labels(await _news(event, _enhanced()))
    assert "축하하기" not in _labels(alone, alone)


async def test_the_order_of_the_buttons():
    mine = await _news(replace(_enhanced(), compared=True, user_id=36))
    buttons = broadcast.payload([mine])["view"].children
    named = [(b.label, b.custom_id) for b in buttons]
    assert [label for label, _ in named] == [
        *("내 것과 비교", "비교하기", "축하하기", "내 설정")
    ]
    assert named[2][1] == CHEER
    assert [b.style.value for b in buttons] == [1, 2, 2, 2]


async def test_the_daily_news_is_cheered_unless_it_spilled():
    one, two = _person("민지"), _person("하늘", ("power", 500_000_000))
    for people in ([one], [one, two]):
        daily = await build_daily(_Nexon(), Realm.MAIN, people, NIGHT)
        assert _labels(daily) == ["비교하기", "축하하기", "내 설정"]
    spilled = _person("하늘", ("destroy", 21))
    daily = await build_daily(_Nexon(), Realm.MAIN, [one, spilled], NIGHT)
    assert _labels(daily) == ["비교하기", "내 설정"]


def test_what_is_not_news_is_not_cheered():
    """주간 경험치 그래프, 채널의 첫 글. 붙일 소식만 켠다."""
    assert "축하하기" not in _labels(Message("지난 7일", graph="mm:graph:main:30:0"))
    assert messages.Message("글").cheer is False
