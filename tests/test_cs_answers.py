"""문의의 답 (#161) — 답 라벨을 읽어 정해 둔 문구만 DM 으로 보낸다. 디스코드와 GitHub 은 가짜다."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import discord
import httpx
import pytest

from maple_mate.bot import texts
from maple_mate.cs import answers, github, intake, table

from .cs_helpers import GitHub, config

ME = 100000000000000001
CONTENT = Path(__file__).resolve().parents[1] / "site/content"
MARK = "이 글을 다른 사람에게 보내라"


class Bot:
    def __init__(self, error: Exception | None = None) -> None:
        self.error, self.state, self.sent = error, "ok", []

    def discord_state(self) -> str:
        return self.state

    def get_user(self, user_id: int):
        async def send(**kwargs):
            if self.error:
                raise self.error
            self.sent.append((user_id, kwargs))

        return SimpleNamespace(send=send)


@pytest.fixture
def repo(monkeypatch):
    repo = GitHub()
    monkeypatch.setattr(github, "TRANSPORT", httpx.MockTransport(repo.answer))
    return repo


def _waiting(repo: GitHub, *names: str, user_id: int = ME) -> dict:
    labels = [f"{table.ANSWER}{name}" for name in names]
    body = table.write_body(user_id, MARK)
    return repo.add(body, table.CS, table.WAITING, "사용법", *labels)


async def _run(bot: Bot, cs=None) -> None:
    await answers.run_answers_job(bot, SimpleNamespace(config=cs or config()))


def _lines(message: dict) -> list[str]:
    return message["embed"].description.split("\n")


async def test_label_becomes_one_dm_and_the_issue_closes(repo):
    issue, bot = _waiting(repo, "compare"), Bot()
    await _run(bot)
    await _run(bot)
    [(user_id, message)] = bot.sent
    assert user_id == ME and message["embed"].title == texts.CS_ANSWER_TITLE
    assert _lines(message) == [texts.CS_ANSWERS["compare"]]
    [link] = message["view"].children
    assert link.url == "https://maplemate.site/getting-started#compare"
    assert repo.labels(1) == [table.CS, "사용법", "답:compare", table.DONE]
    assert issue["state"] == "closed"


async def test_only_the_table_reaches_the_user(repo):
    """본문의 글도, 표에 없는 답 라벨도 DM 에 실리지 않는다."""
    _waiting(repo, "없는답", MARK)
    _waiting(repo, "news", "scheduler", "start", "compare")
    bot = Bot()
    await _run(bot)
    sent = {tuple(_lines(message)) for _, message in bot.sent}
    assert (texts.CS_ANSWERS["later"],) in sent
    assert max(map(len, sent)) == table.MAX_ANSWERS == 3
    assert MARK not in str([m["embed"].to_dict() for _, m in bot.sent])


async def test_label_without_the_prefix_is_not_an_answer(repo):
    issue, bot = _waiting(repo, "compare"), Bot()
    issue["labels"].append({"name": "bug"})  # 새 레포에 기본으로 있는 라벨
    await _run(bot)
    assert _lines(bot.sent[0][1]) == [texts.CS_ANSWERS["compare"]]


async def test_later_stays_open_for_the_owner(repo):
    issue = _waiting(repo, "later")
    await _run(Bot())
    assert issue["state"] == "open" and table.DONE in repo.labels(1)


async def test_more_offers_the_dialog_again(repo):
    _waiting(repo, "more")
    bot = Bot()
    await _run(bot)
    [button] = bot.sent[0][1]["view"].children
    assert button.custom_id == intake.OPEN_ID


@pytest.mark.parametrize("error", ["blocked", "network", "unknown"])
async def test_blocked_dm_is_marked_and_not_tried_again(repo, caplog, error):
    response = SimpleNamespace(status=403, reason="Forbidden")
    blocked = discord.Forbidden(response, {"code": 50007, "message": "x"})
    errors = {"blocked": blocked, "network": OSError("x"), "unknown": KeyError("x")}
    bot = Bot(errors[error])
    issue = _waiting(repo, "compare")
    await _run(bot)
    assert table.FAILED in repo.labels(1) and issue["state"] == "open"
    bot.error = None
    await _run(bot)
    assert bot.sent == []
    assert str(ME) not in caplog.text and MARK not in caplog.text


async def test_nothing_is_sent_twice_when_github_refuses(repo):
    """보내기 전에 표시한다. 표시하지 못하면 보내지 않고 잡이 실패로 남아 늦은 잡으로 알려진다."""
    _waiting(repo, "compare")
    repo.readonly = True
    bot = Bot()
    with pytest.raises(github.Refused) as refused:
        await _run(bot)
    assert bot.sent == [] and "someone" not in str(refused.value)

    repo.readonly = False
    await _run(bot)
    assert len(bot.sent) == 1


async def test_one_refused_inquiry_does_not_stop_the_others(repo, monkeypatch):
    for _ in range(3):
        _waiting(repo, "compare")
    change = github.change

    async def refuse_second(cs, number, labels, **kwargs):
        if number == 2:
            raise github.Refused("응답 코드 422")
        await change(cs, number, labels, **kwargs)

    monkeypatch.setattr(github, "change", refuse_second)
    bot = Bot()
    with pytest.raises(github.Refused):
        await _run(bot)
    assert len(bot.sent) == 2
    assert table.DONE in repo.labels(1) and table.DONE in repo.labels(3)
    assert table.WAITING in repo.labels(2)


async def test_issue_without_an_owner_line_is_left_for_the_owner(repo):
    repo.add("손으로 만든 이슈", table.CS, table.WAITING, "답:compare")
    bot = Bot()
    await _run(bot)
    assert bot.sent == [] and table.FAILED in repo.labels(1)


async def test_rests_when_not_connected_or_offline(repo):
    _waiting(repo, "compare")
    bot = Bot()
    await _run(bot, config(None))
    bot.state = "disconnected"
    await _run(bot)
    assert repo.calls == [] and bot.sent == []


# ── 답 표 ───────────────────────────────────────────────────────────────────


def _titles(page: str) -> dict[str, str]:
    text = (CONTENT / f"{page}.mdx").read_text("utf-8")
    return {
        anchor: title
        for title, anchor in re.findall(r"^## (.+) \[#(.+)\]$", text, re.M)
    }


def test_links_reach_the_section_they_name():
    linked = {name: link for name, link in table.LINKS.items()}
    assert linked.keys() <= texts.CS_ANSWERS.keys()
    for title, page, anchor in linked.values():
        assert _titles(page)[anchor] == title
    assert {name for kind in ("사용법",) for name in table.KINDS[kind]} - {
        "later"
    } == linked.keys() - {"key", "delete"}


def test_key_and_deletion_point_to_my_settings_and_the_privacy_page():
    assert table.KINDS["계정·개인정보"] == ("key", "delete")
    for name in ("key", "delete"):
        assert table.LINKS[name][1] == "privacy"
        assert "내 설정" in texts.CS_ANSWERS[name]


def test_every_answer_belongs_to_a_kind():
    used = {name for names in table.KINDS.values() for name in names}
    assert used == texts.CS_ANSWERS.keys()
