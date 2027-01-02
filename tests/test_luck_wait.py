"""강화 운을 처음 누른 사람이 지난 1년을 받는 동안의 화면 (#416)."""

from __future__ import annotations

import asyncio
import io
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot import core, emojis, texts
from maple_mate.bot.waiting_card import render_waiting
from maple_mate.compare import commands, data, luck_fill, luck_wait
from maple_mate.history import luck
from maple_mate.history.luck import State
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm
from maple_mate.share import commands as share_commands

from .button_rows import row_width
from .compare_helpers import LUCKY, Click, custom_ids, files, labels, personal_key

LUCK = "mm:compare:luck:-"
REFRESH = "mm:retry:compare:luck:-"
GET = "지난 1년의 강화 기록을 받고 있어요"
START = luck_fill.start
ONCE = "처음 한 번만 받아요. 보통 2분쯤 걸리고, 다 받으면 이 자리에 순위가 나와요"


@pytest.fixture
def waiting(server, monkeypatch):
    """네 명 가운데 1번의 지난 기록이 비어 있다. 받는 일은 멈춰 두고 `received` 로 채운다."""
    server.fill(4)
    server.unfilled = {1}
    for uid in range(1, 5):
        server.strengthen(uid, *LUCKY)
    server.started = []
    monkeypatch.setattr(
        luck_fill, "start", lambda deps, uid, **_: server.started.append(uid)
    )
    monkeypatch.setattr(luck_wait, "EVERY", 0.01)
    server.drawn = []  # 그린 그림마다 (넘긴 장의 수, 움직이는지)

    def render(name, owner, frames, *, motion, **rest):
        server.drawn.append((len(frames), motion))
        return render_waiting(name, owner, frames, motion=motion, **rest)

    monkeypatch.setattr(luck_wait, "render_waiting", render)
    return server


def received(server, user_id: int, count: int) -> None:
    """지난 363일 가운데 최근 count 일을 받았다. 다 받았으면 앞서 답한 `받는 중` 도 지운다."""
    account = server.cipher.account_key(personal_key(user_id))
    now = datetime.now(KST)
    for day in luck.past_days(now)[::-1][:count]:
        server.stored[account, day] = now, []
    if count == 363:
        data.forget(user_id)


def paused(user_id: int, state: State) -> None:
    luck_fill._paused[user_id] = state, datetime.now(KST)


async def press(server, user_id: int = 1, custom_id: str = LUCK, **kwargs) -> Click:
    """기본은 친구가 연 채널의 카드에서 누른 것이다."""
    click = Click(server, user_id, custom_id, **({"opened_by": 2} | kwargs))
    await commands.handle_component(click)
    return click


async def press_refresh(server, before: Click, **kwargs) -> Click:
    """기다리는 메시지의 `새로고침`."""
    options = {"opened_by": 1, "ephemeral": True, "message_id": before.sent.id}
    return await press(server, 1, REFRESH, **(options | {"at": 60.0} | kwargs))


async def until(seen) -> None:
    async with asyncio.timeout(5):
        while not seen():
            await asyncio.sleep(0.005)


def again(click: Click) -> list[dict]:
    """저절로 고친 것들."""
    return [kwargs for name, kwargs in click.log if name == "again"]


def read(message: dict) -> tuple[str, ...]:
    """첫 줄, 별과 퍼센트, 셋째 줄."""
    embed = message["embed"]
    lines = embed.description.split("\n")
    return (*lines, embed.footer.text) if embed.footer.text else tuple(lines)


def has_picture(message: dict) -> bool:
    return [file.filename for file in files(message)] == ["luck.webp"]


# ── 글 ──────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("view", "lines"),
    [
        ((State.FILLING, 0), (GET, "☆☆☆☆☆☆☆☆☆☆ **0%**", ONCE)),
        ((State.FILLING, 12), (GET, "★☆☆☆☆☆☆☆☆☆ **12%**", ONCE)),
        ((State.FILLING, 62), (GET, "★★★★★★☆☆☆☆ **62%**", ONCE)),
        (
            (State.FILLING, 25, 3),
            (
                GET,
                "★★☆☆☆☆☆☆☆☆ **25%**",
                "친구 3명도 받는 중이에요. 다 받은 사람부터 순위에 서요",
            ),
        ),
        (
            (State.DONE, 99),
            ("거의 다 됐어요. 운을 계산하고 있어요", "★★★★★★★★★★ **99%**"),
        ),
        (
            (State.LIMITED, 74, 3),
            (
                "오늘은 넥슨이 정한 하루 조회 횟수를 다 썼어요",
                "★★★★★★★☆☆☆ **74%**",
                "받은 기록은 그대로 두고 내일 이어서 받아요",
            ),
        ),
        (
            (State.RETRYING, 38),
            (
                "넥슨이 답하지 않아 잠깐 멈췄어요",
                "★★★☆☆☆☆☆☆☆ **38%**",
                "받은 기록은 그대로 있어요. 곧 이어서 받아요",
            ),
        ),
        (
            (State.MAINTENANCE, 38),
            (
                "넥슨 점검 중이라 잠깐 멈췄어요",
                "★★★☆☆☆☆☆☆☆ **38%**",
                "받은 기록은 그대로 있어요. 곧 이어서 받아요",
            ),
        ),
    ],
)
def test_the_words_follow_the_mockup(view, lines):
    assert read({"embed": luck_wait.View(*view).embed()}) == lines


