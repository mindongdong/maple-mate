"""한 사람의 최근 1년 강화 요약과 그 저장 (#117, #400)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from maple_mate.bot.status import Missing
from maple_mate.compare import data
from maple_mate.compare.context import Player
from maple_mate.history import luck, service
from maple_mate.history.starforce_data import MIN_TRIES
from maple_mate.nexon.client import KST
from maple_mate.registration.realm import Realm

from .compare_helpers import GUILD_ID, LUCKY, attempt, personal_key

ODD = "아무도 모르는 장비"  # 세트도 시드도 아니라 레벨을 모른다


def _days_ago(days: int) -> str:
    return (datetime.now(KST).date() - timedelta(days=days)).isoformat()


async def _ask(server, user_id: int = 1) -> data.Got:
    player = Player(**vars(server.targets[Realm.MAIN][user_id - 1]), owner="별명")
    return await data.refresh(server.deps, player, "luck")


def _age(minutes: float) -> None:
    """받아 둔 값이 minutes 분 전에 받은 것이 되게 한다."""
    for store in (data._values, data._failed):
        for key, got in store.items():
            store[key] = got._replace(at=got.at - timedelta(minutes=minutes))


# ── 부르는 수 ───────────────────────────────────────────────────────────────


async def test_only_today_of_starforce_is_asked(server):
    """지난 1년은 미리 받아 둔 것을 읽는다."""
    server.fill(1)
    server.strengthen(1, *LUCKY)
    await _ask(server)
    assert server.nexon.history == [(personal_key(1), "starforce", _days_ago(0))]


async def test_a_year_of_records_counts(server):
    server.fill(1)
    days = (0, 1, 100, 200, 364, 365)
    server.strengthen(
        1, *(attempt(17, 18, day=_days_ago(day)) for day in days for _ in range(6))
    )
    assert (await _ask(server)).value.tries == 30  # 365일 전의 것은 빠진다


@pytest.mark.parametrize("gap", [7, 8])
async def test_a_short_gap_is_filled_on_the_spot(server, gap):
    """오늘까지 gap 일이 비었다. 7일까지는 그 자리에서 받고, 더 비면 넥슨을 부르지 않는다."""
    server.fill(1)
    server.unfilled = {1}
    server.strengthen(1, *LUCKY)
    account = server.cipher.account_key(personal_key(1))
    today = datetime.now(KST)
    for day in range(gap, 365):
        server.stored[account, today.date() - timedelta(days=day)] = today, []
    value = (await _ask(server)).value
    if gap == 7:
        assert isinstance(value, data.Luck)
        assert {day for *_, day in server.nexon.history} == {
            _days_ago(day) for day in range(7)
        }
    else:
        assert value is Missing.LOADING and server.nexon.history == []


async def test_kept_for_forty_minutes(server):
    server.fill(1)
    server.strengthen(1, *LUCKY)
    first = await _ask(server)
    _age(39)
    assert (await _ask(server)).value == first.value
    assert len(server.nexon.history) == 1
    _age(2)
    server.stored.clear()  # 오늘 받은 것은 5분이 지나 낡았다
    await _ask(server)
    assert [day for *_, day in server.nexon.history] == [_days_ago(0)] * 2


async def test_two_people_at_a_time_are_read(server, monkeypatch):
    """1년 치를 한꺼번에 읽으면 메모리가 튄다."""
    server.fill(6)
    running, most = 0, 0

    async def stored_attempts(*args):
        nonlocal running, most
        running += 1
        most = max(most, running)
        await asyncio.sleep(0.01)
        running -= 1
        return []

    monkeypatch.setattr(luck, "stored_attempts", stored_attempts)
    await asyncio.gather(*(_ask(server, uid) for uid in range(1, 7)))
    assert most == 2


async def test_the_screen_does_not_wait_for_a_long_background_lookup(
    server, monkeypatch
):
    """봇이 막 떠서 뒤의 계산이 오래 걸려도 화면은 8초까지만 기다린다."""
    monkeypatch.setitem(data.LIMITS, "luck", 0.05)
    server.fill(1)
    server.nexon.latency = 0.3
    player = Player(**vars(server.targets[Realm.MAIN][0]), owner="별명")
    behind = asyncio.create_task(
        data.refresh(server.deps, player, "luck", background=True)
    )
    await asyncio.sleep(0.01)
    started = time.monotonic()
    assert (await _ask(server)).value is Missing.UNAVAILABLE
    assert time.monotonic() - started < 0.2
    assert (await behind).value is Missing.NO_HISTORY  # 뒤의 계산은 끝까지 간다
    assert (await _ask(server)).value is Missing.NO_HISTORY


async def test_two_clicks_share_one_lookup(server):
    server.fill(1)
    server.strengthen(1, *LUCKY)
    one, two = await asyncio.gather(_ask(server), _ask(server))
    assert one == two and len(server.nexon.history) == 1


async def test_one_account_is_read_once_for_two_characters(server):
    """서버마다 대표가 달라도 같은 사람의 값이다. 겹쳐 물어도 한 번만 읽는다."""
    server.fill(1)
    server.strengthen(1, *LUCKY)
    mine = Player(**vars(server.targets[Realm.MAIN][0]), owner="별명")
    other = replace(mine, ocid="o1c", guild_id=2)
    one, two = await asyncio.gather(
        *(data.refresh(server.deps, player, "luck") for player in (mine, other))
    )
    assert one == two and len(server.nexon.history) == 1


async def test_no_record_is_an_answer_for_forty_minutes(server):
    """실패처럼 30초 뒤에 다시 묻지 않는다. 묻는지는 참여자를 읽은 수로 본다."""
    server.fill(1)
    assert (await _ask(server)).value is Missing.NO_HISTORY
    _age(39)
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
    server.strengthen(1, *LUCKY)
    server.strengthen(2, *[attempt(15, 15, result="실패(유지)")] * 29, attempt(15, 16))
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
    server.strengthen(3, attempt(0, 0), kind="cube")  # 잠재만 돌렸다
    server.strengthen(4, *[attempt(10, 11)] * 30)
    for user_id in (1, 2, 3):
        assert (await _ask(server, user_id)).value is Missing.NO_HISTORY
    assert isinstance((await _ask(server, 4)).value, data.Luck)
    calls = len(server.nexon.history)
    _age(39)  # 기록이 없는 것도 답이다. 바로 다시 묻지 않는다
    for user_id in (1, 2, 3):
        await _ask(server, user_id)
    assert len(server.nexon.history) == calls


async def test_tries_are_the_ones_the_luck_was_made_of(server):
    """성공, 실패, 파괴를 한 번씩 센다. 10성 아래와 레벨을 모르는 장비는 세지 않는다."""
    server.fill(1)
    server.strengthen(
        1,
        *[attempt(3, 4)] * 7,
        attempt(9, 10),
        *[attempt(15, 16, item=ODD)] * 3,
        attempt(15, 16),
        *[attempt(16, 16, result="실패(유지)")] * 34,
        attempt(16, 12, result="파괴"),
        attempt(12, 13),
    )
    assert (await _ask(server)).value.tries == 37


async def test_thirty_tries_are_enough(server):
    server.fill(2)
    server.strengthen(1, *LUCKY[:29], attempt(9, 10))
    server.strengthen(2, *LUCKY)
    assert (await _ask(server, 1)).value is Missing.FEW_TRIES
    assert (await _ask(server, 2)).value.tries == MIN_TRIES == 30
    _age(39)  # 적은 것도 답이다. 바로 다시 묻지 않는다
    assert (await _ask(server, 1)).value is Missing.FEW_TRIES
    assert server.asked == [1, 2]
    _age(2)
    await _ask(server, 1)
    assert server.asked == [1, 2, 1]


async def test_the_luck_does_not_need_the_potential(server):
    """큐브와 재설정 기록이 막혀 있어도 강화 운이 나온다."""
    server.fill(1)
    server.strengthen(1, *LUCKY)
    server.nexon.fail |= {"cube": "OPENAPI00001", "potential": "OPENAPI00001"}
    assert isinstance((await _ask(server)).value, data.Luck)


@pytest.mark.parametrize(
    ("score", "top"),
    [(100.0, 0), (99.2, 0), (99.0, 1), (92.4, 8), (1.0, 99), (0.9, 100), (0.0, 100)],
)
def test_the_whole_percent_on_the_card(score, top):
    assert luck.top_percent(score) == top


# ── 장비 레벨 ───────────────────────────────────────────────────────────────


async def test_worn_gear_is_read_only_for_an_unknown_level(server):
    server.fill(2)
    server.strengthen(1, *LUCKY, attempt(3, 4, item=ODD))
    await _ask(server, 1)
    assert server.nexon.calls["o1"] == 0
    server.nexon.worn["o2"] = [
        {"item_name": ODD, "item_base_option": {"base_equipment_level": 200}}
    ]
    server.strengthen(2, *[attempt(15, 16, item=ODD)] * 30)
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
    assert len(server.nexon.history) <= 2  # 나머지 날짜는 부르지 않는다
    [row] = server.errors
    assert (row["error_type"], row["discord_user_id"]) == ("auth_invalid", 1)
    calls = len(server.nexon.history)
    _age(0.4)
    await _ask(server)
    assert len(server.nexon.history) == calls
    _age(0.2)
    server.nexon.fail.clear()
    server.strengthen(1, *LUCKY)
    assert isinstance((await _ask(server)).value, data.Luck)


async def test_slow_people_are_left_out(server, monkeypatch):
    monkeypatch.setitem(data.LIMITS, "luck", 0.1)
    server.fill(1)
    server.nexon.latency = 0.3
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
        return luck.Summary(8, 35, 17)

    monkeypatch.setattr(data, "summarize", summarize)
    value = (await _ask(server)).value
    assert value == (data.Luck(92, 35, 17) if arrives else Missing.LOADING)


def _slow_count(monkeypatch) -> None:
    """운을 계산하는 것이 화면이 기다리는 시간보다 길다."""
    count = luck.aggregate_starforce

    def slowly(*args):
        time.sleep(0.6)
        return count(*args)

    monkeypatch.setattr(luck, "aggregate_starforce", slowly)
    monkeypatch.setitem(data.LIMITS, "luck", 0.3)


@pytest.mark.parametrize("gear", ["안 물음", "물음", "묻다 실패"])
async def test_a_slow_count_is_not_an_outage(server, monkeypatch, gear):
    """넥슨은 벌써 답했다. 오류로 답했어도 지금 기다리는 것은 계산이다."""
    server.fill(1)
    odd = [] if gear == "안 물음" else [attempt(15, 16, item=ODD)]
    server.strengthen(1, *LUCKY, *odd)
    if gear == "묻다 실패":
        server.nexon.fail["o1"] = "OPENAPI00001"
    _slow_count(monkeypatch)
    assert (await _ask(server)).value is Missing.LOADING
    assert server.nexon.calls["o1"] == (gear != "안 물음") and luck.asking == set()


async def test_gear_that_does_not_come_is_an_outage(server, monkeypatch):
    """지난 기록은 왔는데 장비의 답이 늦다."""
    monkeypatch.setitem(data.LIMITS, "luck", 0.3)
    server.fill(1)
    server.strengthen(1, *LUCKY, attempt(15, 16, item=ODD))

    async def silent(*args):
        await asyncio.sleep(5)

    monkeypatch.setattr(luck, "fetch_equipped_levels", silent)
    assert (await _ask(server)).value is Missing.UNAVAILABLE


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
    server.strengthen(1, *LUCKY)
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
