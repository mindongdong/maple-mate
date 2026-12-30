"""`/비교` 의 값 모으기, 미리 받기, 성능 예산 (#112)."""

from __future__ import annotations

import asyncio
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.compare import commands, data, people, warm
from maple_mate.notification import scheduler
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .compare_helpers import Click, files

PER_POWER = 15  # 기본 1, 계산 재료 12, 길드 2


async def _show(server, custom_id: str | None = None, *, user_id=1, at=0.0) -> Click:
    click = Click(server, user_id, custom_id, opened_by=user_id, at=at)
    if custom_id:
        await commands.handle_component(click)
    else:
        await commands.handle_compare(server.deps, click)
    assert files(click.result), click.result["embed"].description
    return click


async def _warm(server) -> None:
    await warm.run_warm_job(SimpleNamespace(guilds=[server.guild]), server.deps)


def _age(minutes: float) -> None:
    """받아 둔 값을 minutes 분 전에 받은 것으로."""
    past = timedelta(minutes=minutes)
    for key, got in data._values.items():
        data._values[key] = data.Got(got.value, got.at - past)


# ── 넥슨 호출 수 ────────────────────────────────────────────────────────────


async def test_level_costs_one_call_a_person(server):
    server.fill(9)
    await _show(server, "mm:compare:level:main")
    assert server.nexon.total == 9


async def test_power_costs_fifteen_calls_a_person_and_brings_the_level(server):
    server.fill(4)
    await _show(server)
    assert server.nexon.total == 4 * PER_POWER
    await _show(server, "mm:compare:level:main")
    await _show(server, "mm:compare:power:main")
    assert server.nexon.total == 4 * PER_POWER


async def test_only_old_values_are_fetched_again(server):
    server.fill(3)
    await _show(server)
    _age(39)
    await _show(server, at=60)
    assert server.nexon.total == 3 * PER_POWER
    server.join(4, 50_000)
    _age(1)
    await _show(server, at=120)
    # 길드 2회는 넥슨 클라이언트가 기억한다.
    assert server.nexon.calls["o1"] == 2 * 13 and server.nexon.calls["o4"] == 13


async def test_two_people_asking_at_once_share_the_calls(server):
    server.fill(3)
    server.nexon.latency = 0.01
    await asyncio.gather(_show(server, user_id=1), _show(server, user_id=2))
    assert server.nexon.total == 3 * PER_POWER


async def test_material_responses_are_dropped(server):
    """한 사람의 재료 응답이 약 0.7MB 라 계산이 끝나면 버린다."""
    server.fill(3)
    await _show(server)
    assert not {"o1", "o2", "o3"} & server.client._spec_cache.keys()


async def test_worn_items_are_summarized_for_the_job():
    def weapon(part: str, slot: str, base: int) -> dict:
        return {
            "item_name": part,
            "item_equipment_part": part,
            "item_equipment_slot": slot,
            "item_base_option": {
                "attack_power": str(base),
                "base_equipment_level": 250,
            },
            "item_add_option": {"attack_power": "270"},
        }

    async def equipment(ocid):
        items = [weapon("태도", "무기", 370), weapon("대검", "보조무기", 375)]
        return {"character_class": "제로", "item_equipment": items}

    nexon = SimpleNamespace(
        forget=lambda ocid: None, character_item_equipment=equipment
    )
    worn = await data._worn(SimpleNamespace(nexon=nexon), "zero")
    # 태도의 추옵은 대검의 기본 공격력으로 계산한다
    assert [worn[slot].summary.flame for slot in ("무기", "보조무기")] == ["1추"] * 2


async def test_one_strange_answer_does_not_break_the_card(server, monkeypatch):
    server.fill(3)
    body = server.nexon._body

    def strange(path, ocid):
        return {} if ocid == "o2" else body(path, ocid)

    monkeypatch.setattr(server.nexon, "_body", strange)
    click = await _show(server)
    assert "별명2 님 기록은" in click.result["embed"].description


async def test_a_friend_who_never_answers_is_left_out(server, monkeypatch):
    server.fill(3)
    monkeypatch.setattr(data, "PERSON_LIMIT", 0.1)
    answer = server.nexon._body

    async def character_basic(ocid, date=None, *, fresh=False):
        if ocid == "o3":
            await asyncio.sleep(5)
        return answer("/maplestory/v1/character/basic", ocid)

    monkeypatch.setattr(server.client, "character_basic", character_basic)
    started = time.monotonic()
    click = await _show(server, "mm:compare:level:main")
    assert time.monotonic() - started < 2
    assert "별명3 님 기록은" in click.result["embed"].description