def test_the_last_words_after_fourteen_minutes():
    embed = luck_wait.View(State.FILLING, 88).embed(over=True)
    assert read({"embed": embed}) == (
        GET,
        "★★★★★★★★☆☆ **88%**",
        "아직 받는 중이에요. 새로고침을 누르면 이어서 보여 드려요",
    )


def test_the_percent_is_cut_and_never_a_hundred():
    shown = [
        luck_fill.Progress(done, 363, state).percent
        for done, state in (
            *((0, State.FILLING), (3, State.FILLING), (4, State.FILLING)),
            *((227, State.FILLING), (363, State.RETRYING), (358, State.DONE)),
        )
    ]
    assert shown == [0, 0, 1, 62, 99, 99]


def test_stars_are_pictures_only_when_both_are_up(monkeypatch):
    monkeypatch.setattr(emojis, "_UPLOADED", {"star_on": "<:on:1>"})
    assert emojis.stars(3) == "★★★☆☆☆☆☆☆☆"
    emojis._UPLOADED["star_off"] = "<:off:2>"
    assert emojis.stars(3) == "<:on:1>" * 3 + "<:off:2>" * 7


# ── 처음 누름 ───────────────────────────────────────────────────────────────


async def test_the_first_press_shows_me_walking(waiting):
    """채널의 카드는 그대로 있고 본인만 보는 새 메시지에 나온다."""
    received(waiting, 1, 44)
    click = await press(waiting)
    assert click.steps[:2] == ["send", "edit"]
    assert click.log[0][1]["ephemeral"] is True
    assert read(click.result) == (GET, "★☆☆☆☆☆☆☆☆☆ **12%**", ONCE)
    assert has_picture(click.result) and waiting.drawn == [(4, True)]
    assert custom_ids(click.result) == {"새로고침": REFRESH}
    [button] = click.result["view"].children
    assert button.style is discord.ButtonStyle.secondary
    assert row_width(labels(click.result)) == 62
    assert 1 in waiting.started


async def test_my_own_card_in_the_channel_stays(waiting):
    click = await press(waiting, opened_by=1)
    assert click.steps[:2] == ["defer", "followup"]
    assert click.result["ephemeral"] is True and has_picture(click.result)
    await until(lambda: 1 in luck_wait._watches)


async def test_a_card_only_i_see_turns_into_it(waiting):
    """참여한 직후의 첫 비교 카드. 30초 뒤면 41%에서 시작한다."""
    received(waiting, 1, 150)
    click = await press(waiting, opened_by=1, ephemeral=True)
    assert click.steps[:2] == ["defer", "edit"]
    assert read(click.result) == (GET, "★★★★☆☆☆☆☆☆ **41%**", ONCE)


async def test_the_motion_switch_stops_the_walk(waiting):
    waiting.deps.config.card_motion = False
    await press(waiting)
    assert waiting.drawn == [(4, False)]


def test_the_picture():
    """걷는 네 장, 스위치를 끄면 걷기의 둘째 장, 멈추면 서 있는 한 장, 못 받았으면 실루엣."""
    look = Path(__file__).parents[1] / "site/scripts/characters"
    walk = [(look / f"thief_A02.{i}_E01.png").read_bytes() for i in range(4)]
    given = {"title": texts.LUCK, "note": texts.LUCK_NOTE, "frame_ms": 180}

    def drawn(frames, **kwargs) -> Image.Image:
        data = render_waiting("주황버섯", "하늘", frames, **given | kwargs)
        picture = Image.open(io.BytesIO(data))
        assert picture.size == (1560, 676) and picture.format == "WEBP"
        assert len(data) < 300_000
        return picture

    assert drawn(walk).n_frames == 4
    off, second = drawn(walk, motion=False), drawn(walk[1:2])
    assert off.n_frames == 1 and off.tobytes() == second.tobytes()
    assert drawn([]).tobytes() != second.tobytes()


async def test_a_picture_that_does_not_come_is_a_silhouette(waiting, monkeypatch):
    monkeypatch.setattr(data, "PICTURE_LIMIT", 0.02)
    waiting.nexon.picture_latency = 0.5
    await press(waiting)
    assert waiting.drawn == [(0, True)]


