"""시작하기 (#106) — 키 등록, 캐릭터 가져오기, 참여 동의. 디스코드·넥슨·DB 는 가짜다.

DB 까지 이은 흐름은 `tests/db/test_onboarding.py` 가 본다.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from types import SimpleNamespace

import discord
import httpx
import pytest
from cryptography.fernet import Fernet

from maple_mate.bot import cooldowns, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.bot.embeds import Mate
from maple_mate.compare import luck_fill
from maple_mate.database.core import make_engine, make_session_factory
from maple_mate.nexon.client import NexonClient
from maple_mate.onboarding import start
from maple_mate.registration import service
from maple_mate.registration.auto_sync import pick_characters
from maple_mate.registration.key_state import KeyState
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import CharacterInfo, KeyRegisterResult
from maple_mate.scheduler import commands as scheduler
from maple_mate.scheduler import home
from maple_mate.security.crypto import KeyCipher
from maple_mate.share.service import KEEP

from .compare_helpers import GUILD_ID, Click, custom_ids, files, labels

KEY = "live_fake0key0for0tests"
REJECTED = f"{texts.START_KEY_REJECTED}\n{texts.START_KEY_RECOPY}"
HOW = "https://maplemate.site/getting-started#api-key"
DEAD = f"{texts.KEY_DEAD_TITLE}\n{texts.KEY_DEAD_GUIDE}"
ME = 9


class Start(Click):
    """시작하기를 누른 가짜 Interaction. 첫 답을 두 번 하면 디스코드처럼 거절한다."""

    def __init__(self, server, user_id=ME, custom_id=None, *, ephemeral=True, **kwargs):
        super().__init__(server, user_id, custom_id, ephemeral=ephemeral, **kwargs)
        self.modals: list = []
        self.response = SimpleNamespace(
            is_done=lambda: bool(self.log or self.modals),
            send_message=self._first("send"),
            edit_message=self._first("change"),
            send_modal=self._modal,
        )

    def _first(self, name):
        record = self._record(name)

        async def call(**kwargs):
            assert not self.log and not self.modals, "첫 답은 한 번뿐이다"
            await record(**kwargs)

        return call

    @property
    def result(self) -> dict:
        """마지막 화면. 그 뒤에 따로 온 안내는 `after` 다."""
        filled = {"send", "change", "edit"}
        shown = [kwargs for name, kwargs in self.log if name in filled]
        return shown[-1] if shown else super().result

    @property
    def after(self) -> list[dict]:
        """화면 뒤에 본인에게만 온 안내."""
        told = [kwargs for name, kwargs in self.log if name == "followup"]
        assert all(kwargs["ephemeral"] is True for kwargs in told)
        return told

    async def _modal(self, modal):
        assert not self.log and not self.modals
        self.modals.append(modal)


class Account:
    """누른 사람의 넥슨 계정과 저장된 것."""

    def __init__(self, server, monkeypatch) -> None:
        self.server = server
        self.characters = [
            {
                "ocid": f"a{i}",
                "character_name": f"내캐릭{i:02}",
                "world_name": "스카니아",
                "character_level": 200 + i,
            }
            for i in range(12)
        ]
        self.saved: list[CharacterInfo] = []
        self.chosen: str | None = None  # 직접 고른 대표
        self.other_account = False  # 다른 계정의 키를 넣는다
        self.verified = 0
        # 키 검증의 (HTTP, 오류 코드) 또는 연결 실패
        self.key_answer: tuple[int, str] | Exception | None = None
        self.list_fails = False
        self.joined: list[tuple[int, int]] = []
        self.invalid = False  # 저장된 키가 무효로 표시됐는지
        self.dies = False  # 목록을 받다가 죽은 키로 드러난다
        self.homes: list[int] = []  # 스케줄러 홈을 본 유저들
        self.home_fails = False
        self.merge_notices: list[list[str]] = []  # 통합 안내를 부른 때까지의 답

        async def answer(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/history/starforce"):
                self.verified += 1
                if isinstance(self.key_answer, Exception):
                    raise self.key_answer
                if self.key_answer:
                    status, code = self.key_answer
                    error = {"name": code, "message": f"bad key {KEY}"}
                    return httpx.Response(status, json={"error": error})
                return httpx.Response(200, json={})
            return await server.nexon._answer(request)

        self.client = NexonClient(
            "app_key",
            throttle=0,
            personal_throttle=0,
            retry_wait=0,
            transport=httpx.MockTransport(answer),
        )
        server.deps.nexon = self.client
        server.deps.cipher = KeyCipher(Fernet.generate_key())

        async def register_key(*, nexon, cipher, session_factory, **kwargs):
            _, error = await service.verify_and_encrypt_key(
                nexon, cipher, kwargs["api_key"]
            )
            if error is None:
                server.has_key.add(kwargs["discord_user_id"])
                self.invalid = False
            return KeyRegisterResult(ok=error is None, error=error)

        async def key_state(session_factory, user_id):
            if self.invalid:
                return KeyState.INVALID
            return KeyState.READY if user_id in server.has_key else KeyState.NONE

        async def show_merge_notice(deps, interaction):
            self.merge_notices.append(interaction.steps)

        async def sync_characters(*, discord_user_id, **kwargs):
            if self.dies:
                self.expire()
                return False
            if self.list_fails:
                return False
            if self.other_account:
                self.chosen = None
            account = service.to_account_characters(self.characters)
            self.saved = [
                CharacterInfo(c.ocid, c.nickname, c.level, i == 0, c.world)
                for i, c in enumerate(pick_characters(account, set()))
            ]
            return True

        async def get_characters(session_factory, user_id):
            return self.saved

        async def has_personal_key(session_factory, user_id):
            return user_id in server.has_key

        async def scheduler_home(deps, user_id, *, bot, fresh=False):
            """내용은 test_scheduler_home 이 본다."""
            if self.home_fails:
                raise RuntimeError
            self.homes.append(user_id)
            refresh = home.button("새로고침", home.REFRESH_ID)
            return home.Screen(discord.Embed(), [refresh], b"png")

        async def join(session_factory, guild_id, user_id, *, achievements, shared):
            self.joined.append((guild_id, user_id))
            self.achievements, self.shared = achievements, shared
            server.join(user_id, 90_000_000)

        async def chosen_representative(session_factory, user_id):
            return self.chosen

        monkeypatch.setattr(service, "chosen_representative", chosen_representative)
        monkeypatch.setattr(service, "register_key", register_key)
        monkeypatch.setattr(service, "get_characters", get_characters)
        monkeypatch.setattr(start, "sync_characters", sync_characters)
        monkeypatch.setattr(service, "has_personal_key", has_personal_key)
        monkeypatch.setattr(home, "home", scheduler_home)
        monkeypatch.setattr(start, "join", join)
        monkeypatch.setattr(start, "key_state", key_state)
        monkeypatch.setattr(home, "key_state", key_state)
        monkeypatch.setattr(start, "show_merge_notice", show_merge_notice)

    def expire(self) -> None:
        self.invalid = True
        self.server.has_key.discard(ME)


@pytest.fixture
async def account(server, monkeypatch):
    start._SUBMIT_COOLDOWN._buckets.clear()
    start._OPEN_COOLDOWN._buckets.clear()
    account = Account(server, monkeypatch)
    yield account
    await account.client.aclose()


async def _press(server, custom_id, **kwargs) -> Start:
    click = Start(server, custom_id=custom_id, **kwargs)
    await start.handle_component(click)
    return click


def _dialog(server, key=KEY, **kwargs) -> Start:
    """입력창 제출. 디스코드가 보내는 데이터뿐이고 입력창 객체는 없다."""
    click = Start(server, custom_id=start.SUBMIT_ID, **kwargs)
    click.type = discord.InteractionType.modal_submit
    box = {"type": 4, "custom_id": "random", "value": key}
    click.data["components"] = [{"type": 18, "component": box}]
    return click


async def _submit(server, key=KEY, **kwargs) -> Start:
    click = _dialog(server, key, **kwargs)
    await start.handle_component(click)
    return click


async def _in_dm(server, custom_id, key=KEY, *, group=False, **kwargs) -> Start:
    """봇 DM 의 버튼이나, 거기서 연 입력창의 제출."""
    click = _dialog(server, key, **{"ephemeral": False, **kwargs})
    click.data["custom_id"] = custom_id
    click.guild = click.guild_id = None
    click.context = discord.app_commands.AppCommandContext(
        dm_channel=not group, private_channel=group
    )
    await start.handle_component(click)
    return click


def _text(message: dict) -> str:
    embed = message["embed"]
    return "\n".join(filter(None, [embed.title, embed.description]))


def _fields(message: dict) -> dict[str, str]:
    return {field.name: field.value for field in message["embed"].fields}


def _links(message: dict) -> list[tuple[str, str]]:
    return [(b.label, b.url) for b in message["view"].children if b.url]


# ── 한 흐름 ─────────────────────────────────────────────────────────────────


async def test_key_to_consent_to_comparison_in_one_message(server, account):
    server.fill(2)
    guide = await _press(server, start.OPEN_ID)
    assert guide.steps == ["change"]
    assert labels(guide.result) == ["API 키 등록", "키 발급 방법", "내 설정"]

    asked = await _press(server, start.KEY_ID)
    assert asked.log == [] and isinstance(asked.modals[0], start.KeyModal)

    submitted = await _submit(server)
    assert submitted.steps == ["change", "edit"]
    first = submitted.log[0][1]
    assert texts.START_LOADING in _text(first) and first["view"] is None
    assert [c.nickname for c in account.saved] == [
        f"내캐릭{i:02}" for i in range(11, 1, -1)
    ]
    consent = submitted.result
    assert [f.filename for f in files(consent)] == ["characters.webp"]
    assert custom_ids(consent) == {
        "참여하기": start.JOIN_ID,
        "나중에": start.LATER_ID,
        "공개되는 정보": None,
        "내 설정": "mm:me:home",
    }
    [more] = [b for b in consent["view"].children if b.url]
    assert more.label == "공개되는 정보"
    assert more.url == "https://maplemate.site/privacy#out"
    assert account.joined == []

    joined = await _press(server, start.JOIN_ID)
    assert account.joined == [(GUILD_ID, ME)]
    assert joined.steps == ["change", "edit", "followup"]
    assert [f.filename for f in files(joined.result)][0].startswith("compare.")
    assert custom_ids(joined.result)["전투력"] == "mm:compare:power:main"


async def test_the_year_of_luck_starts_at_once(server, account, monkeypatch):
    """참여하면 회차를 기다리지 않고 받기 시작한다. 이미 참여한 사람이 키를 바꿔도 같다."""
    started = []
    monkeypatch.setattr(
        luck_fill, "start", lambda deps, uid, **options: started.append((uid, options))
    )
    await _press(server, start.JOIN_ID)  # 키가 없다
    assert started == []
    await _submit(server)
    again = {"again": True}  # 앞 키가 한도에 걸려 멈췄어도 새 키로 시작한다
    assert started == [(ME, again)]
    await _press(server, start.JOIN_ID)
    assert started == [(ME, again), (ME, {})]


@pytest.mark.parametrize("on", [True, False])
async def test_who_did_not_read_about_achievements_joins_with_them_off(
    server, account, on
):
    """`GAME_ACHIEVEMENTS=0` 이면 동의 글에 업적이 없고, 그동안 참여한 사람은 업적 소식이 꺼진 채다."""
    server.deps.config.game_achievements = on
    server.has_key.add(ME)
    consent = (await _press(server, start.OPEN_ID)).result
    assert ("업적" in str(consent["embed"].to_dict())) is on
    await _press(server, start.JOIN_ID)
    assert account.achievements is on


async def test_who_read_about_share_links_joins_with_them_on(server, account):
    """공유 링크가 적힌 동의 화면의 버튼만 `나옴` 으로 참여시킨다 (#369)."""
    server.deps.config.share_links = "1"
    server.has_key.add(ME)
    consent = (await _press(server, start.OPEN_ID)).result
    [(name, text)] = _fields(consent).items()
    assert name == "공유 링크"
    for word in ("캐릭터 이름", "비교 값", "디스코드가 없어도", f"{KEEP.days}일"):
        assert word in text, word
    join = custom_ids(consent)["참여하기"]
    await _press(server, join)
    assert account.joined == [(GUILD_ID, ME)] and account.shared is True


@pytest.mark.parametrize("switch", ["0", "close"])
async def test_who_did_not_read_about_share_links_joins_hidden(server, account, switch):
    """꺼진 동안에는 동의 화면에 공유 링크가 없다. 그 화면을 켠 뒤에 눌러도 읽은 것이 아니다."""
    server.deps.config.share_links = switch
    server.has_key.add(ME)
    consent = (await _press(server, start.OPEN_ID)).result
    assert "공유" not in str(consent["embed"].to_dict())
    server.deps.config.share_links = "1"
    await _press(server, custom_ids(consent)["참여하기"])
    assert account.joined == [(GUILD_ID, ME)] and account.shared is False


async def test_consent_is_what_who_and_how_to_stop(server, account):
    """무엇이 누구에게 보이는지와 끄는 법만 남긴다. 나머지는 `공개되는 정보` 가 여는 처리방침에 있다."""
    server.has_key.add(ME)
    consent = (await _press(server, start.OPEN_ID)).result
    embed = consent["embed"]
    assert embed.title == "이 서버에 내 메이플 기록을 함께 공개할까요?"
    assert embed.description.split("\n") == [
        "레벨, 전투력, 장비, 강화, 업적이 별명과 함께 채널에 올라와요."
        " 채널을 보는 사람은 누구나 볼 수 있고,"
        " 지금까지 이룬 업적도 업적 소식을 켠 친구에게 보여요",
        "언제든 내 설정에서 끄거나 그만둘 수 있어요",
    ]
    assert embed.fields == [] and embed.thumbnail.url is None


@pytest.mark.parametrize(
    "words",
    [
        ["서버 별명", "캐릭터의 모습", "레벨과 경험치", "경험치 그래프", "유니온 레벨"],
        ["전투력", "별, 추옵, 작, 잠재", "강화 운과 강화·성공 횟수"],
        ["성공, 파괴, 레전드리를 몇 번 만에"],
        ["대표가 아닌 캐릭터", "계정의 모든 캐릭터를 합친 값"],
        ["보스 첫 격파와 1인 격파", "해방", "이 서버에서 몇 번째인지"],
        ["업적 소식을 꺼도", "이름 없이"],
    ],
)
def test_the_privacy_page_has_everything_the_consent_leaves_out(words):
    page = Path(__file__).resolve().parents[1] / "site/content/privacy.mdx"
    text = page.read_text(encoding="utf-8")
    out = text.split("[#out]")[1].split("\n## ")[0]
    assert [word for word in words if word not in out] == []


async def test_the_guide_has_every_step_to_get_a_key(server, account):
    guide = (await _press(server, start.OPEN_ID)).result
    outside, here = _fields(guide).items()
    assert outside[0] == "넥슨 사이트에서 키 발급" and here[0] == "여기에 붙여 넣기"
    assert re.findall(r"^\d", outside[1], re.M) == ["1", "2", "3"]
    assert outside[1].endswith("\n\n등록할 때 적을 내용은 키 발급 방법에 있어요")
    assert here[1] == "4. 복사한 키를 `API 키 등록`에 붙여 넣기"
    assert _links(guide) == [("키 발급 방법", HOW)]
    assert guide["embed"].thumbnail.url is None


async def test_later_keeps_me_out(server, account):
    server.has_key.add(ME)
    later = await _press(server, start.LATER_ID)
    assert account.joined == []
    assert custom_ids(later.result) == {"참여하기": start.OPEN_ID}
    assert files(later.result) == [] and later.result["attachments"] == []


async def test_a_user_with_a_key_only_consents_in_a_new_server(server, account):
    server.has_key.add(ME)
    opened = await _press(server, start.OPEN_ID)
    assert opened.modals == [] and account.verified == 0
    assert start.JOIN_ID in custom_ids(opened.result).values()


async def test_a_participant_goes_straight_to_the_comparison(server, account):
    server.fill(3)
    server.join(ME, 90_000_000)
    opened = await _press(server, start.OPEN_ID)
    assert opened.steps[0] == "change" and opened.steps[-1] == "edit"
    assert custom_ids(opened.result)["전투력"] == "mm:compare:power:main"
    # 키를 바꾼 참여자도 같다.
    submitted = await _submit(server)
    assert custom_ids(submitted.result)["전투력"] == "mm:compare:power:main"


# ── 어디에 답하나 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("step", ["open", "join", "later"])
@pytest.mark.parametrize("has_key", [True, False])
async def test_a_public_message_is_never_changed(server, account, step, has_key):
    if has_key:
        server.has_key.add(ME)
    click = await _press(server, f"mm:start:{step}", ephemeral=False)
    assert click.steps[0] == "send" and click.log[0][1]["ephemeral"] is True
    # 방금 보낸 본인만 보는 메시지. 참여한 뒤의 안내도 본인만 본다
    assert set(click.steps[1:]) <= {"edit", "followup"}
    assert len(click.after) <= 1


async def test_old_messages_in_the_flow_lose_their_picture(server, account):
    """그림이 붙은 동의 화면에서 넘어가면 그림도 지운다."""
    server.has_key.add(ME)
    for custom_id in (start.LATER_ID, start.JOIN_ID):
        click = await _press(server, custom_id)
        assert click.log[0][1]["attachments"] == []


async def test_the_dialog_opens_before_any_lookup(server, account):
    click = Start(server, custom_id=start.KEY_ID)
    click.client = SimpleNamespace(deps=None)  # DB·넥슨을 쓰면 실패한다
    await start.handle_component(click)
    [modal] = click.modals
    assert modal.timeout is not None
    [label] = modal.to_dict()["components"]
    assert label["description"] == texts.START_KEY_SAFE
    assert len(label["description"]) <= 100  # 디스코드 상한


# ── 누가, 어디서 ────────────────────────────────────────────────────────────


async def test_nothing_happens_outside_a_server_with_the_bot(server, account):
    server.has_key.add(ME)
    # 봇 DM 에는 참여할 서버가 없다
    for custom_id in (start.JOIN_ID, start.JOIN_SHARED_ID, start.LATER_ID):
        assert (await _in_dm(server, custom_id)).log == []
    for custom_id in start._STEPS:  # 그룹 DM 은 다른 사람이 함께 본다
        grouped = await _in_dm(server, custom_id, group=True)
        assert grouped.log == grouped.modals == []
    for custom_id in (start.OPEN_ID, start.JOIN_ID, start.SUBMIT_ID, start.KEY_ID):
        uninvited = _dialog(server)
        uninvited.data["custom_id"] = custom_id
        uninvited.is_user_integration = lambda: True
        uninvited.is_guild_integration = lambda: False
        await start.handle_component(uninvited)
        assert uninvited.log == uninvited.modals == []
    assert account.joined == [] and account.verified == 0


async def test_joining_needs_a_key(server, account):
    click = await _press(server, start.JOIN_ID)
    assert account.joined == [] and "API 키 등록" in labels(click.result)


async def test_only_known_steps_are_handled(server, account):
    for custom_id in ("mm:start:", "mm:start:join:5", "mm:compare:power:main", ""):
        click = await _press(server, custom_id)
        assert click.log == [] and click.modals == []


async def test_a_dialog_left_open_still_works(server, account):
    """입력창의 제한 시간이 지났거나 봇이 재시작하면 제출 데이터만 온다."""
    bot = MapleMateBot(deps=server.deps, dev_guild_id=None)
    click = _dialog(server)
    await bot.on_interaction(click)
    assert start.JOIN_ID in custom_ids(click.result).values()
    assert account.verified == 1
    unknown = _dialog(server)
    unknown.data["custom_id"] = "random0modal0id"  # 다른 입력창은 건드리지 않는다
    await bot.on_interaction(unknown)
    assert unknown.log == []


async def test_a_submit_is_handled_once(server, account):
    """제한 시간 안의 제출은 discord.py 가 입력창에도 넘긴다. 거기서는 아무것도 하지 않는다."""
    [modal] = (await _press(server, start.KEY_ID)).modals
    assert modal.custom_id == start.SUBMIT_ID
    assert type(modal).on_submit is discord.ui.Modal.on_submit


async def test_the_bot_routes_start_buttons(server, account):
    bot = MapleMateBot(deps=server.deps, dev_guild_id=None)
    click = Start(server, custom_id=start.OPEN_ID)
    await bot.on_interaction(click)
    assert click.steps == ["change"]


def test_start_button_for_other_screens():
    button = start.start_button()
    assert (button.label, button.custom_id) == ("시작하기", "mm:start:open")
    assert button.style is discord.ButtonStyle.primary
    assert start.start_button("참여하기").label == "참여하기"


# ── 실패 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("key", "answer", "text"),
    [
        (KEY, (400, "OPENAPI00005"), REJECTED),
        (KEY, (403, "OPENAPI00002"), REJECTED),
        (f"{KEY} x", None, REJECTED),
        ("", None, REJECTED),
        (None, None, REJECTED),
        (KEY, (500, "OPENAPI00001"), texts.START_KEY_UNCHECKED),
        (KEY, (503, "OPENAPI00010"), texts.START_KEY_UNCHECKED),
        (KEY, httpx.ConnectError("x"), texts.START_KEY_UNCHECKED),
    ],
)
async def test_a_key_that_was_not_saved(server, account, caplog, key, answer, text):
    caplog.set_level(logging.DEBUG)
    account.key_answer = answer
    shown = (await _submit(server, key)).result
    assert _text(shown) == text
    [again, *links] = shown["view"].children
    assert (again.label, again.custom_id) == ("다시 입력", start.KEY_ID)
    wanted = [HOW] if text == REJECTED else []
    assert [link.url for link in links] == wanted
    assert ME not in server.has_key and account.saved == []
    assert KEY not in caplog.text and KEY not in str(shown["embed"].to_dict())


