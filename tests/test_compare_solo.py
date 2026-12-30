"""참여자가 한 명일 때의 화면과 `친구 초대하기` (#113)."""

from __future__ import annotations

import asyncio
from datetime import datetime

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.compare import commands, solo
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .compare_helpers import _CLOCK, Click, custom_ids, files, labels

CHAL = Realm.CHALLENGERS
INVITED = "별명1 님이 함께 비교할 친구를 기다려요. API 키를 한 번 등록하면 바로 비교할 수 있어요"


async def _run(server, user_id: int) -> Click:
    click = Click(server, user_id)
    await commands.handle_compare(server.deps, click)
    return click


async def _press(server, user_id: int, custom_id: str = "mm:invite", **kwargs) -> Click:
    click = Click(server, user_id, custom_id, **kwargs)
    await commands.handle_component(click)
    return click


def _posts(click: Click) -> list[dict]:
    """채널에 공개로 올라간 글."""
    return [
        kwargs
        for name, kwargs in click.log
        if name == "followup" and not kwargs.get("ephemeral")
    ]


def _at(day: int, hour: int, minute: int = 0) -> float:
    return datetime(2026, 12, day, hour, minute, tzinfo=KST).timestamp() - _CLOCK


@pytest.fixture
def drawn(monkeypatch) -> list[tuple[tuple, dict]]:
    """`render_solo` 에 넘어간 값."""
    calls = []

    def render(*args, original=solo.render_solo, **kwargs):
        calls.append((args, kwargs))
        return original(*args, **kwargs)

    monkeypatch.setattr(solo, "render_solo", render)
    return calls


# ── 한 명 카드 ──────────────────────────────────────────────────────────────


async def test_alone_i_see_my_card_and_the_invite_button(server, drawn):
    server.join(1, 287_000_000, 285.34)
    click = await _run(server, 1)
    assert click.steps == ["send", "followup", "delete"]
    assert files(click.result)[0].filename == "compare.png"
    [(args, kwargs)] = drawn
    assert args == ("캐릭1", "별명1", "2억 8700만")
    assert (kwargs["title"], kwargs["detail"]) == ("전투력", "Lv.285 34%")
    assert kwargs["caption"] == "친구가 참여하면 여기에서 함께 비교해요"
    assert not kwargs["challengers"] and not kwargs["stale"] and kwargs["image"]
    [button] = click.result["view"].children
    assert (button.label, button.custom_id) == ("친구 초대하기", "mm:invite")
    assert button.style is discord.ButtonStyle.primary


@pytest.mark.parametrize("spot", ["power:main", "level:main", "luck:-"])
async def test_every_field_is_the_same_card(server, drawn, spot):
    server.join(1, 287_000_000, 285.34)
    click = await _press(server, 1, f"mm:compare:{spot}", opened_by=1)
    [(args, kwargs)] = drawn
    assert (kwargs["title"], args[2]) == ("전투력", "2억 8700만")
    assert kwargs["caption"]
    assert labels(click.result) == ["친구 초대하기"]


async def test_people_are_counted_in_each_world(server, drawn):
    server.fill(3)
    server.join(1, 5_000_0000, 281.0, CHAL)
    main = await _run(server, 1)
    assert drawn == [] and labels(main.result, 0) == [
        "전투력",
        "레벨",
        "강화 운",
        "아이템",
    ]
    click = await _press(server, 1, "mm:compare:level:chal", opened_by=1, at=60)
    [(_, kwargs)] = drawn
    assert kwargs["challengers"] and kwargs["caption"]
    assert custom_ids(click.result) == {
        "친구 초대하기": "mm:invite",
        "본서버": "mm:compare:power:main",
    }


async def test_someone_else_alone_in_the_other_world_is_not_my_card(server, drawn):
    server.fill(2)
    server.join(9, 5_000, 281.0, CHAL)
    click = await _press(server, 1, "mm:compare:power:chal", opened_by=1)
    [(args, kwargs)] = drawn
    assert args[0] == "캐릭9" and kwargs["caption"] == ""
    assert labels(click.result) == ["본서버"]


