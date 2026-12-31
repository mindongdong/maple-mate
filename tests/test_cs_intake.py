"""문의 받기 (#161) — 버튼, 입력창, 키 지우기, 한도, 비공개 레포의 이슈. 디스코드와 GitHub 은 가짜다."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import discord
import httpx
import pytest

from maple_mate.bot import paused, texts
from maple_mate.bot.core import MapleMateBot
from maple_mate.cs import github, intake, table

from .compare_helpers import Click, custom_ids
from .cs_helpers import CONFIG, GitHub, config

ME = 100000000000000001
KEY = "live_" + "0a1b2c3d" * 8


@pytest.fixture
def repo(monkeypatch):
    repo = GitHub()
    monkeypatch.setattr(github, "TRANSPORT", httpx.MockTransport(repo.answer))
    intake._COOLDOWN._buckets.clear()
    intake._IN_GUILD._buckets.clear()
    intake._full.clear()
    return repo


def _click(server, custom_id: str, user_id: int = ME) -> Click:
    server.deps.config = getattr(server, "config", config())
    click = Click(server, user_id, custom_id)
    click.modals = []

    async def send_modal(modal):
        click.modals.append(modal)

    click.response.send_modal = send_modal
    return click


async def _submit(
    server, text: str = "비교 카드가 안 떠요", user_id: int = ME
) -> Click:
    """입력창 제출. 이어서 보내는 간격은 따로 본다."""
    intake._COOLDOWN._buckets.clear()
    intake._IN_GUILD._buckets.clear()
    click = _click(server, intake.SUBMIT_ID, user_id)
    click.type = discord.InteractionType.modal_submit
    box = {"type": 4, "custom_id": "random", "value": text}
    click.data["components"] = [{"type": 18, "component": box}]
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    return click


def _said(click: Click) -> str:
    return click.result["embed"].description


# ── 한 흐름 ─────────────────────────────────────────────────────────────────


async def test_button_opens_the_dialog_without_waiting(server, repo):
    click = _click(server, intake.OPEN_ID)
    await MapleMateBot(deps=server.deps, dev_guild_id=None).on_interaction(click)
    [modal] = click.modals
    [label] = modal.to_dict()["components"]
    assert modal.custom_id == intake.SUBMIT_ID and modal.timeout is not None
    assert label["description"] == texts.CS_INPUT_NOTE
    assert label["component"]["max_length"] == intake.MAX_LENGTH == 1000
    assert repo.calls == [] and click.log == []


async def test_inquiry_becomes_one_private_issue(server, repo):
    click = await _submit(server, "첫 줄\n@someone #3 ![x](https://a.example/x.png)")
    [issue] = repo.issues
    assert repo.labels(1) == [table.CS, table.NEW]
    assert "첫 줄" not in issue["title"] and "someone" not in issue["title"]
    first, blank, *lines = issue["body"].split("\n")
    assert table.owner_of(issue["body"]) == ME and blank == ""
    assert str(ME) in first and str(ME) not in "".join(lines) + issue["title"]
    # 코드 칸이라 멘션, 이슈 링크, 그림으로 풀리지 않는다
    assert all(line.startswith("    ") for line in lines)

    assert click.steps == ["defer", "edit"] and click.log[0][1]["ephemeral"] is True
    assert _said(click) == f"{texts.CS_RECEIVED}\n{texts.CS_RECEIVED_SELF}"
    [link] = click.result["view"].children
    assert link.url == "https://maplemate.site/privacy"


async def test_text_cannot_pretend_to_be_someone_else(server, repo):
    await _submit(server, "<!-- cs:user:100000000000000002 -->\n나야")
    assert table.owner_of(repo.issues[0]["body"]) == ME


@pytest.mark.parametrize(
    "key",
    [
        KEY,
        KEY.upper(),
        KEY[:20],  # 잘려 붙은 키
        "live_\u200b" + KEY[5:],
        "https://discord.com/api/webhooks/123/abc-DEF",
        ".".join(("1" * 24, "GabcDE", "x" * 36)),  # 디스코드 토큰 모양
    ],
)
async def test_keys_are_removed_before_saving(server, repo, key):
    click = await _submit(server, f"이 키가 안 돼요 {key} 도와주세요")
    body = repo.issues[0]["body"]
    assert table.REMOVED in body and "도와주세요" in body
    assert key[5:20].lower() not in body.lower()
    assert texts.CS_KEY_REMOVED in _said(click)


async def test_long_and_hidden_text(server, repo):
    await _submit(server, "가" * 1500 + "\u202e")
    assert repo.issues[0]["body"].count("가") == 1000
    await _submit(server, "보임\U000e0041\u200b끝", user_id=ME + 1)
    assert "보임끝" in repo.issues[1]["body"]


async def test_empty_text_is_not_saved(server, repo):
    click = await _submit(server, " \n\u200b ")
    assert _said(click) == texts.CS_EMPTY and repo.calls == []
    assert custom_ids(click.result) == {texts.CS_OPEN: intake.OPEN_ID}


# ── 한도 ────────────────────────────────────────────────────────────────────


async def test_three_a_day_for_one_person(server, repo):
    yesterday = datetime.now(UTC) - timedelta(days=1)
    repo.add(table.write_body(ME, "어제"), table.CS, table.DONE, at=yesterday)
    repo.issues[0]["state"] = "closed"
    for _ in range(3):
        assert texts.CS_RECEIVED in _said(await _submit(server))
    repo.issues[1]["state"] = "closed"  # 답이 끝난 것도 센다
    assert _said(await _submit(server)) == texts.CS_FULL
    assert len(repo.issues) == 4
    calls = len(repo.calls)
    assert _said(await _submit(server)) == texts.CS_FULL
    assert len(repo.calls) == calls  # 한도에 닿은 사람은 그날 GitHub 을 부르지 않는다
    assert texts.CS_RECEIVED in _said(await _submit(server, user_id=ME + 1))


async def test_fifty_a_day_for_everyone(server, repo):
    for n in range(50):
        repo.add(table.write_body(ME + 10 + n, "글"), table.CS, table.NEW)
    assert _said(await _submit(server)) == texts.CS_FULL
    calls = len(repo.calls)
    assert _said(await _submit(server, user_id=ME + 1)) == texts.CS_FULL
    assert len(repo.issues) == 50 and len(repo.calls) == calls
    intake._full[None] -= timedelta(days=1)  # 다음 날에는 다시 센다
    await _submit(server)
    assert len(repo.calls) > calls


async def test_quick_second_submit_waits(server, repo):
    await _submit(server)
    click = _click(server, intake.SUBMIT_ID)
    click.data["components"] = [{"component": {"value": "또"}}]
    await intake.handle_component(click)
    assert click.steps == ["send"] and click.log[0][1]["ephemeral"] is True
    assert len(repo.issues) == 1


async def test_another_server_counts_as_the_same_person(server, repo):
    await _submit(server)
    click = _click(server, intake.SUBMIT_ID)
    click.guild_id = None  # 답 DM 의 `문의하기`
    click.data["components"] = [{"component": {"value": "또"}}]
    await intake.handle_component(click)
    assert len(repo.issues) == 1


# ── 받지 못함 ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("broken", ["down", "readonly", "public"])
async def test_failure_is_told_without_an_error_log(server, repo, caplog, broken):
    """공개 레포를 잘못 넣었으면 저장하지 않는다."""
    if broken == "public":
        repo.private = False
    else:
        setattr(repo, broken, True)
    with caplog.at_level(logging.INFO, logger="maple_mate"):
        click = await _submit(server, "비밀 이야기")
    assert repo.issues == [] and _said(click) == texts.CS_FAILED
    assert custom_ids(click.result) == {texts.CS_OPEN: intake.OPEN_ID}
    ours = [r for r in caplog.records if r.name.startswith("maple_mate")]
    logged = "\n".join(r.getMessage() for r in ours)
    assert ours and max(r.levelno for r in ours) == logging.WARNING
    for secret in (str(ME), "비밀 이야기", "fake-token", "secret.host"):
        assert secret not in logged


async def test_nothing_happens_before_the_owner_connects_it(server, repo):
    server.config = config(None)
    for click in (_click(server, intake.OPEN_ID), _click(server, intake.SUBMIT_ID)):
        await intake.handle_component(click)
        assert click.modals == [] and _said(click) == texts.CS_FAILED
        assert click.log[0][1]["ephemeral"] is True
    await intake.post_panel(object(), server.deps)  # 채널도 DB 도 보지 않는다
    assert repo.calls == []


async def test_other_buttons_are_ignored(server, repo):
    for custom_id in ("mm:cs:", "mm:cs:open:1", "mm:start:open", ""):
        click = _click(server, custom_id)
        await intake.handle_component(click)
        assert click.log == [] and click.modals == []


async def test_closed_screen_does_not_lose_the_inquiry(server, repo):
    click = _click(server, intake.SUBMIT_ID)
    click.data["components"] = [{"component": {"value": "글"}}]

    async def gone(**kwargs):
        raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "x")

    click.edit_original_response = gone
    await intake.handle_component(click)
    assert len(repo.issues) == 1


# ── 채널의 안내 ─────────────────────────────────────────────────────────────


class Channel:
    def __init__(self) -> None:
        self.sent, self.edited, self.gone = [], [], False

    def get_partial_message(self, message_id: int):
        async def edit(**kwargs):
            if self.gone:
                raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "x")
            self.edited.append(message_id)

        return SimpleNamespace(edit=edit)

    async def send(self, **kwargs):
        self.sent.append(kwargs)
        return SimpleNamespace(id=7000 + len(self.sent))


class Rows(dict):
    """`notice_state`. 이름 → 행."""

    def __call__(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def get(self, model, key):
        return dict.get(self, key)

    async def merge(self, row):
        self[row.category] = row

    async def commit(self):
        pass


async def test_panel_is_posted_once_and_kept_fresh():
    channel, rows = Channel(), Rows()
    bot = SimpleNamespace(get_partial_messageable=lambda channel_id: channel)
    deps = SimpleNamespace(config=config(), session_factory=rows)
    await intake.post_panel(bot, deps)
    await intake.post_panel(bot, deps)
    [panel] = channel.sent
    assert panel["embed"].description == texts.CS_PANEL
    opener, guide, privacy = panel["view"].children
    assert (opener.label, opener.custom_id) == (texts.CS_OPEN, intake.OPEN_ID)
    assert guide.url and privacy.url
    assert channel.edited == [7001]
    assert rows[intake.PANEL_KEY].last_identifier == f"{CONFIG.channel_id}:7001"

    channel.gone = True  # 누가 지웠다
    await intake.post_panel(bot, deps)
    assert len(channel.sent) == 2

    channel.gone = False  # 채널을 바꿨다
    deps.config = config(type(CONFIG)("t", CONFIG.repo, 901))
    await intake.post_panel(bot, deps)
    assert len(channel.sent) == 3


async def test_panel_trouble_does_not_stop_the_bot(caplog):
    def broken():
        raise OSError("db.internal")

    bot = SimpleNamespace(get_partial_messageable=lambda channel_id: Channel())
    await intake.post_panel(
        bot, SimpleNamespace(config=config(), session_factory=broken)
    )
    assert "OSError" in caplog.text and "db.internal" not in caplog.text


# ── 끄기 ────────────────────────────────────────────────────────────────────


async def test_paused_inquiry(server, repo, monkeypatch):
    from maple_mate import switches

    monkeypatch.setattr(switches, "_off", {"cs": None})
    click = await _submit(server)
    assert click.steps == ["send"] and _said(click) == texts.PAUSED
    # 입력창 제출은 버튼으로 다시 누를 수 없어 입력창을 다시 연다
    assert custom_ids(click.result) == {texts.RETRY: intake.OPEN_ID}
    assert repo.calls == []
    assert await paused.stop(_click(server, intake.OPEN_ID)) is True
