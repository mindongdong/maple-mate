"""스케줄러를 여는 길 (#180) — 봇 DM 의 `/스케줄러`, DM 과 서버의 버튼. 디스코드·넥슨·DB 는 가짜다."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import discord
import pytest

from maple_mate.bot import core, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.nexon.client import KST
from maple_mate.registration.prompt import KEY_BUTTON_ID
from maple_mate.scheduler import commands, fetch, home
from maple_mate.scheduler.service import ContentItem, Homework, Subscription

ME = 10
DM_CHANNEL = 777
_CLOCK = 1_000_000.0  # 0 은 Cooldown 이 지금 시각으로 바꿔 쓴다


class Press:
    """가짜 Interaction. log 에 디스코드로 나간 일을 차례대로 (이름, 인자) 로 남긴다."""

    def __init__(
        self, custom_id=None, *, guild_id=None, user_install=False, at=0.0, blocked=None
    ) -> None:
        self.log: list[tuple[str, dict]] = []
        self.guild_id = guild_id
        self.data = {"custom_id": custom_id} if custom_id else {"name": "스케줄러"}
        self.type = (
            discord.InteractionType.component
            if custom_id
            else discord.InteractionType.application_command
        )
        self.created_at = datetime.fromtimestamp(_CLOCK + at, tz=timezone.utc)
        self.client = SimpleNamespace(
            deps=SimpleNamespace(session_factory=None, nexon=None)
        )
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
    buttons = [b for b in view.children if hasattr(b, "label")] if view else []
    return [(b.label, b.custom_id or b.url) for b in buttons]


def _homework(name: str, left: int, done: int = 0) -> Homework:
    items = [ContentItem(f"할 일{i}", int(i < done), 1) for i in range(left + done)]
    return Homework(name, "스카니아", 285, items, [], [], 0, 12)


@pytest.fixture
def mine(monkeypatch):
    """누른 사람의 저장된 것. built = 값을 받아 온 유저들. 홈의 내용은 test_scheduler_home 이 본다."""
    state = SimpleNamespace(
        has_key=True,
        homeworks=[
            _homework("핑크빈", 8),
            _homework("별사탕", 6),
            _homework("초록달팽이", 0, done=11),
        ],
        built=[],
    )

    async def has_personal_key(session_factory, user_id):
        return state.has_key

    async def load(deps, user_id, *, fresh=False):
        state.built.append(user_id)
        if isinstance(state.homeworks, Exception):
            raise state.homeworks
        found = [fetch.Fetched(h.character_name, h, None) for h in state.homeworks]
        return fetch.Loaded(tuple(found), (), datetime.now(KST), ())

    async def get_subscription(session_factory, user_id):
        return Subscription(ME, 21)

    monkeypatch.setattr(home, "has_personal_key", has_personal_key)
    monkeypatch.setattr(home.fetch, "load", load)
    monkeypatch.setattr(home.service, "get_subscription", get_subscription)
    return state


@pytest.fixture(scope="module")
def bot() -> MapleMateBot:
    bot = MapleMateBot(deps=object(), dev_guild_id=None)
    bot._register_commands()
    return bot


def _is_home(message: dict) -> bool:
    files = message.get("attachments") or [message.get("file")]
    ids = [custom_id for _, custom_id in _buttons(message)]
    return len(files) == 1 and files[0] is not None and "mm:sch:refresh" in ids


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
    assert _is_home(press.last("edit"))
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
    assert _is_home(press.last("edit"))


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
    assert _is_home(press.last("edit"))


async def test_back_to_home_changes_the_pressed_message(bot, mine):
    press = Press("mm:sch:home")
    await bot.on_interaction(press)
    assert press.steps == ["defer", "edit"]
    screen = press.last("edit")
    assert _is_home(screen)


@pytest.mark.parametrize(
    ("custom_id", "guild_id"),
    [("mm:sch:home", 1), ("mm:sch:opened", None), ("mm:sch:refreshed", None)],
)
async def test_other_ids_are_ignored(bot, mine, custom_id, guild_id):
    press = Press(custom_id, guild_id=guild_id)
    await bot.on_interaction(press)
    assert press.log == []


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
    assert _is_home(press.last("dm"))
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
async def test_opening_again_does_not_wait(bot, mine, guild_id):
    """간격은 `새로고침` 에만 있다. 방금 받은 값을 다시 쓰는 것은 test_scheduler_fetch 가 본다."""
    for at in (0, 1):
        press = Press("mm:sch:open", guild_id=guild_id, at=at)
        await bot.on_interaction(press)
        assert _is_home(press.last("dm" if guild_id else "edit"))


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


async def _synced(monkeypatch, dev_guild_id):
    """setup_hook 이 올린 명령. 서버 id(글로벌은 None) → (명령 이름들, 부른 때의 트리)."""
    bot = MapleMateBot(deps=object(), dev_guild_id=dev_guild_id)
    uploads: dict = {}

    async def sync(*, guild=None):
        uploads[guild and guild.id] = bot.tree.get_commands(guild=guild)
        return []

    async def no_emojis(client):
        pass

    monkeypatch.setattr(bot.tree, "sync", sync)
    monkeypatch.setattr(core.emojis, "sync", no_emojis)
    monkeypatch.setattr(core, "start_scheduler", lambda bot, deps: object())
    monkeypatch.setattr(core.command_links, "register", lambda commands: None)
    await bot.setup_hook()
    return uploads


async def test_dev_mode_keeps_the_dm_command_global(monkeypatch, bot):
    uploads = await _synced(monkeypatch, 42)
    [only] = uploads[None]
    assert only.name == "스케줄러"
    assert only.allowed_contexts.guild is False
    everything = {c.name for c in bot.tree.get_commands()}
    assert {c.name for c in uploads[42]} == everything - {"스케줄러"}


async def test_production_syncs_everything_globally(monkeypatch, bot):
    uploads = await _synced(monkeypatch, None)
    assert list(uploads) == [None]
    assert {c.name for c in uploads[None]} == {c.name for c in bot.tree.get_commands()}