async def test_everyone_is_still_being_filled(waiting):
    """친구도 모두 받는 중이면 셋째 줄만 다르고, 한 명이라도 다 받으면 처음의 글이다."""
    waiting.unfilled = {1, 2, 3, 4}
    paused(3, State.RETRYING)
    click = await press(waiting)
    together = "친구 3명도 받는 중이에요. 다 받은 사람부터 순위에 서요"
    assert read(click.result)[2] == together
    received(waiting, 2, 363)
    await until(lambda: again(click))
    assert read(again(click)[0])[2] == ONCE


async def test_a_friend_who_goes_on_tomorrow_is_not_filling(waiting):
    waiting.unfilled = {1, 2, 3, 4}
    paused(3, State.LIMITED)
    assert read((await press(waiting)).result)[2] == ONCE


# ── 저절로 바뀜 ─────────────────────────────────────────────────────────────


async def test_it_goes_up_by_itself_and_ends_in_the_card(waiting):
    """그림은 처음 한 번만 올린다. 글은 값이 바뀔 때만 고치고, 순위 카드도 그 자리에 본인만 본다."""
    click = await press(waiting)
    await asyncio.sleep(0.05)
    assert again(click) == []
    for done in (44, 227):
        received(waiting, 1, done)
        count = len(again(click))
        await until(lambda: len(again(click)) > count)
        await asyncio.sleep(0.05)
        assert len(again(click)) == count + 1
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    *going, card = again(click)
    assert [read(message)[1] for message in going] == [
        "★☆☆☆☆☆☆☆☆☆ **12%**",
        "★★★★★★☆☆☆☆ **62%**",
        "★★★★★★★★★★ **99%**",
    ]
    assert all(message.keys() == {"embed"} for message in going)
    assert labels(card)[:4] == ["전투력", "레벨", "강화 운", "아이템"]
    assert files(card)[0].filename == "compare.webp"
    assert set(click.steps) == {"send", "edit", "again"}  # 채널에는 올리지 않는다


async def test_the_card_comes_even_right_after_the_press(waiting, monkeypatch):
    """처음 누른 지 30초 안에 다 받아도 `잠시 뒤에 다시` 가 아니라 순위가 나온다."""
    monkeypatch.setattr(luck_wait, "EVERY", 60.0)
    click = await press(waiting)
    received(waiting, 1, 363)
    await luck_wait.wake(1)  # 받는 쪽이 알린다
    await until(lambda: files(click.log[-1][1]) and len(again(click)) == 2)
    assert files(again(click)[1])[0].filename == "compare.webp"


async def test_a_refresh_right_after_it_is_filled_does_not_have_to_wait(waiting):
    first = await press(waiting)
    received(waiting, 1, 363)
    click = await press_refresh(waiting, first, at=3.0)
    assert read(click.result)[0] == texts.LUCK_ALMOST
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_the_card_is_not_counted_as_a_press(waiting):
    """앞서 쉬지 않고 눌러 간격이 다 찼고 친구의 값도 다시 받아야 한다. 그래도 안내가 아니라 순위가 나온다."""
    click = await press(waiting)
    for _ in range(12):
        await press(waiting, 1, "mm:compare:level:main", message_id=5)
    data.forget(2)
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_a_friends_value_does_not_make_the_card_wait(waiting):
    """처음 누른 지 30초 안에 친구의 값까지 다시 받는다."""
    click = await press(waiting)
    data.forget(2)
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_being_woken_early_looks_only_once(waiting, monkeypatch):
    """알림을 받고도 아직 낼 것이 없으면 다음 차례까지 기다린다. 쉬지 않고 DB 를 보지 않는다."""
    monkeypatch.setattr(luck_wait, "EVERY", 60.0)
    await press(waiting)
    looks, look = [], luck_wait.Wait.look

    async def counted(self):
        looks.append(1)
        await asyncio.sleep(0)  # 쉬지 않고 돌아도 테스트가 멈추지 않게
        return await look(self)

    monkeypatch.setattr(luck_wait.Wait, "look", counted)
    await luck_wait.wake(1)
    await asyncio.sleep(0.05)
    assert len(looks) == 1


async def test_a_year_left_half_done_is_taken_up_again(waiting):
    """받던 일이 끊겨도 화면이 떠 있으면 다시 시작한다."""
    await press(waiting)
    waiting.started.clear()
    await until(lambda: waiting.started)
    assert set(waiting.started) == {1}


