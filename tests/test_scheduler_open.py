"""스케줄러를 여는 길 (#180) — 봇 DM 의 `/스케줄러`, DM 과 서버의 버튼. 디스코드·넥슨·DB 는 가짜다."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import core, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.registration.prompt import KEY_BUTTON_ID
from maple_mate.scheduler import commands, home
from maple_mate.scheduler.category_filter import BUCKET_BOSS
from maple_mate.scheduler.service import (
    BossItem,
    ContentItem,
    Homework,
    Subscription,
)

ME = 10
DM_CHANNEL = 777
_CLOCK = 1_000_000.0  # 0 은 Cooldown 이 지금 시각으로 바꿔 쓴다


class Press:
    """가짜 Interaction. log 에 디스코드로 나간 일을 차례대로 (이름, 인자) 로 남긴다."""

    def __init__(
        self,
        custom_id=None,
        *,
        guild_id=None,
        user_install=False,
        at=0.0,
        blocked=None,
        group_dm=False,
    ) -> None:
        self.log: list[tuple[str, dict]] = []
        self.guild_id = guild_id
        self.context = discord.app_commands.AppCommandContext(
            guild=guild_id is not None,
            dm_channel=guild_id is None and not group_dm,
            private_channel=group_dm,
        )
        self.data = {"custom_id": custom_id} if custom_id else {"name": "스케줄러"}
        self.type = (
            discord.InteractionType.component
            if custom_id
            else discord.InteractionType.application_command
        )
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
        self.client = SimpleNamespace(deps=SimpleNamespace(session_factory=None))
        self.blocked = blocked
        self.user = SimpleNamespace(id=ME, send=self._send_dm)
        self.message = SimpleNamespace(flags=SimpleNamespace(ephemeral=False))
        self.is_user_integration = lambda: user_install
        self.is_guild_integration = lambda: guild_id is not None
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.log),
            send_message=self._first("send"),
            defer=self._first("defer"),
        )
        self.edit_original_response = self._record("edit")

    def _record(self, name):
        async def call(**kwargs) -> None:
            self.log.append((name, kwargs))

        return call

    def _first(self, name):
        async def call(**kwargs) -> None:
            assert not self.log, "첫 답은 한 번뿐이다"
            self.log.append((name, kwargs))

        return call

    async def _send_dm(self, **kwargs):
        if self.blocked:
            raise self.blocked
        self.log.append(("dm", kwargs))
        return SimpleNamespace(channel=SimpleNamespace(id=DM_CHANNEL))

    @property
    def steps(self) -> list[str]:
        return [name for name, _ in self.log]

    def last(self, name) -> dict:
        return [kwargs for step, kwargs in self.log if step == name][-1]


def _http_error(kind, status):
    return kind(SimpleNamespace(status=status, reason="x"), {"code": 50007})


def _buttons(message: dict) -> list[tuple]:
    view = message.get("view")
    return [(b.label, b.custom_id or b.url) for b in view.children] if view else []


def _homework(name: str, left: int, done: int = 0, boss: int = 0) -> Homework:
    items = [ContentItem(f"할 일{i}", int(i < done), 1) for i in range(left + done)]
    bosses = [BossItem(f"보스{i}", "하드", False) for i in range(boss)]
    return Homework(name, "스카니아", 285, items, [], bosses, 0, 12)


@pytest.fixture
def mine(monkeypatch):
    """누른 사람의 저장된 것. built = 넥슨에서 받아 온 유저들."""
    state = SimpleNamespace(
        has_key=True,
        homeworks=[
            _homework("핑크빈", 8),
            _homework("별사탕", 6),
            _homework("초록달팽이", 0, done=11),
        ],
        subscription=None,
        built=[],
    )

    async def has_personal_key(session_factory, user_id):
        return state.has_key

    async def build_homeworks(deps, user_id):
        state.built.append(user_id)
        if isinstance(state.homeworks, Exception):
            raise state.homeworks
        return state.homeworks, None

    async def get_subscription(session_factory, user_id):
        return state.subscription

    monkeypatch.setattr(home, "has_personal_key", has_personal_key)
    monkeypatch.setattr(home, "build_homeworks", build_homeworks)
    monkeypatch.setattr(home.service, "get_subscription", get_subscription)
    commands._OPEN_COOLDOWN._buckets.clear()
    return state


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    return bot


HOME_LINES = "핑크빈 · 8개 남음\n별사탕 · 6개 남음\n초록달팽이 · 다 끝냈어요"

# 유저 설치를 한 사람과 서버만 공유한 사람(ADR-0036 결정 3)
_WHO = pytest.mark.parametrize("user_install", [True, False])


# ── /스케줄러 ───────────────────────────────────────────────────────────────


def test_command_has_no_options_and_shows_only_in_bot_dm(bot):
    command = bot.tree.get_command("스케줄러")
    assert command.parameters == []
    assert command.allowed_installs.guild and command.allowed_installs.user
    assert command.allowed_contexts.guild is False
    assert command.allowed_contexts.dm_channel is True
    assert command.allowed_contexts.private_channel is False


@_WHO
async def test_command_opens_one_home_as_a_plain_message(bot, mine, user_install):
    press = Press(user_install=user_install)
    await bot.tree.get_command("스케줄러").callback(press)
    assert press.steps == ["send", "edit"]  # 캐릭터가 셋이어도 메시지는 하나
    assert texts.SCHEDULER_LOADING in press.last("send")["embed"].description
    assert not press.last("send")["ephemeral"]
    assert press.last("edit")["embed"].description == HOME_LINES
    assert "NEXON Open API" in press.last("edit")["embed"].footer.text
    assert mine.built == [ME]


# ── 봇 DM 의 버튼 ───────────────────────────────────────────────────────────


def test_buttons_have_the_fixed_ids():
    assert commands.open_button().custom_id == "mm:sch:open"
    assert commands.open_button().label == "스케줄러 열기"
    in_server = commands.open_button(texts.SCHEDULER_OPEN_IN_DM)
    assert (in_server.label, in_server.custom_id) == (
        "DM에서 스케줄러 열기",
        "mm:sch:open",
    )
    alert = commands.settings_button("alert", texts.SCHEDULER_ALERT_SETTINGS)
    assert (alert.label, alert.custom_id) == ("알림 설정", "mm:sch:open:alert")
    assert commands.settings_button("key", "API 키").custom_id == "mm:sch:open:key"


@_WHO
async def test_open_in_dm_leaves_the_pressed_message(bot, mine, user_install):
    """뷰를 만든 적이 없는 새 봇도 클릭을 받는다."""
    press = Press("mm:sch:open", user_install=user_install)
    await bot.on_interaction(press)
    # 첫 답이 새 메시지라 뒤의 edit 은 그 새 메시지를 채운다. 누른 메시지를 고치는 defer 는 없다.
    assert press.steps == ["send", "edit"]
    assert not press.last("send")["ephemeral"]
    assert press.last("edit")["embed"].description == HOME_LINES


@pytest.mark.parametrize("tab", ["alert", "character", "key"])
async def test_open_settings_in_dm(bot, mine, tab):
    press = Press(f"mm:sch:open:{tab}")
    await bot.on_interaction(press)
    assert press.steps == ["send", "edit"]
    screen = press.last("edit")
    assert screen["embed"].title == "설정"
    assert _buttons(screen) == [("스케줄러로", "mm:sch:home")]
    assert mine.built == []


@pytest.mark.parametrize("custom_id", ["mm:sch:open:", "mm:sch:open:<@1>"])
async def test_unknown_tab_opens_home(bot, mine, custom_id):
    press = Press(custom_id)
    await bot.on_interaction(press)
    assert press.last("edit")["embed"].description == HOME_LINES


@pytest.mark.parametrize("custom_id", [None, "mm:sch:open", "mm:sch:home"])
async def test_first_answer_comes_before_any_lookup(bot, mine, monkeypatch, custom_id):
    """디스코드는 첫 답을 3초만 기다린다. DB와 넥슨은 그 뒤에 부른다."""
    press = Press(custom_id)
    seen = []

    async def has_personal_key(session_factory, user_id):
        seen.append(press.steps)
        return False

    monkeypatch.setattr(home, "has_personal_key", has_personal_key)
    if custom_id:
        await bot.on_interaction(press)
    else:
        await bot.tree.get_command("스케줄러").callback(press)
    assert seen == [["defer" if custom_id == "mm:sch:home" else "send"]]


async def test_group_dm_never_shows_the_home(bot, mine):
    """그룹 DM 도 서버 밖이지만 다른 사람이 함께 본다. 서버처럼 누른 사람의 DM 으로 보낸다."""
    press = Press("mm:sch:open", group_dm=True)
    await bot.on_interaction(press)
    assert press.steps == ["send", "dm", "edit"]
    assert press.last("send")["ephemeral"] is True
    back = Press("mm:sch:home", group_dm=True)
    await bot.on_interaction(back)
    assert back.log == []


async def test_back_to_home_changes_the_pressed_message(bot, mine):
    press = Press("mm:sch:home")
    await bot.on_interaction(press)
    assert press.steps == ["defer", "edit"]
    screen = press.last("edit")
    assert screen["embed"].description == HOME_LINES
    assert screen["view"] is None  # 앞 화면의 버튼은 남기지 않는다


@pytest.mark.parametrize(
    ("custom_id", "guild_id"),
    [("mm:sch:home", 1), ("mm:sch:opened", None), ("mm:sch:refresh", None)],
)
async def test_other_ids_are_ignored(bot, mine, custom_id, guild_id):
    press = Press(custom_id, guild_id=guild_id)
    await bot.on_interaction(press)
    assert press.log == []


# ── 홈의 임시 내용 ──────────────────────────────────────────────────────────


async def test_home_hides_the_saved_buckets(mine):
    mine.homeworks = [_homework("핑크빈", 2, boss=3), _homework("보스만", 0, boss=1)]
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_BOSS}), enabled=False)
    screen = await home.home(SimpleNamespace(session_factory=None), ME)
    assert screen.embed.description == "핑크빈 · 2개 남음"


async def test_home_escapes_names(mine):
    mine.homeworks = [_homework("**굵게**", 1)]
    screen = await home.home(SimpleNamespace(session_factory=None), ME)
    assert screen.embed.description == r"\*\*굵게\*\* · 1개 남음"


async def test_home_without_anything_registered(mine):
    mine.homeworks = [_homework("빈캐릭", 0)]
    screen = await home.home(SimpleNamespace(session_factory=None), ME)
    assert screen.embed.description == texts.SCHEDULER_EMPTY


async def test_without_a_key_the_start_screen_opens(bot, mine):
    mine.has_key = False
    press = Press("mm:sch:open")
    await bot.on_interaction(press)
    screen = press.last("edit")
    assert screen["embed"].title == "스케줄러를 시작해요"
    assert _buttons(screen) == [("API 키 등록", KEY_BUTTON_ID)]
    assert mine.built == []


# ── 서버의 `DM에서 스케줄러 열기` ───────────────────────────────────────────


async def test_open_in_server_sends_a_dm_and_links_to_it(bot, mine):
    press = Press("mm:sch:open", guild_id=1)
    await bot.on_interaction(press)
    assert press.steps == ["send", "dm", "edit"]
    assert press.last("send")["ephemeral"] is True
    assert press.last("dm")["embed"].description == HOME_LINES
    answer = press.last("edit")
    assert answer["embed"].description == "DM으로 스케줄러를 보냈어요"
    assert _buttons(answer) == [
        ("DM으로 가기", f"https://discord.com/channels/@me/{DM_CHANNEL}")
    ]


async def test_open_in_server_with_blocked_dm(bot, mine):
    press = Press(
        "mm:sch:open", guild_id=1, blocked=_http_error(discord.Forbidden, 403)
    )
    await bot.on_interaction(press)
    assert press.last("send")["ephemeral"] is True
    answer = press.last("edit")
    assert answer["embed"].description == "DM을 보낼 수 없어요"
    assert _buttons(answer) == [("다시 시도", "mm:sch:open")]


@pytest.mark.parametrize("guild_id", [1, None])
async def test_open_waits_ten_seconds(bot, mine, guild_id):
    await bot.on_interaction(Press("mm:sch:open", guild_id=guild_id))
    again = Press("mm:sch:open", guild_id=guild_id, at=5)
    await bot.on_interaction(again)
    assert again.steps == ["send"]  # DM 도 넥슨도 부르지 않는다
    assert again.last("send")["ephemeral"] is True
    assert "잠시 뒤에 다시 눌러 주세요" in again.last("send")["embed"].description
    assert _buttons(again.last("send")) == [("다시 시도", "mm:sch:open")]
    assert mine.built == [ME]

    # 설정은 넥슨을 부르지 않아 기다리지 않는다
    settings = Press("mm:sch:open:alert", guild_id=guild_id, at=5)
    await bot.on_interaction(settings)
    assert settings.steps[-1] == "edit"

    later = Press("mm:sch:open", guild_id=guild_id, at=11)
    await bot.on_interaction(later)
    assert mine.built == [ME, ME]


# ── 실패 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("custom_id", "guild_id", "retry"),
    [
        ("mm:sch:open", 1, "mm:sch:open"),
        ("mm:sch:open", None, "mm:sch:home"),  # 새 메시지를 또 만들지 않는다
        ("mm:sch:home", None, "mm:sch:home"),
    ],
)
async def test_failure_ends_with_a_retry(bot, mine, custom_id, guild_id, retry):
    mine.homeworks = RuntimeError("boom")
    press = Press(custom_id, guild_id=guild_id)
    await bot.on_interaction(press)
    assert "dm" not in press.steps
    screen = press.last("edit")
    assert screen["embed"].description == "잠깐 문제가 생겼어요"
    assert _buttons(screen) == [("다시 시도", retry)]


# ── 명령 동기화 ─────────────────────────────────────────────────────────────


class Http:
    """명령을 올리는 요청만 받는 가짜. 명령을 담은 범위(글로벌은 None)마다 이름 → 올린 값."""

    def __init__(self, live: set[str]) -> None:
        self.live: dict = {None: dict.fromkeys(live)}

    def _add(self, scope, payload):
        self.live.setdefault(scope, {})[payload["name"]] = payload
        return {
            "id": 1,
            "application_id": 1,
            "version": 1,
            "description": "",
            **payload,
        }

    async def bulk_upsert_global_commands(self, app_id, payload):
        self.live[None] = {}  # 통째로 바꾼다. 여기에 없는 명령은 지워진다
        return [self._add(None, p) for p in payload]

    async def bulk_upsert_guild_commands(self, app_id, guild_id, payload):
        self.live[guild_id] = {}
        return [self._add(guild_id, p) for p in payload]

    async def upsert_global_command(self, app_id, payload):
        return self._add(None, payload)


async def _synced(monkeypatch, dev_guild_id):
    """`/비교`와 `/옛명령`이 이미 글로벌에 있는 봇을 띄운다. (올라가 있는 명령, 링크로 넘긴 이름들)."""
    bot = MapleMateBot(deps=object(), dev_guild_id=dev_guild_id)
    http = Http({"비교", "옛명령"})
    linked: list[str] = []

    async def no_emojis(client):
        pass

    monkeypatch.setattr(MapleMateBot, "application_id", 1)
    monkeypatch.setattr(bot, "http", http)
    monkeypatch.setattr(bot.tree, "_http", http)
    monkeypatch.setattr(core.emojis, "sync", no_emojis)
    monkeypatch.setattr(core, "start_scheduler", lambda bot, deps: object())
    monkeypatch.setattr(
        core.command_links,
        "register",
        lambda found: linked.extend(c.name for c in found),
    )
    await bot.setup_hook()
    return http.live, linked


def _names(bot) -> set[str]:
    types = discord.AppCommandType
    return {
        c.name
        for kind in (types.chat_input, types.user, types.message)
        for c in bot.tree.get_commands(type=kind)
    }


async def test_dev_mode_adds_only_the_dm_command_to_global(monkeypatch, bot):
    """운영 봇의 토큰으로 띄워도 이미 있는 글로벌 명령을 지우지 않는다."""
    live, linked = await _synced(monkeypatch, 42)
    assert set(live[None]) == {"비교", "옛명령", "스케줄러"}
    assert live[None]["비교"] is None  # 덮어쓰지도 않는다
    assert live[None]["스케줄러"]["contexts"] == [1]  # 봇 DM
    assert set(live[42]) == _names(bot) - {"스케줄러"}
    assert set(linked) == _names(bot)


async def test_production_syncs_everything_globally(monkeypatch, bot):
    live, linked = await _synced(monkeypatch, None)
    assert list(live) == [None]
    assert set(live[None]) == set(linked) == _names(bot)
