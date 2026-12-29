"""한 사람의 최근 7일 강화 요약과 그 저장 (#117)."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from maple_mate.bot.status import Missing
from maple_mate.compare import data
from maple_mate.compare.context import Player
from maple_mate.history import luck, potential_service, service
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .compare_helpers import GUILD_ID, attempt, personal_key

ODD = "아무도 모르는 장비"  # 세트도 시드도 아니라 레벨을 모른다


def _days_ago(days: int) -> str:
    return (datetime.now(KST).date() - timedelta(days=days)).isoformat()


def _cube(before: str, *, kind: str = "수상한 큐브", result: str = "성공") -> dict:
    return attempt(0, 0, result=result) | {
        "cube_type": kind,
        "before_potential_option": [{"value": "x", "grade": before}],
        "before_additional_potential_option": [{"value": "x", "grade": "레어"}],
    }


async def _ask(server, user_id: int = 1) -> data.Got:
    player = Player(**vars(server.targets[Realm.MAIN][user_id - 1]), owner="별명")
    return await data.refresh(server.deps, player, "luck")


def _age(minutes: float) -> None:
    """받아 둔 값이 minutes 분 전에 받은 것이 되게 한다."""
    for store in (data._values, data._failed):
        for key, got in store.items():
            store[key] = got._replace(at=got.at - timedelta(minutes=minutes))


# ── 부르는 수 ───────────────────────────────────────────────────────────────


async def test_seven_days_of_three_histories(server):
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    await _ask(server)
    kinds = Counter(kind for _, kind, _ in server.nexon.history)
    assert kinds == {"starforce": 7, "cube": 7, "potential": 7}
    days = {day for *_, day in server.nexon.history}
    assert days == {_days_ago(i) for i in range(7)}
    assert {key for key, *_ in server.nexon.history} == {personal_key(1)}


async def test_kept_for_fifteen_minutes(server, monkeypatch):
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    first = await _ask(server)
    _age(14)
    assert (await _ask(server)).value == first.value
    assert len(server.nexon.history) == 21

    # 지난 날짜는 날마다 저장한 것을 쓰고 오늘만 다시 받는다.
    async def stored(session_factory, account, *kind_and_day):
        *_, day, now = kind_and_day
        return None if day == now.astimezone(KST).date() else []

    _age(2)
    monkeypatch.setattr(service, "_cached_records", stored)
    monkeypatch.setattr(potential_service, "_cached", stored)
    await _ask(server)
    again = server.nexon.history[21:]
    assert Counter(day for *_, day in again) == {_days_ago(0): 3}


async def test_two_clicks_share_one_lookup(server):
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    one, two = await asyncio.gather(_ask(server), _ask(server))
    assert one == two and len(server.nexon.history) == 21


async def test_one_account_is_read_once_for_two_characters(server):
    """서버마다 대표가 달라도 같은 사람의 값이다. 겹쳐 물어도 한 번만 읽는다."""
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    mine = Player(**vars(server.targets[Realm.MAIN][0]), owner="별명")
    other = replace(mine, ocid="o1c", guild_id=2)
    one, two = await asyncio.gather(
        *(data.refresh(server.deps, player, "luck") for player in (mine, other))
    )
    assert one == two and len(server.nexon.history) == 21


async def test_no_record_is_an_answer_for_fifteen_minutes(server):
    """실패처럼 30초 뒤에 다시 묻지 않는다. 묻는지는 참여자를 읽은 수로 본다."""
    server.fill(1)
    assert (await _ask(server)).value is Missing.NO_HISTORY
    _age(14)
    assert (await _ask(server)).value is Missing.NO_HISTORY
    assert server.asked == [1]
    _age(2)
    await _ask(server)
    assert server.asked == [1, 1]


async def test_the_same_character_does_not_share_the_account(server):
    """대표 캐릭터가 같아도 개인 키로 읽은 값은 사람마다 다르다. 겹쳐 물어도 같다."""
    server.fill(4)
    for index in (1, 2, 3):
        server.targets[Realm.MAIN][index] = replace(
            server.targets[Realm.MAIN][index], ocid="o1"
        )
    server.strengthen(1, attempt(15, 16))
    server.strengthen(2, *[attempt(15, 15, result="실패(유지)")] * 9, attempt(15, 16))
    server.nexon.fail[personal_key(4)] = "OPENAPI00005"
    everyone = (1, 2, 3, 4)
    for _ in range(2):  # 두 번째는 받아 둔 값이다
        got = await asyncio.gather(*(_ask(server, uid) for uid in everyone))
        one, two, three, four = (g.value for g in got)
        assert one.value > 80 and two.value < 20
        assert (three, four) == (Missing.NO_HISTORY, Missing.UNAVAILABLE)
        assert sorted(server.asked) == [1, 2, 3, 4]


# ── 값 ──────────────────────────────────────────────────────────────────────


async def test_only_ten_stars_and_up_count(server):
    server.fill(4)
    server.strengthen(1)
    server.strengthen(2, attempt(3, 4), attempt(9, 10))
    server.strengthen(3, _cube("에픽"), kind="cube")  # 잠재만 돌렸다
    server.strengthen(4, attempt(10, 11))
    for user_id in (1, 2, 3):
        assert (await _ask(server, user_id)).value is Missing.NO_HISTORY
    assert isinstance((await _ask(server, 4)).value, data.Luck)
    calls = len(server.nexon.history)
    _age(14)  # 기록이 없는 것도 답이다. 바로 다시 묻지 않는다
    for user_id in (1, 2, 3):
        await _ask(server, user_id)
    assert len(server.nexon.history) == calls


async def test_tier_ups_are_potential_and_additional_together(server):
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    server.strengthen(
        1,
        _cube("에픽"),
        _cube("유니크"),
        _cube("레전드리"),  # 같은 등급 안의 성공
        _cube("에픽", result="실패"),
        _cube("레전드리", kind="수상한 에디셔널 큐브"),
        kind="cube",
    )
    assert (await _ask(server)).value.tierups == 3


@pytest.mark.parametrize(
    ("score", "top"),
    [(100.0, 0), (99.2, 0), (99.0, 1), (92.4, 8), (1.0, 99), (0.9, 100), (0.0, 100)],
)
def test_the_whole_percent_on_the_card(score, top):
    assert luck.top_percent(score) == top


# ── 장비 레벨 ───────────────────────────────────────────────────────────────


async def test_worn_gear_is_read_only_for_an_unknown_level(server):
    server.fill(2)
    server.strengthen(1, attempt(15, 16), attempt(3, 4, item=ODD))
    await _ask(server, 1)
    assert server.nexon.calls["o1"] == 0
    server.nexon.worn["o2"] = [
        {"item_name": ODD, "item_base_option": {"base_equipment_level": 200}}
    ]
    server.strengthen(2, attempt(15, 16, item=ODD))
    # 최초 등록 캐릭터가 아니라 카드에 서는 대표의 장비다.
    assert isinstance((await _ask(server, 2)).value, data.Luck)
    assert server.nexon.calls == {"o2": 1}
    assert server.errors == []


async def test_gear_without_a_level_is_left_out_and_reported(server):
    server.fill(1)
    server.nexon.fail["o1"] = "OPENAPI00001"
    server.strengthen(1, attempt(15, 16, item=ODD))
    assert (await _ask(server)).value is Missing.NO_HISTORY
    [row] = server.errors
    assert (row["error_type"], row["detail"]) == ("unmatched_equipment", ODD)
    assert row["discord_user_id"] == 1


# ── 못 받을 때 ──────────────────────────────────────────────────────────────


async def test_a_rejected_key_stops_early_and_is_asked_again_later(server):
    server.fill(1)
    server.nexon.fail[personal_key(1)] = "OPENAPI00005"
    assert (await _ask(server)).value is Missing.UNAVAILABLE
    assert len(server.nexon.history) <= 4  # 나머지 날짜는 부르지 않는다
    [row] = server.errors
    assert (row["error_type"], row["discord_user_id"]) == ("auth_invalid", 1)
    calls = len(server.nexon.history)
    _age(0.4)
    await _ask(server)
    assert len(server.nexon.history) == calls
    _age(0.2)
    server.nexon.fail.clear()
    server.strengthen(1, attempt(15, 16))
    assert isinstance((await _ask(server)).value, data.Luck)


async def test_slow_people_are_left_out(server, monkeypatch):
    monkeypatch.setitem(data.LIMITS, "luck", 0.1)
    server.fill(1)
    server.nexon.latency = 0.03
    started = time.monotonic()
    assert (await _ask(server)).value is Missing.UNAVAILABLE
    assert time.monotonic() - started < 0.5
    calls = len(server.nexon.history)
    await asyncio.sleep(0.1)
    assert len(server.nexon.history) == calls  # 뒤에서 계속 부르지 않는다


@pytest.mark.parametrize(("seconds", "arrives"), [(7.5, True), (8.5, False)])
async def test_a_person_has_eight_seconds(server, monkeypatch, seconds, arrives):
    """기다리지 않고 이벤트 루프의 시계를 seconds 초 앞으로 돌린다."""
    server.fill(1)
    loop, passed = asyncio.get_running_loop(), 0.0
    clock = loop.time
    monkeypatch.setattr(loop, "time", lambda: clock() + passed)

    async def summarize(deps, target, now):
        nonlocal passed
        passed = seconds
        await asyncio.sleep(0.01)
        return luck.Summary(8, 0)

    monkeypatch.setattr(data, "summarize", summarize)
    value = (await _ask(server)).value
    assert value == (data.Luck(92, 0) if arrives else Missing.UNAVAILABLE)


async def test_people_who_quit_are_not_read(server):
    """값을 모으는 사이에 참여를 그만두었다."""
    server.fill(1)
    player = Player(**vars(server.targets[Realm.MAIN][0]), owner="별명")
    server.has_key.clear()
    got = await data.refresh(server.deps, player, "luck")
    assert got.value is Missing.UNAVAILABLE
    assert server.asked == [1] and server.nexon.history == []


# ── 비밀 ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("trouble", ["none", "rejected", "slow", "database", "cipher"])
async def test_the_key_never_leaves(server, monkeypatch, caplog, trouble):
    """평문 키, 암호문, 계정 식별자가 로그, error_log, 받아 둔 값 어디에도 없다."""
    caplog.set_level(logging.DEBUG)
    server.fill(1)
    server.strengthen(1, attempt(15, 16))
    key = personal_key(1)
    targets = await data.get_history_targets(None, GUILD_ID, [1])
    secrets = {key, targets[0].api_key_encrypted, server.cipher.account_key(key)}

    async def same_target(*args):
        return targets

    async def broken(session_factory, account, *args):
        raise RuntimeError(f"[parameters: {account} {key}]")

    monkeypatch.setattr(data, "get_history_targets", same_target)
    if trouble == "rejected":
        server.nexon.fail[key] = "OPENAPI00005"
    elif trouble == "slow":
        monkeypatch.setitem(data.LIMITS, "luck", 0.01)
        server.nexon.latency = 0.05
    elif trouble == "database":
        monkeypatch.setattr(service, "_store_records", broken)
    elif trouble == "cipher":
        targets[0] = replace(targets[0], api_key_encrypted="tampered-token")
        secrets.add("tampered-token")
    got = await _ask(server)
    assert isinstance(got.value, Missing) is (trouble != "none")
    written = caplog.text + str(server.errors) + str(data._values) + str(data._failed)
    assert not [secret for secret in secrets if secret in written]