async def test_a_submit_without_a_text_box_is_a_wrong_key(server, account):
    for components in (None, [], [{"type": 18}], [{"type": 18, "component": None}]):
        start._SUBMIT_COOLDOWN._buckets.clear()
        click = _dialog(server)
        click.data["components"] = components
        await start.handle_component(click)
        assert _text(click.result) == REJECTED
    assert account.verified == 0


async def test_the_key_stays_out_of_logs_and_answers(server, account, caplog):
    caplog.set_level(logging.DEBUG)
    click = await _submit(server)
    shown = "".join(str(m["embed"].to_dict()) for _, m in click.log)
    assert KEY not in shown and KEY not in caplog.text


async def test_a_database_error_ends_with_a_retry(server, account, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.undo()  # 진짜 register_key 가 닿지 않는 DB 를 부른다
    engine = make_engine("postgresql://u:fake0db0password@127.0.0.1:1/db")
    server.deps.session_factory = make_session_factory(engine)
    submitted = await _submit(server)
    opened = await _press(server, start.OPEN_ID)  # 첫 답 전에 난 오류도 같다
    for click in (submitted, opened):
        assert _text(click.result) == texts.BROKEN
        assert custom_ids(click.result) == {"다시 시도": start.OPEN_ID}
    assert submitted.steps == ["change", "edit"] and opened.steps == ["change"]
    for secret in (KEY, "fake0db0password"):
        assert secret not in caplog.text


def _waiting(click: Start) -> bool:
    return "잠시 뒤에 다시 눌러 주세요" in _text(click.result)


def _wrong_key(account) -> None:
    account.key_answer = 400, "OPENAPI00005"


async def test_wrong_keys_in_a_row_wait_longer(server, account):
    """세 번까지는 바로 다시 넣는다. 그 뒤로는 틀릴 때마다 더 오래 쉰다."""
    _wrong_key(account)
    for turn in range(3):
        click = await _submit(server, at=turn * 6)
        assert _text(click.result) == REJECTED
    assert _waiting(held := await _submit(server, at=70))
    assert custom_ids(held.result) == {"다시 시도": start.KEY_ID}
    assert account.verified == 3
    assert _text((await _submit(server, at=73)).result) == REJECTED
    assert _waiting(await _submit(server, at=73 + 119))
    account.key_answer = None  # 맞는 키를 넣으면 처음부터 센다
    assert not _waiting(await _submit(server, at=73 + 121))
    _wrong_key(account)
    for turn in range(3):
        click = await _submit(server, at=300 + turn * 6)
        assert _text(click.result) == REJECTED


async def test_only_keys_nexon_refused_are_counted(server, account):
    """잘못 붙여 넣은 글과 넥슨 장애로는 오래 기다리지 않는다."""
    account.key_answer = 500, "OPENAPI00001"
    for turn in range(4):
        shown = await _submit(server, at=turn * 30)
        assert texts.START_KEY_UNCHECKED in _text(shown.result)
        pasted = await _submit(server, "공백 있는 글", at=turn * 30 + 15)
        assert _text(pasted.result) == REJECTED
    account.key_answer = None
    assert not _waiting(await _submit(server, at=120))


async def test_the_wrong_ones_are_forgotten_after_a_while(server, account):
    _wrong_key(account)
    for turn in range(3):
        await _submit(server, at=turn * 6)
    await _submit(server, user_id=77, at=4000)
    assert set(start._wrong) == {77}


async def test_a_few_people_do_not_use_up_the_server(server, account):
    """세 사람이 쉬지 않고 넣어도 다른 친구가 등록한다. 한 사람의 몫은 서버를 옮겨도 하나다."""
    account.key_answer = 500, "OPENAPI00001"
    for second in range(0, 60, 5):
        for user_id in (71, 72, 73):
            click = _dialog(server, user_id=user_id, at=second)
            click.guild_id = GUILD_ID if second < 30 else 2
            await start.handle_component(click)
    assert account.verified == 3 * 5
    account.key_answer = None
    assert not _waiting(await _submit(server, at=59))


async def test_a_long_line_of_pictures_is_a_wait(server, account, monkeypatch):
    async def crowded(*args, **kwargs):
        raise cooldowns.TooSoon(5.0)

    monkeypatch.setattr(start, "render_list", crowded)
    click = await _submit(server)
    assert _waiting(click) and custom_ids(click.result) == {"다시 시도": start.OPEN_ID}


async def test_a_key_of_another_account_says_the_representative_is_automatic(
    server, account
):
    account.chosen = "a3"
    kept = await _submit(server)
    assert kept.after == [] and account.chosen == "a3"
    account.other_account = True
    changed = await _submit(server, at=10)
    [told] = changed.after
    assert told["embed"].description == texts.START_OTHER_ACCOUNT
    assert (await _submit(server, at=20)).after == []  # 고른 적이 없으면 알릴 것이 없다


async def test_a_message_i_closed_is_not_an_error(server, account):
    server.has_key.add(ME)
    click = Start(server, custom_id=start.OPEN_ID)

    async def gone(**kwargs):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "x")

    click.edit_original_response = gone
    await start.handle_component(click)
    assert click.steps == ["change"]