async def test_a_key_changed_at_the_last_moment_goes_on_waiting(waiting, monkeypatch):
    """내 값을 낸 바로 뒤에 기록이 다시 비었다. 기다리는 화면을 한 번 더 그려 놓고 멈추지 않는다."""
    click = await press(waiting)
    refresh, counted = data.refresh, []

    async def emptied(deps, player, kind, **kwargs):
        got = await refresh(deps, player, kind, **kwargs)
        if kind == "luck" and kwargs.get("background") and not counted:
            counted.append(1)
            waiting.stored.clear()
            data.forget(1)
        return got

    monkeypatch.setattr(data, "refresh", emptied)
    received(waiting, 1, 363)
    await until(lambda: counted and read(again(click)[-1])[0] == GET)
    assert all(not has_picture(message) for message in again(click))
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_my_value_that_is_still_coming_draws_nothing(waiting, monkeypatch):
    """다 받은 것으로 보이는데 내 값은 아직이다. 순위 카드도 기다리는 그림도 그리지 않고 다시 본다."""
    click, counted = await press(waiting), []

    async def filling(deps, target, now):
        counted.append(1)
        raise luck.StillFilling

    with monkeypatch.context() as patched:
        patched.setattr(data, "summarize", filling)
        received(waiting, 1, 363)
        await until(lambda: len(counted) > 3)
        assert len(waiting.drawn) == 1 and 1 in luck_wait._watches
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_the_daily_limit_stands_still(waiting):
    received(waiting, 1, 270)
    click = await press(waiting)
    paused(1, State.LIMITED)
    await until(lambda: 1 not in luck_wait._watches)
    [edited] = again(click)
    assert read(edited)[:2] == (texts.LUCK_LIMITED, "★★★★★★★☆☆☆ **74%**")
    assert has_picture(edited) and waiting.drawn == [(4, True), (1, True)]


@pytest.mark.parametrize(
    ("state", "restarted"), [(State.LIMITED, False), (State.RETRYING, True)]
)
async def test_only_what_can_go_on_today_is_started_again(waiting, state, restarted):
    """한 번은 누른 것이고, 그 뒤는 화면이 다시 시작한 것이다."""
    paused(1, state)
    await press(waiting, waited=14 * 60)
    await until(lambda: 1 not in luck_wait._watches)
    assert (len(waiting.started) > 1) is restarted


async def test_it_stops_and_walks_again(waiting):
    """멈추면 서 있는 그림, 다시 받으면 걷는 그림. 그 밖에는 올리지 않는다."""
    received(waiting, 1, 140)
    click = await press(waiting)
    paused(1, State.RETRYING)
    await until(lambda: len(again(click)) == 1)
    paused(1, State.MAINTENANCE)
    await until(lambda: len(again(click)) == 2)
    luck_fill._paused.clear()
    await until(lambda: len(again(click)) == 3)
    stopped, maintenance, walking = again(click)
    assert read(stopped)[0] == texts.LUCK_STOPPED and has_picture(stopped)
    assert read(maintenance)[0] == texts.LUCK_MAINTENANCE
    assert "attachments" not in maintenance
    assert read(walking) == (GET, "★★★☆☆☆☆☆☆☆ **38%**", ONCE)
    assert has_picture(walking)
    assert [count for count, _ in waiting.drawn] == [4, 1, 4]


@pytest.mark.parametrize("code", ["OPENAPI00001", "OPENAPI00011"])
async def test_it_takes_up_by_itself_when_nexon_is_back(waiting, monkeypatch, code):
    """회차를 기다리지 않는다. 그동안은 1분에 한 번만, 한 사람에 하나만 다시 받아 본다."""
    monkeypatch.setattr(luck_fill, "start", START)
    runs, attempt = [], luck_fill._try

    async def counted(deps, user_id, **how):
        runs.append(user_id)
        return await attempt(deps, user_id, **how)

    monkeypatch.setattr(luck_fill, "_try", counted)
    received(waiting, 1, 340)
    waiting.nexon.fail[personal_key(1)] = code
    click = await press(waiting)
    for count in (1, 2, 3):
        await until(lambda: len(runs) == count and not luck_fill._tasks)
        await asyncio.sleep(0.05)  # 화면은 그사이 여러 번 본다
        assert runs == [1] * count
        if count == 3:
            waiting.nexon.fail.clear()
        state, at = luck_fill._paused[1]
        luck_fill._paused[1] = state, at - timedelta(minutes=1)
    stopped = click.log[-1][1]
    assert read(stopped)[0] in (texts.LUCK_STOPPED, texts.LUCK_MAINTENANCE)
    await until(lambda: 1 not in luck_wait._watches)
    assert runs == [1] * 4
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def _next_minute(server) -> int:
    """화면이 다시 시작한 것이 끝날 때까지. 그사이 넥슨을 부른 수."""
    before = len(server.nexon.history)
    state, at = luck_fill._paused[1]
    luck_fill._paused[1] = state, at - timedelta(minutes=1)
    await until(lambda: len(server.nexon.history) > before and not luck_fill._tasks)
    return len(server.nexon.history) - before