async def test_friends_without_data_are_not_invited(server, drawn):
    """참여한 친구가 있는데 값만 없으면 문구와 초대가 없다."""
    server.fill(2)
    server.nexon.fail["o2"] = "OPENAPI00001"
    click = await _run(server, 1)
    [(_, kwargs)] = drawn
    assert kwargs["caption"] == ""
    assert labels(click.result, 0) == ["전투력", "레벨", "강화 운", "아이템"]


async def test_my_card_costs_nothing_when_the_value_is_known(server):
    server.join(1, 287_000_000, 285.34)
    await _run(server, 1)
    calls = server.nexon.total
    await _run(server, 1)
    assert server.nexon.total == calls


# ── 친구 초대하기 ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "where", [{"opened_by": 1}, {"opened_by": 2}, {"ephemeral": True}]
)
async def test_invite_goes_to_the_channel(server, where):
    server.fill(2)
    click = await _press(server, 1, **where)
    [post] = _posts(click)
    assert post["embed"].description == INVITED
    [start] = post["view"].children
    assert (start.label, start.custom_id) == ("시작하기", "mm:start:open")
    assert start.style is discord.ButtonStyle.primary
    # 누른 사람에게만 올렸다고 알리고, 공개된 카드는 그대로 둔다.
    assert click.result["embed"].description == texts.INVITE_POSTED
    if where.get("opened_by") == 1:
        assert click.steps == ["defer", "followup", "followup"]
        assert click.result["ephemeral"] is True
    assert server.nexon.total == 0


async def test_invite_is_once_a_day_in_a_channel(server):
    server.fill(3)
    assert _posts(await _press(server, 1, opened_by=1, at=_at(29, 9)))
    # 누가 누르든, 어느 메시지에서 누르든 같은 날에는 다시 올리지 않는다.
    for user_id, message_id in ((1, 77), (2, 78), (3, 79)):
        again = await _press(
            server, user_id, ephemeral=True, message_id=message_id, at=_at(30, 7, 59)
        )
        assert _posts(again) == []
        assert again.result["embed"].description == texts.INVITE_ALREADY
        assert labels(again.result) == []
    other = await _press(server, 1, opened_by=1, at=_at(29, 9), channel_id=501)
    assert len(_posts(other)) == 1
    assert _posts(await _press(server, 1, opened_by=1, at=_at(30, 8)))


async def test_invites_pressed_together_go_out_once(server):
    server.fill(3)
    clicks = [Click(server, uid, "mm:invite", opened_by=1) for uid in (1, 2, 3)]
    for click in clicks:
        send = click.followup.send

        async def slow(send=send, **kwargs):
            await asyncio.sleep(0.01)
            await send(**kwargs)

        click.followup.send = slow
    await asyncio.gather(*map(commands.handle_component, clicks))
    assert sum(len(_posts(click)) for click in clicks) == 1


async def test_a_failed_invite_can_be_sent_again(server):
    server.fill(1)
    click = Click(server, 1, "mm:invite", ephemeral=True)

    async def refuse(**kwargs):
        response = type("R", (), {"status": 500, "reason": "x"})()
        raise discord.HTTPException(response, "no")

    click.followup.send = refuse
    await commands.handle_component(click)
    assert click.result["embed"].description == texts.BROKEN
    assert custom_ids(click.result) == {texts.RETRY: "mm:invite"}
    assert _posts(await _press(server, 1, ephemeral=True))


async def test_only_participants_can_invite(server):
    server.fill(2)
    server.has_key.add(50)
    for user_id, text in ((99, texts.COMPARE_NO_KEY), (50, texts.COMPARE_NOT_JOINED)):
        click = await _press(server, user_id, opened_by=1)
        assert _posts(click) == []
        assert click.log[0][1]["ephemeral"] is True
        assert click.result["embed"].description == text
    # 참여하지 않은 사람의 클릭이 오늘의 한 번을 쓰지 않는다.
    assert _posts(await _press(server, 1, opened_by=1))


async def test_a_nickname_cannot_mention_or_decorate(server):
    server.fill(1)
    server.members[1] = "@everyone **큰** <@123> [글](https://x.y)"
    [post] = _posts(await _press(server, 1, opened_by=1))
    text = post["embed"].description
    assert "@everyone" not in text and "<@123>" not in text.replace("\\<", "")
    assert "**" not in text and "](https://" not in text
    assert not post.get("content")