async def test_without_the_character_list_the_key_still_counts(server, account):
    account.list_fails = True
    failed = (await _submit(server)).result
    assert _text(failed) == texts.START_NO_LIST and files(failed) == []
    assert custom_ids(failed) == {"다시 시도": start.OPEN_ID}  # 참여는 아직 묻지 않는다
    assert ME in server.has_key
    account.list_fails = False
    again = await _press(server, start.OPEN_ID)  # 다시 열면 한 번 더 가져온다
    assert len(account.saved) == 10 and len(files(again.result)) == 1
    assert start.JOIN_ID in custom_ids(again.result).values()


async def test_a_new_key_keeps_the_characters_when_the_list_fails(server, account):
    await _submit(server)
    start._SUBMIT_COOLDOWN._buckets.clear()
    account.list_fails = True
    shown = (await _submit(server)).result
    assert start.JOIN_ID in custom_ids(shown).values() and len(files(shown)) == 1


@pytest.mark.parametrize("joined", [False, True])
async def test_an_account_without_characters(server, account, joined):
    if joined:
        server.fill(2)
        server.join(ME, 90_000_000)
    characters, account.characters = account.characters, []
    submitted = await _submit(server)
    opened = await _press(server, start.OPEN_ID)
    for click in (submitted, opened):
        assert _text(click.result) == texts.START_NO_CHARACTER
        assert custom_ids(click.result) == {
            "다시 불러오기": start.OPEN_ID,
            "다른 키 입력": start.KEY_ID,
        }
        assert files(click.result) == []
    assert ME in server.has_key and account.joined == []

    account.characters = characters
    start._OPEN_COOLDOWN._buckets.clear()
    again = (await _press(server, start.OPEN_ID)).result
    assert ("전투력" if joined else "참여하기") in custom_ids(again)
    assert len(files(again)) == 1