async def test_an_outage_does_not_use_up_the_day(waiting, monkeypatch):
    """화면이 다시 시작한 것은 한 번만 불러 본다. 실패한 호출도 넥슨이 하루 횟수에 셀 수 있다."""
    monkeypatch.setattr(luck_fill, "start", START)
    monkeypatch.setattr(luck_fill, "_AGAIN", (0, 0))
    waiting.nexon.fail[personal_key(1)] = "OPENAPI00001"
    click = await press(waiting)
    await until(lambda: 1 in luck_fill._paused and not luck_fill._tasks)
    for _ in range(13):  # 화면이 떠 있는 14분
        assert await _next_minute(waiting) <= 1 + luck._LANES
    waiting.nexon.fail.clear()
    await _next_minute(waiting)
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_it_goes_on_until_fourteen_minutes(waiting):
    click = await press(waiting, waited=13.5 * 60)
    received(waiting, 1, 44)
    await until(lambda: again(click))
    assert read(again(click)[0])[2] == ONCE and 1 in luck_wait._watches


async def test_it_stops_after_fourteen_minutes(waiting):
    """값을 모으고 그리느라 답이 늦었어도 누른 때부터 센다. 디스코드도 그때부터 15분을 센다."""
    received(waiting, 1, 320)
    click = await press(waiting, waited=14 * 60)
    await until(lambda: 1 not in luck_wait._watches)
    [last] = again(click)
    assert read(last) == (GET, "★★★★★★★★☆☆ **88%**", texts.LUCK_STILL)
    assert last.keys() == {"embed"}
    received(waiting, 1, 363)
    await asyncio.sleep(0.05)
    assert len(again(click)) == 1


async def test_nothing_is_said_when_time_runs_out_while_it_is_stopped(waiting):
    """`곧 이어서 받아요` 가 그대로 맞다."""
    paused(1, State.RETRYING)
    click = await press(waiting, waited=14 * 60)
    await until(lambda: 1 not in luck_wait._watches)
    assert again(click) == []


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda s: s.luck_off.add(1), texts.LUCK_OFF),
        (lambda s: s.targets[Realm.MAIN].pop(0), texts.COMPARE_NOT_JOINED),
        (lambda s: s.has_key.discard(1), texts.COMPARE_NO_KEY),
    ],
    ids=["강화 운 끄기", "참여 취소", "키 삭제"],
)
async def test_what_i_turn_off_meanwhile_ends_it(waiting, change, said):
    click = await press(waiting)
    change(waiting)
    await until(lambda: 1 not in luck_wait._watches)
    [last] = again(click)
    assert last["embed"].description == said and files(last) == []


# ── 하나만 ──────────────────────────────────────────────────────────────────


async def test_a_refresh_takes_over_the_same_message(waiting):
    """앞의 고치기와 겹쳐 서로 덮지 않는다."""
    first = await press(waiting)
    before = luck_wait._watches[1].task
    received(waiting, 1, 150)
    second = await press_refresh(waiting, first)
    assert before.done() and luck_wait._watches[1].task is not before
    assert second.steps[:2] == ["defer", "edit"]
    assert read(second.result)[1] == "★★★★☆☆☆☆☆☆ **41%**"
    count = len(again(first))
    received(waiting, 1, 227)
    await until(lambda: again(second))
    assert len(again(first)) == count


async def test_refreshing_too_often_leaves_the_screen_as_it_is(waiting):
    """`잠시 뒤에 다시 눌러 주세요` 로 바뀌지 않고, 저절로 고치기도 끊기지 않는다."""
    first = await press(waiting)
    clicks = [await press_refresh(waiting, first, at=3.0 + i / 10) for i in range(15)]
    for click in clicks:
        assert all(has_picture(kwargs) for name, kwargs in click.log if kwargs)
    assert clicks[0].steps[:2] == ["defer", "edit"]
    assert clicks[-1].steps == ["defer"]
    assert len(luck_wait._watches) == 1
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    last = [again(click)[-1] for click in clicks if again(click)][-1]
    assert files(last)[0].filename == "compare.webp"


async def test_a_refresh_with_a_friend_to_ask_still_waits(waiting):
    """30초 안에 친구의 값을 다시 받아야 해도 내 화면은 기다리는 화면이다."""
    first = await press(waiting)
    data.forget(2)
    click = await press_refresh(waiting, first, at=3.0)
    assert read(click.result) == (GET, "☆☆☆☆☆☆☆☆☆☆ **0%**", ONCE)
    assert 1 in luck_wait._watches


async def test_a_message_that_becomes_another_screen_is_left_alone(waiting):
    first = await press(waiting)
    options = {"ephemeral": True, "message_id": first.sent.id, "opened_by": 1}
    other = await press(waiting, 1, "mm:compare:power:main", at=60.0, **options)
    assert files(other.result)[0].filename == "compare.webp"
    assert luck_wait._watches == {}
    count = len(again(first))
    received(waiting, 1, 363)
    await asyncio.sleep(0.05)
    assert len(again(first)) == count