# ── 미리 받기 ───────────────────────────────────────────────────────────────


async def test_warm_values_need_no_call(server):
    server.fill(5)
    server.join(1, 50_000, 281.0, Realm.CHALLENGERS)
    await _warm(server)
    called = server.nexon.total
    for custom_id in (None, "mm:compare:level:main", "mm:compare:power:chal"):
        await _show(server, custom_id)
    assert server.nexon.total == called == 6 * PER_POWER


async def test_warm_goes_one_person_at_a_time(server):
    server.fill(4)
    server.nexon.latency = 0.005
    await _warm(server)
    assert 1 < server.nexon.peak <= PER_POWER


async def test_warm_asks_once_for_a_character_in_two_servers(server):
    server.fill(3)
    bot = SimpleNamespace(guilds=[server.guild, server.guild])
    await warm.run_warm_job(bot, server.deps)
    assert server.nexon.total == 3 * PER_POWER


async def test_warm_skips_values_that_last_until_the_next_round(server):
    server.fill(2)
    await _warm(server)
    called = server.nexon.total
    _age(5)
    await _warm(server)
    assert server.nexon.total == called
    _age(10)  # 다음 바퀴 전에 낡는다
    await _warm(server)
    assert server.nexon.calls["o1"] == 2 * 13


@pytest.mark.parametrize("code", ["OPENAPI00010", "OPENAPI00005"])
async def test_warm_stops_in_maintenance_or_without_a_key(server, code):
    server.fill(5)
    server.nexon.fail |= {f"o{uid}": code for uid in range(1, 6)}
    await _warm(server)
    assert server.nexon.calls.keys() == {"o1"}


async def test_warm_goes_on_after_one_bad_character(server):
    server.fill(3)
    server.nexon.fail["o1"] = "OPENAPI00009"
    await _warm(server)
    assert {"o2", "o3"} <= server.nexon.calls.keys()


async def test_warm_asks_again_someone_who_just_failed(server):
    """`/비교` 가 실패한 직후의 바퀴가 그 사람을 30분 뒤로 미루지 않는다."""
    server.fill(2)
    server.nexon.fail |= {"o1": "OPENAPI00001", "o2": "OPENAPI00009"}
    await commands.handle_compare(server.deps, Click(server, 1))
    server.nexon.fail.clear()
    await _warm(server)
    assert data._values.keys() >= {("power", "o1"), ("power", "o2")}


@pytest.mark.parametrize("hangs", [False, True], ids=["500", "답 없음"])
async def test_warm_gives_up_when_nexon_does_not_answer(server, monkeypatch, hangs):
    server.fill(6)
    if hangs:
        monkeypatch.setattr(data, "PERSON_LIMIT", 0.05)
        server.nexon.latency = 5
    else:
        server.nexon.fail |= {f"o{uid}": "OPENAPI00001" for uid in range(2, 7)}
    await _warm(server)
    asked = {"o1", "o2", "o3"} | (set() if hangs else {"o4"})
    assert server.nexon.calls.keys() - {"guild"} == asked


@pytest.mark.parametrize("code", ["OPENAPI00009", "OPENAPI00004"])
async def test_warm_goes_on_when_nexon_answers(server, code):
    """기록이 없거나 없어진 캐릭터가 이어져도 뒤의 사람은 받는다."""
    server.fill(6)
    server.nexon.fail |= {f"o{uid}": code for uid in range(1, 6)}
    await _warm(server)
    assert ("power", "o6") in data._values


async def test_only_a_person_can_make_the_character_be_looked_up_again(
    server, monkeypatch
):
    """닉네임으로 다시 찾으면 저장된 캐릭터가 바뀐다. 아무도 부르지 않은 미리 받기는 하지 않는다."""
    looked_up = []

    async def refresh_ocid(session_factory, nexon, target):
        looked_up.append(target.ocid)

    monkeypatch.setattr(registration, "refresh_ocid", refresh_ocid)
    server.fill(3)
    server.nexon.fail["o2"] = "OPENAPI00004"
    await _warm(server)
    assert looked_up == []
    data._failed.clear()
    await _show(server)
    assert looked_up == ["o2"]


async def test_warm_can_be_turned_off(server):
    server.fill(2)
    await _warm(server)
    called = server.nexon.total
    _age(24 * 60 + 1)
    server.deps.config.compare_warm = False
    await _warm(server)
    assert server.nexon.total == called and data._values == {}
    await _show(server)  # `/비교` 는 그 자리에서 받는다
    assert server.nexon.total > called