async def test_characters_in_many_worlds(server, account):
    """월드를 가리지 않고 레벨 상위 10개. 무엇을 가져왔는지는 작은 한 줄로 알린다."""
    worlds = ("스카니아", "루나", "챌린저스", "챌린저스2")
    account.characters = [
        {
            "ocid": f"w{i}",
            "character_name": f"월드{i:02}",
            "world_name": worlds[i % 4],
            "character_level": 200 + i,
        }
        for i in range(14)
    ]
    consent = (await _submit(server)).result
    assert [c.level for c in account.saved] == list(range(213, 203, -1))
    assert {c.world for c in account.saved} == set(worlds)
    assert len(files(consent)) == 1 and start.JOIN_ID in custom_ids(consent).values()
    both = f"{texts.START_TWO_WORLDS} · {texts.START_TOP_LEVELS}"
    assert consent["embed"].footer.text == both


@pytest.mark.parametrize(
    ("count", "world", "line"),
    [
        (9, "스카니아", None),
        (10, "스카니아", texts.START_TOP_LEVELS),
        (2, "챌린저스", texts.START_TWO_WORLDS),
    ],
)
async def test_the_line_under_the_consent(server, account, count, world, line):
    account.characters = account.characters[:count]
    account.characters[0]["world_name"] = world
    consent = (await _submit(server)).result
    assert consent["embed"].footer.text == line