async def test_pressing_many_times_edits_only_the_last_one(waiting):
    clicks = [await press(waiting, message_id=i, at=i) for i in range(3)]
    assert len(luck_wait._watches) == 1
    before = [len(again(click)) for click in clicks[:2]]
    received(waiting, 1, 227)
    await until(lambda: again(clicks[-1]))
    assert [len(again(click)) for click in clicks[:2]] == before


async def test_another_persons_press_does_not_stop_mine(waiting):
    waiting.unfilled = {1, 2}
    await press(waiting, 1, message_id=5)
    mine = luck_wait._watches[1].task
    await press(waiting, 2, message_id=5)
    assert luck_wait._watches.keys() == {1, 2} and not mine.done()


# ── 디스코드가 받지 않을 때 ─────────────────────────────────────────────────


def _refuse(click: Click, status: int, times: int) -> list[int]:
    """앞의 times 번은 이 오류로 답한다."""
    edit, tried = click.sent.edit, []

    async def refused(**kwargs):
        tried.append(status)
        if len(tried) <= times:
            kind = {404: discord.NotFound}.get(status, discord.HTTPException)
            raise kind(SimpleNamespace(status=status, reason="x"), "x")
        return await edit(**kwargs)

    click.sent.edit = refused
    return tried


@pytest.mark.parametrize("status", [404, 401])
async def test_a_message_that_is_gone_is_not_edited_again(waiting, status):
    click = await press(waiting)
    tried = _refuse(click, status, 99)
    received(waiting, 1, 44)
    await until(lambda: 1 not in luck_wait._watches)
    assert len(tried) == 1


@pytest.mark.parametrize("status", [429, 503])
async def test_a_busy_discord_is_tried_again(waiting, status):
    """막힌 사이의 값은 건너뛰고 다음에 지금 값을 적는다. 순위 카드도 다시 보낸다."""
    click = await press(waiting)
    _refuse(click, status, 2)
    received(waiting, 1, 44)
    await until(lambda: again(click))
    assert read(again(click)[0])[1] == "★☆☆☆☆☆☆☆☆☆ **12%**"
    _refuse(click, status, 2)
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_a_db_error_does_not_end_it(waiting, monkeypatch, caplog):
    click = await press(waiting)
    progress, failed = luck_fill.progress, []

    async def broken(*args):
        if len(failed) < 2:
            failed.append(1)
            raise OSError("비밀")
        return await progress(*args)

    monkeypatch.setattr(luck_fill, "progress", broken)
    received(waiting, 1, 44)
    await until(lambda: again(click))
    assert "OSError" in caplog.text and "비밀" not in caplog.text


# ── 다른 버튼에서 ───────────────────────────────────────────────────────────


async def test_a_pair_card_comes_back_as_a_pair(waiting):
    click = await press(waiting, 1, "mm:pair:luck:-:1.2")
    assert custom_ids(click.result) == {"새로고침": "mm:retry:pair:luck:-:1.2"}
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    assert custom_ids(again(click)[-1])["전투력"] == "mm:pair:power:main:1.2"


async def test_a_pair_of_others_is_not_mine_to_wait_for(waiting):
    waiting.unfilled = {1, 2}
    received(waiting, 2, 227)
    click = await press(waiting, 1, "mm:pair:luck:-:2.3")
    assert files(click.result)[0].filename == "compare.webp"
    assert (
        click.result["embed"].description
        == "별명2 님은 지난 강화를 받는 중이에요 (62%)"
    )


async def test_sharing_waits_but_makes_no_link(waiting, monkeypatch):
    """채널의 강화 운 카드에서 누른 `링크로 공유하기`. 다 받아도 링크가 저절로 생기지 않는다."""
    monkeypatch.setattr(share_commands.service, "is_on", lambda deps: True)

    async def shown_in(session_factory, guild_id):
        return {2, 3}

    monkeypatch.setattr(share_commands.service, "shown_in", shown_in)

    async def nothing(session_factory, user_id):
        return 0

    monkeypatch.setattr(share_commands.service, "count_open", nothing)
    click = await press(waiting, 1, "mm:share:c:luck:-")
    assert custom_ids(click.result) == {"새로고침": REFRESH}
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    last = again(click)[-1]
    assert files(last)[0].filename == "compare.webp" and "content" not in last


@pytest.mark.parametrize("who", ["껐음", "참여 전", "키 없음"])
async def test_who_cannot_see_luck_does_not_wait(waiting, who):
    said = {
        "껐음": texts.LUCK_OFF,
        "참여 전": texts.COMPARE_NOT_JOINED,
        "키 없음": texts.COMPARE_NO_KEY,
    }[who]
    if who == "껐음":
        waiting.luck_off.add(1)
    else:
        del waiting.targets[Realm.MAIN][0]
    if who == "키 없음":
        waiting.has_key.discard(1)
    click = await press(waiting)
    assert click.result["embed"].description == said
    assert luck_wait._watches == {} and waiting.started == []


