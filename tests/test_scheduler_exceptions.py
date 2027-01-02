"""스케줄러의 예외 (#186) — ADR-0036 '예외 상황' 표의 문구와 버튼을 문서에서 읽어 화면과 견준다."""
# ruff: noqa: F811  (다른 파일의 픽스처를 쓴다)

from __future__ import annotations

import logging
import re
from datetime import datetime
from pathlib import Path

import discord
import pytest

from maple_mate.bot import texts
from maple_mate.bot.canvas import ACCENT
from maple_mate.bot.embeds import Mate
from maple_mate.nexon.client import KST
from maple_mate.onboarding import start
from maple_mate.scheduler import fetch, home, week
from maple_mate.scheduler.category_filter import BUCKET_GUILD
from maple_mate.scheduler.service import Subscription

from .card_helpers import tinted
from .test_scheduler_fetch import error
from .test_scheduler_home import (  # noqa: F401
    ALERT,
    PLAN,
    REFRESH,
    RETRY,
    SETTINGS,
    _changed,
    _items,
    _picture,
    _state,
    _states,
    _words,
    bot,
    mine,
    press,
)
from .test_scheduler_open import ME, _http_error

_DOWN = "OPENAPI00011"
_ALL = ("bean", "star", "snail")
_STALE = "09:40 기준 · 지금 값이 아니에요"
_MAINTENANCE = "지금은 넥슨 점검 중이라 새로 불러올 수 없어요"