async def test_old_values_are_forgotten_after_a_day(server):
    server.fill(2)
    await _warm(server)
    _age(24 * 60 + 1)
    server.targets[Realm.MAIN].pop()
    await _warm(server)
    assert {ocid for _, ocid in data._values} == {"o1"}


async def test_a_failed_refresh_keeps_the_last_value(server):
    """넥슨 장애의 마지막 값(#119)이 쓴다."""
    server.fill(2)
    await _warm(server)
    _age(60)
    server.nexon.fail["o1"] = "OPENAPI00001"
    await _warm(server)
    assert ("power", "o1") in data._values


async def test_warm_job_runs_every_half_hour():
    started = scheduler.start_scheduler(object(), object())
    try:
        job = started.get_job("compare_warm")
        assert job.trigger.interval == warm.EVERY == timedelta(minutes=30)
        wait = job.next_run_time - scheduler.datetime.now(scheduler.KST)
        assert timedelta(seconds=30) < wait <= timedelta(minutes=1)
    finally:
        scheduler.shutdown(started)


# ── 성능 예산 (`PRODUCT.md`) ────────────────────────────────────────────────

LATENCY, THROTTLE = 0.1, 0.02


@pytest.fixture
async def nexon_speed(server):
    """넥슨의 속도 — 응답 0.1초, 앱 키 간격 0.02초."""
    await server.client.aclose()
    server.nexon.latency = server.nexon.picture_latency = LATENCY
    server.client = server.deps.nexon = server.nexon.client(throttle=THROTTLE)
    return server


@pytest.mark.slow
async def test_nine_people_from_nothing_within_five_seconds(nexon_speed):
    nexon_speed.fill(9)
    click = Click(nexon_speed, 5)
    started = time.monotonic()
    await commands.handle_compare(nexon_speed.deps, click)
    assert files(click.result)
    assert click.times[0] - started < 0.5  # 첫 반응
    assert click.times[1] - started < 5
    assert nexon_speed.nexon.total == 9 * PER_POWER


@pytest.mark.slow
@pytest.mark.parametrize("count", [9, 20])
async def test_warm_values_within_the_median(nexon_speed, count):
    nexon_speed.fill(count)
    await _warm(nexon_speed)
    called = nexon_speed.nexon.total
    for custom_id, limit in ((None, 3), ("mm:compare:level:main", 2)):
        started = time.monotonic()
        await _show(nexon_speed, custom_id, user_id=count - 1)
        assert time.monotonic() - started < limit
    assert nexon_speed.nexon.total == called


@pytest.mark.slow
async def test_twenty_levels_from_nothing_within_the_median(nexon_speed):
    nexon_speed.fill(20)
    started = time.monotonic()
    await _show(nexon_speed, "mm:compare:level:main", user_id=10)
    assert time.monotonic() - started < 2
    assert nexon_speed.nexon.total == 20


# ── DB 에서 읽는 곳 ─────────────────────────────────────────────────────────


async def test_participants_by_world(monkeypatch):
    async def get_targets(session_factory, guild_id, user_ids=None, realm=None):
        if realm is Realm.CHALLENGERS:
            return []
        return [Target(guild_id, 1, "하나", "o1", "스카니아")]

    monkeypatch.setattr(people, "get_targets", get_targets)
    found = await people.participants(None, 1)
    assert [t.nickname for t in found[Realm.MAIN]] == ["하나"]
    assert found[Realm.CHALLENGERS] == []


@pytest.mark.parametrize(
    ("key", "joined", "expected"),
    [
        (False, True, people.Standing.NO_KEY),
        (True, False, people.Standing.NOT_JOINED),
        (True, True, people.Standing.READY),
    ],
)
async def test_standing(monkeypatch, key, joined, expected):
    async def has_personal_key(*args):
        return key

    async def is_member(*args):
        return joined

    monkeypatch.setattr(people, "has_personal_key", has_personal_key)
    monkeypatch.setattr(people, "is_member", is_member)
    assert await people.standing(None, 1, 2) is expected


@pytest.mark.parametrize(
    ("row", "expected"), [((285, 34.0), 285.34), ((285, None), None), (None, None)]
)
async def test_progress_on(row, expected):
    class Session:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            pass

        async def execute(self, statement):
            return SimpleNamespace(one_or_none=lambda: row)

    target = Target(1, 2, "단풍이", "o2")
    assert await people.progress_on(Session, target, date(2027, 1, 1)) == expected