# ── 친구가 받는 중인 채널의 카드 ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("filling", "limited", "lines"),
    [
        ({1}, set(), ["별명1 님은 지난 강화를 받는 중이에요 (62%)"]),
        ({1, 3, 4}, set(), ["별명1 님 외 2명은 지난 강화를 받는 중이에요"]),
        ({1}, {1}, ["별명1 님은 지난 강화를 내일 이어서 받아요"]),
        (
            {1, 3},
            {3},
            [
                "별명1 님은 지난 강화를 받는 중이에요 (62%)",
                "별명3 님은 지난 강화를 내일 이어서 받아요",
            ],
        ),
    ],
)
async def test_what_a_channel_card_says_of_friends(waiting, filling, limited, lines):
    waiting.unfilled = filling
    for uid in filling:
        received(waiting, uid, 227)
    for uid in limited:
        paused(uid, State.LIMITED)
    click = await press(waiting, 2)
    assert click.steps == ["defer", "edit"]  # 올린 때의 글이다. 저절로 바뀌지 않는다
    assert click.result["embed"].description.split("\n") == lines
    assert luck_wait._watches == {}


async def test_the_ranking_says_it_too(waiting):
    for uid in range(5, 11):
        waiting.join(uid, 1)
        waiting.strengthen(uid, *LUCKY)
    received(waiting, 1, 227)
    click = await press(waiting, 2, "mm:rank:luck:-:1")
    assert (
        click.result["embed"].description
        == "별명1 님은 지난 강화를 받는 중이에요 (62%)"
    )


# ── 막 뜬 봇의 긴 계산 ──────────────────────────────────────────────────────


@pytest.fixture
def slow(waiting, monkeypatch):
    """1번과 3번의 첫 계산이 화면이 기다리는 시간보다 길다."""
    waiting.unfilled = set()
    seen = set()
    monkeypatch.setitem(data.LIMITS, "luck", 0.2)

    async def first_is_slow(deps, target, now):
        uid = target.discord_user_id
        if uid in (1, 3) and uid not in seen:
            seen.add(uid)
            await asyncio.sleep(0.6)
        return luck.Summary(8 * uid, 35, 17)

    monkeypatch.setattr(data, "summarize", first_is_slow)
    return waiting


async def test_a_long_calculation_is_almost_done(slow):
    """`지금 불러올 수 없어요` 가 나오지 않고, 계산이 끝나면 순위가 나온다."""
    click = await press(slow)
    assert read(click.result)[0] == texts.LUCK_ALMOST
    await until(lambda: 1 not in luck_wait._watches)
    assert files(again(click)[-1])[0].filename == "compare.webp"


async def test_a_friends_long_calculation_is_not_an_outage(slow):
    click = await press(slow, 2)
    assert (
        click.result["embed"].description
        == "별명1 님 외 1명은 지난 강화를 받는 중이에요"
    )
    assert labels(click.result)[-1] != texts.RETRY
    click = await press(slow, 2, at=5.0)  # 30초 안에 또 눌러도 카드다
    assert files(click.result)


async def test_without_filling_nobody_is_being_filled(slow):
    """`LUCK_BACKFILL=0` 이면 뒤에서 받지 않으므로 `받는 중` 이라고 적지 않는다."""
    slow.deps.config.luck_backfill = False
    click = await press(slow, 2)
    assert files(click.result)
    assert "받는 중" not in click.result["embed"].description


async def test_a_result_that_cannot_be_read_ends_the_wait(waiting, monkeypatch):
    """다 받았는데 오늘 기록을 부르지 못했다. 끝없이 `거의 다 됐어요` 로 두지 않는다."""
    click = await press(waiting)

    async def broken(deps, target, now):
        raise RuntimeError("x")

    monkeypatch.setattr(data, "summarize", broken)
    received(waiting, 1, 363)
    await until(lambda: 1 not in luck_wait._watches)
    last = again(click)[-1]
    assert "지금 불러올 수 없어요" in last["embed"].description
    assert custom_ids(last)[texts.RETRY] == REFRESH


# ── 넥슨이 끊겼을 때 ────────────────────────────────────────────────────────