async def test_saved_characters_are_not_fetched_again(server, account):
    await _submit(server)
    saved, account.list_fails = account.saved, True
    await _press(server, start.OPEN_ID)
    assert account.saved is saved


async def test_repeated_presses_wait(server, account):
    await _submit(server)
    submitted = await _submit(server, at=2)
    assert "잠시 뒤에 다시 눌러 주세요" in _text(submitted.result)
    assert custom_ids(submitted.result) == {"다시 시도": start.KEY_ID}
    assert account.verified == 1
    await _press(server, start.OPEN_ID, at=2)
    opened = await _press(server, start.OPEN_ID, at=4)
    assert opened.steps == ["change"]
    assert custom_ids(opened.result) == {"다시 시도": start.OPEN_ID}
    assert (await _press(server, start.OPEN_ID, at=20)).steps == ["change", "edit"]


async def test_a_comparison_that_fails_after_joining_can_be_retried(server, account):
    server.has_key.add(ME)
    server.nexon.fail[f"o{ME}"] = "OPENAPI00001"
    joined = await _press(server, start.JOIN_ID)
    assert account.joined and custom_ids(joined.result) == {"다시 시도": start.JOIN_ID}
    assert [custom_ids(told) for told in joined.after] == [NEXT]  # 안내는 그대로 온다
    # 입력창 제출에서 이어졌으면 누른 버튼이 없다. 비교의 첫 화면을 다시 연다.
    submitted = await _submit(server)
    assert custom_ids(submitted.result) == {"다시 시도": "mm:retry:compare:power:-"}