@pytest.fixture
def clock(monkeypatch):
    """화면이 보는 시각. clock(시, 분, day=…) 로 옮긴다."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return move.at

    def move(hour, minute, *, day=28):
        move.at = datetime(2026, 12, day, hour, minute, tzinfo=KST)

    move(21, 4)
    for module in (fetch, home, week):
        monkeypatch.setattr(module, "datetime", Clock)
    return move


def _down(mine, *ocids: str) -> None:
    mine.nexon.answers |= dict.fromkeys(ocids or _ALL, error(_DOWN))


# ── 예외 표 ─────────────────────────────────────────────────────────────────


def _table() -> dict[str, tuple[str, str, str]]:
    """상황 → (화면, 문구, 복구 동작)."""
    adr = Path(__file__).parents[1] / "docs/adr/0036-dm-personal-scheduler.md"
    [section] = re.findall(
        r"^## 예외 상황\n(.*?)^## ", adr.read_text(encoding="utf-8"), re.M | re.S
    )
    rows = [
        line.strip("| ").split(" | ") for line in section.splitlines() if "|" in line
    ]
    return {cells[0]: tuple(cells[1:]) for cells in rows[2:]}


async def _no_key(mine, press, clock):
    mine.has_key = False
    return _changed(await press())


async def _wrong_key(mine, press, clock):
    return start.key_rejected()  # 봇 DM 의 제출은 test_onboarding_start 가 본다


async def _dead_key(mine, press, clock):
    mine.invalid = True
    return _changed(await press())


async def _down_with_values(mine, press, clock):
    clock(9, 40)
    await press()
    clock(21, 4)
    _down(mine)
    return _changed(await press())


async def _down_without_values(mine, press, clock):
    _down(mine)
    return _changed(await press())


async def _nothing_registered(mine, press, clock):
    mine.nexon.answers = {ocid: _state("빈") for ocid in _ALL}
    return _changed(await press())


async def _some_failed(mine, press, clock):
    _down(mine, "star")
    return _changed(await press())


async def _dm_blocked(mine, press, clock):
    blocked = _http_error(discord.Forbidden, 403)
    clicked = await press("mm:sch:open", guild_id=1, blocked=blocked)
    assert clicked.last("send")["ephemeral"] is True
    return clicked.last("edit")


async def _alerts_stopped(mine, press, clock):
    mine.dm_stopped = True
    return _changed(await press())


async def _alerts_apart(mine, press, clock):
    mine.apart, mine.guilds = True, []
    return _changed(await press())


async def _too_often(mine, press, clock):
    await press("mm:sch:refresh")
    clicked = await press("mm:sch:refresh", at=3)
    assert clicked.steps == ["send"] and clicked.last("send")["ephemeral"] is True
    return clicked.last("send")


async def _broken(mine, press, clock):
    mine.nexon.answers = None
    return _changed(await press())


async def _wednesday_failed(mine, press, clock):
    clock(21, 4, day=31)
    mine.nexon.past["2026-12-30"] = error(_DOWN)
    screen = (await press("mm:sch:last:bean")).last("edit")
    assert "받지 못함" in _words(mine)
    return screen


async def _eleventh_character(mine, press, clock):
    mine.characters = [(f"o{i}", f"이름{i}") for i in range(11)]
    for i in range(10):
        await press(f"mm:sch:last:o{i}", at=i)
    return (await press("mm:sch:last:o10", at=10)).last("edit")


async def _asked_too_many_days(mine, press, clock):
    mine.nexon.answers["bean"] = error(_DOWN)
    for i in range(21):
        await press("mm:sch:last:bean", at=i * 10)
    return (await press("mm:sch:last:bean", at=210)).last("edit")


# 상황 → (만드는 함수, 버튼의 id 들)
_SITUATIONS = {
    "키 미등록": (_no_key, ["mm:start:key", None]),
    "키가 맞지 않음": (_wrong_key, ["mm:start:key", None]),
    "키 무효": (_dead_key, ["mm:start:key", None]),
    "넥슨 장애·점검, 오늘 받은 값 있음": (
        _down_with_values,
        ["mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "넥슨 장애·점검, 오늘 받은 값 없음": (
        _down_without_values,
        ["mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "인게임 스케줄러에 등록한 것이 없음": (
        _nothing_registered,
        ["mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "일부 캐릭터를 불러오지 못함": (
        _some_failed,
        ["mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "지난 기록의 일부 날을 불러오지 못함": (
        _wednesday_failed,
        ["mm:sch:back:bean", "mm:sch:home"],
    ),
    "하루에 지난 기록을 볼 수 있는 캐릭터를 다 봄": (
        _eleventh_character,
        ["mm:sch:back:o10", "mm:sch:home"],
    ),
    "못 받은 날을 거듭 물어 하루에 부를 수(150회)를 다 씀": (
        _asked_too_many_days,
        ["mm:sch:back:bean", "mm:sch:home"],
    ),
    "`DM에서 스케줄러 열기` 실패": (_dm_blocked, ["mm:sch:open"]),
    "DM 차단으로 알림을 못 보냄": (
        _alerts_stopped,
        ["mm:me:alert:resume", "mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "정기 알림을 보내지 못했고 지금 함께 있는 서버가 없음": (
        _alerts_apart,
        [None, "mm:sch:refresh", "mm:me:home", "mm:plan:new"],
    ),
    "너무 자주 누름": (_too_often, ["mm:sch:refresh"]),
    "봇 내부 오류": (_broken, ["mm:sch:home"]),
}


def test_every_row_of_the_table_is_here():
    assert _table().keys() == _SITUATIONS.keys()


@pytest.mark.parametrize("situation", _SITUATIONS)
async def test_the_table_and_the_screens_agree(
    mine, press, clock, monkeypatch, situation
):
    make, ids = _SITUATIONS[situation]
    if make is _broken:

        async def broken(*args, **kwargs):
            raise RuntimeError

        monkeypatch.setattr(fetch, "load", broken)
    screen = await make(mine, press, clock)
    look, wording, recovery = _table()[situation]
    embed = screen["embed"]
    said = f"{embed.title or ''}\n{embed.description or ''}"
    for sentence in re.sub(r" \(.*\)", "", wording).split(". "):
        assert sentence in said
    buttons = _items(screen)[1]
    assert set(re.findall(r"`(.+?)`", recovery)) <= {label for label, _ in buttons}
    assert [custom_id for _, custom_id in buttons] == ids
    if "기준" in look:
        assert set(re.findall(r"`(.+?)`", look)) <= set(_words(mine))


@pytest.mark.parametrize(
    ("situation", "mate"),
    [
        ("키 미등록", Mate.HELLO),
        ("인게임 스케줄러에 등록한 것이 없음", Mate.HELLO),
        ("키 무효", Mate.STUCK),
        ("`DM에서 스케줄러 열기` 실패", Mate.STUCK),
        ("넥슨 장애·점검, 오늘 받은 값 없음", Mate.SLEEP),
        ("넥슨 장애·점검, 오늘 받은 값 있음", None),  # 카드가 이미 크다
        ("일부 캐릭터를 불러오지 못함", None),
    ],
)
async def test_the_mascot_tells_the_situation(mine, press, clock, situation, mate):
    make, _ = _SITUATIONS[situation]
    embed = (await make(mine, press, clock))["embed"]
    assert embed.thumbnail.url == (mate and mate.value)


# ── 키 무효 ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("custom_id", ["mm:sch:home", "mm:sch:refresh", "mm:sch:char"])
async def test_a_dead_key_does_not_ask_nexon(mine, press, custom_id):
    mine.invalid = True
    screen = _changed(await press(custom_id, value="bean"))
    assert screen["embed"].title == texts.KEY_DEAD_TITLE
    assert screen["attachments"] == [] and mine.nexon.calls == []


@pytest.mark.parametrize("known", [False, True])
async def test_a_key_that_dies_while_asking_is_not_an_outage(mine, press, clock, known):
    if known:  # 오늘 받은 값이 있어도 키를 다시 받는다
        clock(9, 40)
        await press()
        clock(21, 4)
    mine.nexon.answers["star"] = error("OPENAPI00005")
    screen = _changed(await press())
    assert screen["embed"].title == texts.KEY_DEAD_TITLE
    assert _items(screen)[1][0] == ("키 다시 등록", "mm:start:key")


# ── 넥슨 장애 ───────────────────────────────────────────────────────────────


async def test_the_card_of_the_last_values(mine, press, clock):
    screen = await _down_with_values(mine, press, clock)
    assert len(screen["attachments"]) == 1
    words = _words(mine)
    assert {"5개 남음", "주간·월간 9개", _STALE} <= set(words)
    assert {"핑크빈", "별사탕", "초록달팽이"} <= set(words)
    assert sum(tinted(color, ACCENT) for *_, color in mine.words) == 1
    assert screen["embed"].description == _MAINTENANCE
    assert screen["embed"].footer.text == "NEXON Open API"  # 시각은 알약에만
    assert _items(screen) == (None, [RETRY, SETTINGS, PLAN])


@pytest.mark.parametrize("left", [True, False])
@pytest.mark.parametrize("count", [1, 3])
async def test_the_last_values_look_the_same(mine, press, clock, left, count):
    """한 명의 할 일 목록과 다 끝낸 날에도 표시만 붙는다. 마지막 값으로는 움직이지 않는다."""
    mine.characters = mine.characters[-count:]
    if not left:
        done = {ocid: _state(name, done=3) for ocid, name in mine.characters}
        mine.nexon.answers |= done
    clock(9, 40)
    await press()
    usual = _words(mine)
    clock(21, 4)
    _down(mine)
    screen = _changed(await press())
    assert sorted(_words(mine)) == sorted([*usual, _STALE])
    assert _picture(screen) == ("scheduler.webp", 1)
    assert _items(screen) == (None, [RETRY, SETTINGS, PLAN])


async def test_the_oldest_time_is_shown(mine, press, clock):
    clock(9, 40)
    await press()
    clock(12, 0)
    _down(mine, "star")
    await press()
    clock(21, 4)
    _down(mine)
    await press()
    assert _STALE in _words(mine)


async def test_only_characters_with_a_value_are_shown(mine, press, clock):
    clock(9, 40)
    _down(mine, "star")
    await press()
    clock(21, 4)
    _down(mine)
    await press()
    assert "3개 남음" in _words(mine) and "별사탕" not in _words(mine)


@pytest.mark.parametrize("filled", [False, True])
async def test_yesterday_does_not_count(mine, press, clock, filled):
    if filled:
        clock(23, 50, day=27)
        await press()
        clock(0, 1)
    _down(mine)
    screen = _changed(await press())
    assert screen["embed"].description == texts.SCHEDULER_UNAVAILABLE
    assert screen["attachments"] == []


async def test_values_with_nothing_registered_are_not_a_card(mine, press, clock):
    await _nothing_registered(mine, press, clock)
    clock(22, 0)
    _down(mine)
    screen = _changed(await press())
    assert screen["embed"].description == texts.SCHEDULER_UNAVAILABLE


async def test_retry_returns_to_the_usual_home(mine, press, clock):
    answers = dict(mine.nexon.answers)
    await _down_with_values(mine, press, clock)
    mine.nexon.answers = answers
    screen = _changed(await press("mm:sch:refresh"))
    assert _STALE not in _words(mine)
    assert _items(screen)[1] == [REFRESH, SETTINGS, PLAN]
    assert (await press("mm:sch:refresh", at=3)).steps == ["send"]  # 10초 제한


@pytest.mark.parametrize("code", ["OPENAPI00003", "OPENAPI00004"])
async def test_characters_nexon_does_not_cover(mine, press, clock, code):
    mine.nexon.answers["star"] = error(code)
    assert _changed(await press())["embed"] is None  # 이유를 적지 않는다
    clock(21, 10)
    mine.nexon.answers = dict.fromkeys(_ALL, error(code))
    assert _changed(await press())["embed"].description == texts.SCHEDULER_EMPTY
    clock(21, 20)
    mine.nexon.answers["bean"] = error(_DOWN)
    assert _changed(await press())["embed"].description == _MAINTENANCE


async def test_a_character_opened_in_an_outage(mine, press, clock):
    """상세를 보여 줄 수 없으면 홈의 화면이 나온다."""
    clock(9, 40)
    await press("mm:sch:char", value="bean")
    clock(21, 4)
    _down(mine)
    screen = _changed(await press("mm:sch:char:bean"))
    assert screen["embed"].description == _MAINTENANCE
    assert _states(mine) == 6


# ── 일부만 못 받음 ──────────────────────────────────────────────────────────


async def test_the_reason_comes_first(mine, press, clock):
    clock(9, 40)
    await press()
    clock(21, 4)
    mine.subscription = Subscription(ME, 21, frozenset({BUCKET_GUILD}), enabled=False)
    _down(mine, "star")
    screen = _changed(await press())
    assert screen["embed"].description == (
        "별사탕은 지금 불러올 수 없어요\n알림이 꺼져 있어요 · 길드 숨김"
    )
    assert screen["embed"].footer.text == "2026-12-28 21:04 기준 · NEXON Open API"
    assert "3개 남음" in _words(mine) and "별사탕" not in _words(mine)  # 09:40 의 값
    menu, buttons = _items(screen)
    assert [ocid for _, ocid in menu] == ["bean", "snail"]
    assert buttons == [ALERT, REFRESH, SETTINGS, PLAN]


async def test_many_reasons_are_one_line(mine, press, clock):
    mine.characters = [("star", "별*사탕"), ("snail", "초록달팽이"), ("bean", "핑크빈")]
    _down(mine, "star", "snail")
    screen = _changed(await press())
    assert screen["embed"].description == "별\\*사탕 외 1개는 지금 불러올 수 없어요"


# ── 밖으로 나가지 않는 것 ───────────────────────────────────────────────────


async def test_what_nexon_said_stays_out(mine, press, clock, caplog):
    caplog.set_level(logging.DEBUG)
    for make in (_down_with_values, _some_failed):
        screen = await make(mine, press, clock)
        assert "원문" not in str(screen["embed"].to_dict())
    assert "원문" not in caplog.text and "개인 키" not in caplog.text
    assert "암호문" not in caplog.text


async def test_the_detail_uses_only_new_values(mine, press, clock):
    """09:40 의 값으로 상세를 그리지 않는다."""
    clock(9, 40)
    await press()
    clock(21, 4)
    _down(mine, "bean")
    screen = _changed(await press("mm:sch:char", value="bean"))
    assert "핑크빈은 지금 불러올 수 없어요" in screen["embed"].description