@pytest.fixture
def outage(waiting, monkeypatch):
    """세 명 모두 지난 1년을 다 받았다. `remember` 뒤로 넥슨이 답하지 않는다."""
    waiting.targets[Realm.MAIN].pop()
    waiting.unfilled = set()

    async def remember(hours: float = 1.0) -> None:
        """모두의 값을 hours 시간 전에 받아 두었다."""
        await press(waiting, 2)
        for key, got in data._values.items():
            data._values[key] = got._replace(at=got.at - timedelta(hours=hours))
        waiting.stored.clear()  # 오늘 받은 기록은 5분이면 낡는다
        cut()

    def cut() -> None:
        monkeypatch.setitem(data.LIMITS, "luck", 0.1)
        waiting.nexon.latency = 5.0

    waiting.remember, waiting.cut = remember, cut
    return waiting


PRESSES = {
    "내가 연 카드": (1, LUCK, {"opened_by": 1}),
    "친구가 누른 채널의 카드": (3, LUCK, {"opened_by": 1}),
    "새로고침": (1, REFRESH, {"opened_by": 1, "ephemeral": True}),
}


@pytest.mark.parametrize("who", PRESSES)
async def test_an_outage_shows_the_last_values(outage, who):
    """불러온 값이 있는데 `거의 다 됐어요` 로 가리지 않는다."""
    user_id, custom_id, options = PRESSES[who]
    await outage.remember()
    for at in (60.0, 65.0):  # 30초 안에 또 눌러도 같다
        click = await press(outage, user_id, custom_id, at=at, **options)
        assert files(click.result)[0].filename == "compare.webp"
        assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
        assert texts.RETRY in labels(click.result)
    assert luck_wait._watches == {}


@pytest.mark.parametrize("who", PRESSES)
async def test_an_outage_without_last_values_is_said(outage, who):
    user_id, custom_id, options = PRESSES[who]
    await outage.remember(hours=25)
    click = await press(outage, user_id, custom_id, at=60.0, **options)
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    assert files(click.result) == [] and luck_wait._watches == {}


async def test_an_outage_behind_a_lookup_in_the_background(outage):
    """회차가 그 사람의 값을 받으며 넥슨을 기다리고 있다."""
    await outage.remember()
    worlds = await data.participants(outage.deps, outage.guild)
    behind = [
        asyncio.create_task(data.refresh(outage.deps, p, "luck", background=True))
        for p in worlds[Realm.MAIN]
    ]
    await asyncio.sleep(0.02)
    click = await press(outage, 1, at=60.0)
    assert files(click.result)[0].filename == "compare.webp"
    assert click.result["embed"].description == texts.COMPARE_UNAVAILABLE
    for task in behind:
        task.cancel()
    await asyncio.wait(behind)


async def test_a_long_calculation_with_a_last_value_keeps_it(outage, monkeypatch):
    """넥슨은 답하는데 모두의 계산이 길다. 24시간 안의 값이 있으면 그것으로 카드를 낸다."""
    await outage.remember()
    outage.nexon.latency = 0.0

    async def slow(*args):
        await asyncio.sleep(1.0)

    monkeypatch.setattr(data, "summarize", slow)
    click = await press(outage, 1, at=60.0)
    assert files(click.result)[0].filename == "compare.webp"
    assert luck_wait._watches == {}


# ── 켜지고 꺼질 때 ──────────────────────────────────────────────────────────


async def test_it_ends_when_the_bot_goes_down(waiting):
    await press(waiting)
    task = luck_wait._watches[1].task
    await luck_wait.stop()
    assert task.cancelled() and luck_wait._watches == {}


async def test_the_bot_wires_the_end_of_filling(monkeypatch):
    async def nothing(*args, **kwargs):
        return []

    monkeypatch.setattr(luck_fill, "on_done", None)
    monkeypatch.setattr(core.emojis, "sync", nothing)
    monkeypatch.setattr(core, "start_scheduler", lambda *args: None)
    bot = core.MapleMateBot(deps=object(), dev_guild_id=None)
    monkeypatch.setattr(bot.tree, "sync", nothing)
    await bot.setup_hook()
    assert luck_fill.on_done is luck_wait.wake


async def test_a_restarted_bot_shows_where_it_is(waiting):
    """멈춰 있던 앞의 안내에서 `새로고침` 을 누른다. 퍼센트는 저장한 날에서 나와 줄지 않는다."""
    received(waiting, 1, 227)
    first = await press(waiting)
    await luck_wait.stop()
    data._values.clear()
    luck_fill._paused.clear()
    click = await press_refresh(waiting, first)
    assert read(click.result)[1] == "★★★★★★☆☆☆☆ **62%**"


async def test_the_percent_does_not_go_down_at_midnight(waiting, monkeypatch):
    received(waiting, 1, 227)
    people = [1]
    before = (await luck_fill.progress(waiting.deps, people))[1].percent
    late = datetime.now(KST) + timedelta(days=1)
    clock = SimpleNamespace(now=lambda tz=None: late)
    monkeypatch.setattr(luck_fill, "datetime", clock)
    after = (await luck_fill.progress(waiting.deps, people))[1].percent
    assert (before, after) == (62, 62)