# ── 참여한 뒤의 안내 (#273, #281) ───────────────────────────────────────────

NEXT = {"DM에서 스케줄러 열기": "mm:sch:open", "내 설정": "mm:me:home"}
SCHEDULER = (
    "스케줄러",
    "내 모든 캐릭터의 남은 일일·주간·보스를 모아 보고, 매일 알림도 받을 수 있어요",
)
SETTINGS = (
    "내 설정",
    "대표 캐릭터, 알림, 참여를 바꾸는 곳이고, 아무나 우클릭한 뒤 앱의 `메이트 설정`으로도 열려요",
)
NO_CHANNEL = (
    "소식 채널",
    "서버 관리 권한이 있는 분이 채널을 고르면 그때부터 소식이 올라와요",
)
PICK = {"메뉴": "mm:server:news", "소식 없이 쓰기": "mm:server:quiet"}


def _said(message: dict) -> list[tuple[str, str]]:
    """칸마다 (제목, 글). 칸 밖의 글은 없다."""
    assert _text(message) == ""
    return [(field.name, field.value) for field in message["embed"].fields]


@pytest.mark.parametrize("friends", [0, 2, 8])
async def test_joining_ends_with_what_to_do_next(server, account, friends):
    server.fill(friends)
    server.has_key.add(ME)
    joined = await _press(server, start.JOIN_ID)
    [told] = joined.after
    assert _said(told) == [SCHEDULER, SETTINGS] and custom_ids(told) == NEXT
    assert told["embed"].thumbnail.url == Mate.CHEER.value
    styles = [button.style for button in told["view"].children]
    blue, grey = discord.ButtonStyle.primary, discord.ButtonStyle.secondary
    assert styles == [blue, grey]
    assert files(joined.result) and "내 설정" not in labels(joined.result)


@pytest.mark.parametrize("on", [True, False])
async def test_who_has_the_alert_on_only_hears_about_settings(server, account, on):
    server.has_key.add(ME)
    server.alerts[ME] = on
    [told] = (await _press(server, start.JOIN_ID)).after
    assert _said(told) == ([SETTINGS] if on else [SCHEDULER, SETTINGS])
    assert custom_ids(told) == ({"내 설정": "mm:me:home"} if on else NEXT)


async def test_without_a_news_channel_a_member_and_a_manager_hear_different_things(
    server, account
):
    server.unset = True
    server.has_key |= {ME, 30}
    [told] = (await _press(server, start.JOIN_ID)).after
    assert _said(told) == [NO_CHANNEL, SCHEDULER, SETTINGS]
    assert custom_ids(told) == NEXT
    [told] = (await _press(server, start.JOIN_ID, user_id=30, manager=True)).after
    assert _text(told) == texts.SERVER_NEWS_UNSET
    assert custom_ids(told) == PICK  # 안내는 한 장뿐이다


async def test_a_member_who_presses_again_hears_nothing(server, account):
    server.fill(1)
    server.unset = True
    server.join(ME, 1)
    for step in (start.JOIN_ID, start.OPEN_ID):
        assert (await _press(server, step, manager=True)).after == []


async def test_who_closed_the_card_hears_nothing_more(server, account, monkeypatch):
    async def closed(deps, interaction):
        raise discord.NotFound(SimpleNamespace(status=404, reason=""), "")

    server.has_key.add(ME)
    monkeypatch.setattr(start, "after_join", closed)
    assert (await _press(server, start.JOIN_ID)).after == []


# ── 비교에서 오는 길 ────────────────────────────────────────────────────────


async def test_comparison_notices_lead_here(server, account):
    from maple_mate.compare import commands as compare

    server.fill(2)
    server.has_key.add(50)
    for user_id, label in ((99, "시작하기"), (50, "참여하기")):
        click = Click(server, user_id)
        await compare.handle_compare(server.deps, click)
        assert custom_ids(click.result) == {label: start.OPEN_ID}


async def test_no_character_notice_fetches_again(server, account):
    from maple_mate.compare import commands as compare

    server.has_key.add(ME)
    await start.join(None, GUILD_ID, ME, achievements=True, shared=False)
    server.targets[Realm.MAIN].clear()

    async def standing(*_):
        return compare.gate.people.Standing.READY

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(compare.gate.people, "standing", standing)
        click = Click(server, ME)
        await compare.handle_compare(server.deps, click)
        assert _text(click.result) == texts.COMPARE_NO_CHARACTER
        assert custom_ids(click.result) == {"다시 시도": start.OPEN_ID}
        await _press(server, start.OPEN_ID)
    assert len(account.saved) == 10


# ── 더는 동작하지 않는 키 (#109) ────────────────────────────────────────────

_AGAIN = {"키 다시 등록": "mm:start:key", "키 발급 방법": None}


@pytest.mark.parametrize("custom_id", [start.OPEN_ID, start.JOIN_ID])
@pytest.mark.parametrize("ephemeral", [True, False])
async def test_a_dead_key_asks_for_a_new_one(server, account, custom_id, ephemeral):
    account.expire()
    click = await _press(server, custom_id, ephemeral=ephemeral)
    assert _text(click.result) == DEAD
    assert custom_ids(click.result) == _AGAIN
    assert _links(click.result) == [("키 발급 방법", HOW)]
    assert click.steps == ["change" if ephemeral else "send"]
    assert ephemeral or click.result["ephemeral"] is True
    assert account.joined == [] and server.nexon.total == 0


async def test_a_key_that_dies_while_loading_is_not_blamed_on_nexon(server, account):
    account.dies = True
    server.has_key.add(ME)
    opened = await _press(server, start.OPEN_ID)
    submitted = await _submit(server)
    for click in (opened, submitted):
        assert _text(click.result) == DEAD
        assert custom_ids(click.result) == _AGAIN


async def test_a_new_key_brings_a_participant_back(server, account):
    server.fill(2)
    server.join(ME, 90_000_000)
    account.expire()
    shown = (await _submit(server)).result
    assert custom_ids(shown)["전투력"] == "mm:compare:power:main"  # 다시 묻지 않는다


async def test_the_merge_notice_follows_the_screen(server, account):
    server.has_key.add(ME)
    await _press(server, start.OPEN_ID)
    assert account.merge_notices == [["change", "edit"]]
    account.expire()
    await _press(server, start.OPEN_ID)
    assert len(account.merge_notices) == 1


# ── 서버마다의 한도 (#142) ──────────────────────────────────────────────────


@pytest.fixture
def undrawn(monkeypatch):
    async def render_list(*args):
        return b"png"

    monkeypatch.setattr(start, "render_list", render_list)


async def test_a_server_can_not_submit_keys_without_end(server, account, undrawn):
    for user_id in range(100, 130):
        click = await _submit(server, user_id=user_id)
        assert start.JOIN_ID in custom_ids(click.result).values()
    checked, account.saved = account.verified, []
    held = await _submit(server, user_id=130, at=1)
    assert held.steps == ["change"] and "잠시 뒤에" in _text(held.result)
    assert custom_ids(held.result) == {"다시 시도": start.KEY_ID}
    assert account.verified == checked and account.saved == []
    assert 130 not in server.has_key
    later = await _submit(server, user_id=130, at=61)
    assert start.JOIN_ID in custom_ids(later.result).values()


async def test_a_server_can_not_open_the_start_without_end(server, account, undrawn):
    server.has_key |= {*range(100, 131)}
    for user_id in range(100, 130):
        click = await _press(server, start.OPEN_ID, user_id=user_id)
        assert start.JOIN_ID in custom_ids(click.result).values()
    held = await _press(server, start.OPEN_ID, user_id=130, at=1)
    assert held.steps == ["change"] and "잠시 뒤에" in _text(held.result)
    assert custom_ids(held.result) == {"다시 시도": start.OPEN_ID}


async def test_one_person_does_not_keep_others_from_starting(server, account, undrawn):
    """한 사람이 1분 내내 누르고 넣어도 다른 사람은 바로 시작한다."""
    account.key_answer = 400, "OPENAPI00005"
    server.has_key.add(ME)
    for second in range(60):
        await _submit(server, at=second)
        await _press(server, start.OPEN_ID, at=second)
    account.key_answer = None
    friend = await _submit(server, user_id=100, at=59)
    assert start.JOIN_ID in custom_ids(friend.result).values()
    opened = await _press(server, start.OPEN_ID, user_id=100, at=59)
    assert start.JOIN_ID in custom_ids(opened.result).values()


# ── 봇 DM — 스케줄러의 시작 (#185) ──────────────────────────────────────────

_HOME = {"새로고침": "mm:sch:refresh"}


async def test_the_dialog_opens_in_the_bot_dm_before_any_lookup(server, account):
    server.deps.session_factory = server.deps.nexon = None
    click = await _in_dm(server, start.KEY_ID)
    assert isinstance(click.modals[0], start.KeyModal) and click.log == []


async def test_a_key_in_the_bot_dm_leads_to_the_scheduler(server, account, caplog):
    """참여를 묻지 않는다. 누른 메시지는 두고 새 메시지 하나가 홈으로 바뀐다."""
    caplog.set_level(logging.DEBUG)
    click = await _in_dm(server, start.SUBMIT_ID)
    assert click.steps == ["send", "edit"]
    first = click.log[0][1]
    assert first["ephemeral"] is False and texts.START_LOADING in _text(first)
    assert click.result["content"] == "캐릭터 10개를 가져왔어요"
    assert custom_ids(click.result) == _HOME and len(files(click.result)) == 1
    assert account.homes == [ME] and account.joined == []
    shown = str([(m.get("content"), m["embed"].to_dict()) for _, m in click.log])
    assert KEY not in shown and KEY not in caplog.text


async def test_opening_in_the_bot_dm(server, account):
    """키가 있으면 다 된 것이다. 참여는 보지 않는다."""
    guide = await _in_dm(server, start.OPEN_ID)
    assert _text(guide.result).startswith(texts.SCHEDULER_START_TITLE)
    assert guide.steps == ["send"] and guide.result["ephemeral"] is False
    server.has_key.add(ME)
    fetched = await _in_dm(server, start.OPEN_ID, at=10)
    assert fetched.result["content"] == "캐릭터 10개를 가져왔어요"
    opened = await _in_dm(server, start.OPEN_ID, at=20)
    assert opened.result["content"] is None  # 이번에는 가져오지 않았다
    assert custom_ids(opened.result) == _HOME
    assert account.joined == []


async def test_a_wrong_key_in_the_bot_dm_can_be_typed_again(server, account):
    account.key_answer = (400, "OPENAPI00005")
    rejected = await _in_dm(server, start.SUBMIT_ID)
    assert _text(rejected.result) == REJECTED
    assert custom_ids(rejected.result)["다시 입력"] == start.KEY_ID
    assert _links(rejected.result) == [("키 발급 방법", HOW)]
    assert ME not in server.has_key and account.homes == []
    account.key_answer = None
    again = await _in_dm(server, start.SUBMIT_ID, at=10)
    assert custom_ids(again.result) == _HOME


async def test_only_a_saved_key_forgets_the_values_at_hand(
    server, account, monkeypatch
):
    """확인하지 못한 키를 넣었다고 장애 때 쓸 값이 사라지지 않는다 (#186)."""
    forgotten = []
    monkeypatch.setattr(start.fetch, "forget", forgotten.append)
    account.key_answer = (503, "OPENAPI00010")
    await _in_dm(server, start.SUBMIT_ID)
    assert forgotten == []
    account.key_answer = None
    await _in_dm(server, start.SUBMIT_ID, at=10)
    assert forgotten == [ME]


async def test_a_key_that_dies_in_the_bot_dm(server, account):
    account.dies = True
    click = await _in_dm(server, start.SUBMIT_ID)
    assert _text(click.result) == DEAD
    assert custom_ids(click.result) == _AGAIN


async def test_without_characters_the_bot_dm_says_why(server, account):
    account.list_fails = True
    failed = (await _in_dm(server, start.SUBMIT_ID)).result
    assert _text(failed) == texts.START_NO_LIST
    assert custom_ids(failed) == {"다시 시도": start.OPEN_ID}
    account.list_fails, account.characters = False, []
    empty = (await _in_dm(server, start.OPEN_ID)).result
    assert _text(empty) == texts.START_NO_CHARACTER
    assert "다시 불러오기" in custom_ids(empty)


async def test_a_failed_list_keeps_the_saved_characters(server, account):
    await _in_dm(server, start.SUBMIT_ID)
    account.list_fails = True
    click = await _in_dm(server, start.SUBMIT_ID, at=10)
    assert custom_ids(click.result) == _HOME
    assert click.result["content"] is None  # 가져왔다고 하지 않는다


async def test_too_soon_in_the_bot_dm_is_only_for_me(server, account):
    """안내에서 다시 누른 것은 안내를 바꾸지 않고 새 일반 메시지로 답한다."""
    await _in_dm(server, start.SUBMIT_ID)
    soon = await _in_dm(server, start.SUBMIT_ID, at=2)
    assert "잠시 뒤에 다시 눌러 주세요" in _text(soon.result)
    assert soon.steps == ["send"] and soon.result["ephemeral"] is True
    assert account.verified == 1
    again = await _in_dm(server, start.SUBMIT_ID, at=20, ephemeral=True)
    assert again.steps == ["send", "edit"] and again.log[0][1]["ephemeral"] is False


async def test_a_failure_in_the_bot_dm_can_be_retried_there(
    server, account, monkeypatch
):
    account.home_fails = True
    click = await _in_dm(server, start.SUBMIT_ID)
    assert _text(click.result) == texts.BROKEN
    assert custom_ids(click.result) == {"다시 시도": home.HOME_ID}  # 키는 저장됐다

    async def broken(**kwargs):
        raise RuntimeError

    monkeypatch.setattr(service, "register_key", broken)
    click = await _in_dm(server, start.SUBMIT_ID, at=10)
    assert _text(click.result) == texts.BROKEN
    assert custom_ids(click.result) == {"다시 시도": start.OPEN_ID}


async def test_opening_shares_the_interval_with_the_scheduler(server, account):
    """키가 없어도 누를 때마다 새 메시지가 오므로 `/스케줄러` 와 함께 5초에 하나만 연다 (#142)."""
    opened = await _in_dm(server, start.OPEN_ID)
    assert opened.result["ephemeral"] is False
    held = await _in_dm(server, start.OPEN_ID, at=2)
    assert held.steps == ["send"] and held.result["ephemeral"] is True
    assert custom_ids(held.result) == {"다시 시도": start.OPEN_ID}
    other = await _in_dm(server, scheduler.OPEN_ID, at=4)  # 시작하기는 받지 않는다
    await scheduler.handle_component(other)
    assert other.steps == ["send"] and other.result["ephemeral"] is True
    assert account.homes == []
    later = await _in_dm(server, start.OPEN_ID, at=6)
    assert later.result["ephemeral"] is False


async def test_people_in_the_bot_dm_do_not_share_the_limit(server, account):
    for user_id in range(100, 135):
        for custom_id in (start.SUBMIT_ID, start.OPEN_ID):
            click = await _in_dm(server, custom_id, user_id=user_id)
            assert custom_ids(click.result) == _HOME
