"""`/비교` 의 값 모으기, 미리 받기, 성능 예산 (#112)."""

from __future__ import annotations

import asyncio
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from maple_mate.bot.status import Missing
from maple_mate.compare import commands, data, people, warm
from maple_mate.compare.context import Context, Player
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.notification import scheduler
from maple_mate.registration import service as registration
from maple_mate.registration.realm import Realm
from maple_mate.registration.service import Target

from .compare_helpers import LUCKY, Click, files, forget_limits, personal_key
from .test_combat_power import _item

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
    flames = [worn.slots[slot].summary.flame for slot in ("무기", "보조무기")]
    assert flames == ["1추"] * 2


# ── 전투력을 계산한 장비 ────────────────────────────────────────────────────


def _dress(server, ocid: str) -> None:
    """사냥 세팅(1번)으로 접속을 끊었다. 보스 세팅(2번)은 1.5배 세고 펜던트가 없다."""
    attack = round(server.nexon.power[ocid] / 61.56)
    farm = [
        _item("드롭 반지", "반지1", attack_power=attack),
        _item("드롭 펜던트", "펜던트"),
    ]
    boss = [_item("보스 반지", "반지1", attack_power=attack, options=["공격력 +50%"])]
    server.nexon.gear[ocid] = {
        "character_class": "히어로",
        "preset_no": 1,
        "item_equipment": farm,
        "item_equipment_preset_1": farm,
        "item_equipment_preset_2": boss,
        "item_equipment_preset_3": None,
    }


async def _load(server, kind="item", *, at=0.0, user_id=1, world=Realm.MAIN, **options):
    """카드를 그리지 않고 값만 모은다."""
    people = await data.participants(server.deps, server.guild)
    click = Click(server, user_id, at=at)
    return await data.load(
        Context(server.deps, click, people, world), kind, 10, **options
    )


def _shown(loaded, user_id=1) -> dict[str, str]:
    [worn] = [w for p, w in loaded.values.items() if p.discord_user_id == user_id]
    return {slot: view.item_name for slot, view in worn.slots.items()}


BOSS, FARM = {"반지1": "보스 반지"}, {"반지1": "드롭 반지", "펜던트": "드롭 펜던트"}


async def test_warm_equipment_is_the_calculated_preset_without_a_call(server):
    server.fill(3)
    _dress(server, "o1")
    await _warm(server)
    called = server.nexon.total
    assert called == 3 * PER_POWER
    loaded = await _load(server)
    assert _shown(loaded) == BOSS
    [mine, *_] = loaded.values.values()
    assert mine.best and [v.item_name for v in mine.rest] == [
        "드롭 반지",
        "드롭 펜던트",
    ]
    assert server.nexon.total == called


async def test_giving_up_the_calculation_shows_what_is_worn(server):
    server.fill(1)
    _dress(server, "o1")
    await _warm(server)
    assert data._values["power", "o1"].value.estimated
    server.nexon.power["o1"] *= 3  # 점검에 걸린다
    _age(41)
    await _warm(server)
    # 7일 최고값으로 대신했다는 표시. 일일 소식이 이 값을 최고값으로 적지 않는다 (#285)
    assert not data._values["power", "o1"].value.estimated
    called = server.nexon.total
    assert _shown(await _load(server)) == FARM
    assert server.nexon.total == called


async def test_challengers_show_what_is_worn_with_one_call(server):
    server.join(1, 50_000, world=Realm.CHALLENGERS)
    server.nexon.world["o1c"] = "챌린저스"
    _dress(server, "o1c")
    await _warm(server)
    called = server.nexon.total
    assert _shown(await _load(server, world=Realm.CHALLENGERS)) == FARM
    assert server.nexon.total == called + 1


async def _half(server, monkeypatch, minutes: float) -> None:
    """minutes 분 뒤, 재료를 일부만 받은 미리 받기."""

    async def union_raider(ocid):
        raise NexonAPIError("OPENAPI00001", "x", error_class=ErrorClass.NEXON_API)

    _age(minutes)
    with monkeypatch.context() as patch:
        patch.setattr(server.client, "union_raider", union_raider)
        await _warm(server)


async def test_half_the_materials_keep_the_preset_but_not_the_equipment(
    server, monkeypatch
):
    server.fill(1)
    _dress(server, "o1")
    await _warm(server)
    before = data._values["item", "o1"]
    first = data._values["power", "o1"].value
    await _half(server, monkeypatch, 41)
    power = data._values["power", "o1"].value
    assert (power.preset, power.preset_at, power.worn) == (2, first.preset_at, None)
    assert first.estimated and not power.estimated
    assert data._values["item", "o1"].value is before.value
    called = server.nexon.total
    assert _shown(await _load(server)) == BOSS
    assert server.nexon.total == called + 1


async def test_a_preset_is_carried_for_a_day_at_most(server, monkeypatch):
    """덜 받는 일이 이어져도 처음 계산한 때부터 센다."""
    server.fill(1)
    _dress(server, "o1")
    await _warm(server)
    kept = data._values["power", "o1"].value
    old = replace(kept, preset_at=kept.preset_at - timedelta(hours=24))
    data._values["power", "o1"] = data.Got(old, data._values["power", "o1"].at)
    await _half(server, monkeypatch, 41)
    assert data._values["power", "o1"].value.preset is None
    assert _shown(await _load(server)) == FARM


async def test_empty_equipment_does_not_hide_the_last_good_one(server):
    server.fill(2)
    _dress(server, "o1")
    await _warm(server)
    server.nexon.gear["o1"] = {
        "character_class": None,
        "preset_no": None,
        "item_equipment": None,
        "item_equipment_preset_1": None,
    }
    _age(20)
    await _warm(server)
    assert data._values["power", "o1"].value.worn is None
    assert _shown(await _load(server)) == BOSS
    _age(25)
    loaded = await _load(server, user_id=2, at=60)
    assert [p.discord_user_id for p in loaded.values] == [2]
    assert loaded.missing == [("별명1", Missing.NOT_UPDATED)]


async def test_strange_equipment_does_not_cost_the_power(server, monkeypatch):
    def broken(*_):
        raise KeyError("모르는 모양")

    server.fill(1)
    monkeypatch.setattr(data, "choose_worn", broken)
    loaded = await _load(server, "power")
    [power] = loaded.values.values()
    assert power.value and power.worn is None


# ── 잠재의 교환비 (#403) ────────────────────────────────────────────────────


def _dress_hat(server, ocid: str, **stats) -> None:
    """올스탯 6%와 고정 STR 18 이 붙은 모자 하나. stats = 그 모자의 수치."""
    attack = round(server.nexon.power[ocid] / 61.56)
    hat = _item("모자", attack_power=attack, **stats) | {
        "potential_option_grade": "유니크",
        "potential_option_1": "올스탯 +6%",
        "potential_option_2": "STR +18",
    }
    server.nexon.gear[ocid] = {
        "character_class": "히어로",
        "preset_no": 1,
        "item_equipment": [hat],
        "item_equipment_preset_1": [hat],
    }


def _sum(loaded, user_id=1) -> tuple:
    [worn] = [w for p, w in loaded.values.items() if p.discord_user_id == user_id]
    summary = worn.slots["모자"].summary
    return summary.potential, summary.flat


# AP 1000 에 고정 18. 6 + 18 × 106 ÷ 1018 = 7.9
WORTH, PLAIN = (("STR 8%급",), ()), (("올스탯 6%",), ("STR 18",))


async def test_warm_equipment_is_converted_without_a_call(server):
    server.fill(2)
    _dress_hat(server, "o1")
    # 같은 잠재라도 각자의 스탯으로 바꾼다. 부스탯이 많으면 올스탯이 더 크다
    _dress_hat(server, "o2", dex=3000)
    server.nexon.power["o2"] = round(server.nexon.power["o2"] * 1.8)
    await _warm(server)
    called = server.nexon.total
    assert called == 2 * PER_POWER
    loaded = await _load(server)
    assert (_sum(loaded), _sum(loaded, 2)) == (WORTH, (("STR 12%급",), ()))
    assert server.nexon.total == called


async def test_equipment_alone_uses_the_last_rate(server, monkeypatch):
    """장비만 다시 받거나 재료를 일부만 받은 때. 스탯을 따로 받지 않는다."""
    server.fill(1)
    _dress_hat(server, "o1")
    await _warm(server)
    await _half(server, monkeypatch, 41)
    called = server.nexon.total
    assert _sum(await _load(server)) == WORTH
    assert server.nexon.total == called + 1


async def test_a_rate_is_carried_for_a_day_at_most(server, monkeypatch):
    server.fill(1)
    _dress_hat(server, "o1")
    await _warm(server)
    kept = data._values["power", "o1"].value
    old = replace(kept, preset_at=kept.preset_at - timedelta(hours=24))
    data._values["power", "o1"] = data.Got(old, data._values["power", "o1"].at)
    await _half(server, monkeypatch, 41)
    assert _sum(await _load(server)) == PLAIN


async def test_giving_up_the_calculation_does_not_convert(server):
    server.fill(1)
    _dress_hat(server, "o1")
    server.nexon.power["o1"] *= 3  # 점검에 걸린다
    await _warm(server)
    assert _sum(await _load(server)) == PLAIN


async def test_challengers_are_not_converted(server):
    server.join(1, 50_000, world=Realm.CHALLENGERS)
    server.nexon.world["o1c"] = "챌린저스"
    _dress_hat(server, "o1c")
    await _warm(server)
    assert _sum(await _load(server, world=Realm.CHALLENGERS)) == PLAIN


# ── 줄에 더한 나, 소식보다 새 값 ────────────────────────────────────────────


async def _with_guest(server, **options):
    """버튼에는 2번과 3번이 담겨 있고, 누른 1번을 더한다."""
    people = await data.participants(server.deps, server.guild)
    guest, *friends = people[Realm.MAIN]
    ctx = Context(server.deps, Click(server, 1), {Realm.MAIN: friends}, Realm.MAIN)
    return await data.load(ctx, "item", 10, guest=guest, **options)


def _users(loaded) -> list[int]:
    return [p.discord_user_id for p in loaded.values]


async def test_a_guest_is_added_and_left_out_without_blocking(server):
    server.fill(3)
    assert _users(await _with_guest(server)) == [2, 3, 1]
    data._values.clear()
    forget_limits()
    server.nexon.fail["o1"] = "OPENAPI00009"
    loaded = await _with_guest(server)
    assert _users(loaded) == [2, 3]
    assert loaded.missing == [("별명1", Missing.NOT_UPDATED)]
    # 버튼에 담긴 나는 지금처럼 막는다
    with pytest.raises(data.Nothing) as raised:
        await _load(server, at=60)
    assert raised.value.missing == [("별명1", Missing.NOT_UPDATED)]


@pytest.mark.parametrize(
    ("code", "raised"),
    [("OPENAPI00009", data.Nothing), ("OPENAPI00001", data.Unavailable)],
)
async def test_a_guest_alone_is_no_card(server, code, raised):
    server.fill(3)
    server.nexon.fail |= {"o2": code, "o3": code}
    with pytest.raises(raised) as stopped:
        await _with_guest(server)
    if raised is data.Nothing:
        assert [name for name, _ in stopped.value.missing] == ["별명2", "별명3"]


async def test_the_reason_of_a_guest_stays_beside_the_chosen_two(server):
    """둘만 세우는 카드(`only`)에 나는 들지 않지만, 내 줄이 왜 없는지는 적는다."""
    server.fill(3)
    server.nexon.fail["o1"] = "OPENAPI00009"
    people = await data.participants(server.deps, server.guild)
    guest, *friends = people[Realm.MAIN]
    world = {Realm.MAIN: friends}
    ctx = Context(server.deps, Click(server, 1), world, Realm.MAIN, only=(2, 3))
    loaded = await data.load(ctx, "item", 10, guest=guest)
    assert _users(loaded) == [2, 3]
    assert loaded.missing == [("별명1", Missing.NOT_UPDATED)]


async def test_a_guest_uses_the_last_value_in_maintenance(server):
    server.fill(3)
    await _with_guest(server)
    forget_limits()
    _age(60)
    server.nexon.fail |= {f"o{uid}": "OPENAPI00010" for uid in (1, 2, 3)}
    loaded = await _with_guest(server)
    assert _users(loaded) == [2, 3, 1] and loaded.outage


async def _since(server, minutes: float, *users: int) -> dict:
    """이 사람들은 minutes 분 전의 소식보다 새 값이어야 한다."""
    people = await data.participants(server.deps, server.guild)
    at = datetime.now(timezone.utc) - timedelta(minutes=minutes)
    return {p: at for p in people[Realm.MAIN] if p.discord_user_id in users}


async def test_values_before_since_are_fetched_again_in_one_go(server):
    server.fill(3)
    await _warm(server)
    called = server.nexon.total
    _age(10)
    await _load(server, since=await _since(server, 11, 1, 2))
    assert server.nexon.total == called
    # 두 사람을 함께 새로 받아도 10초 간격은 한 번만 센다
    await _load(server, since=await _since(server, 9, 1, 2))
    assert server.nexon.total == called + 2
    assert server.nexon.calls["o3"] == PER_POWER - 2


async def test_since_never_makes_a_value_last_longer(server):
    server.fill(1)
    await _warm(server)
    called = server.nexon.total
    _age(41)
    await _load(server, since=await _since(server, 300, 1))
    assert server.nexon.total == called + 1


@pytest.mark.parametrize("minutes", [0, -1], ids=["지금", "디스코드 시계가 빠름"])
async def test_since_now_is_not_read_as_forty_minutes(server, minutes):
    server.fill(1)
    await _warm(server)
    called = server.nexon.total
    _age(1)
    await _load(server, since=await _since(server, minutes, 1))
    assert server.nexon.total == called + 1


async def test_a_failure_before_the_last_value_is_not_the_answer(server):
    """장비가 비어 있다가 돌아온 사람. 30분 기억하는 실패가 `since` 때 되살아나지 않는다."""
    server.fill(2)
    gear = server.nexon.gear
    gear["o1"] = {"item_equipment": []}
    assert (await _load(server, user_id=2)).missing
    del gear["o1"]
    await _warm(server)
    _age(2)
    loaded = await _load(server, at=60, since=await _since(server, 1, 1))
    assert _users(loaded) == [1, 2]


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

    async def refresh_ocid(session_factory, nexon, cipher, target):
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


async def test_a_new_key_is_asked_again_for_the_luck(server):
    """키를 바꾸거나 지우면 앞 키로 읽은 강화 운을 잊는다. 친구의 값과 공개된 값은 남는다."""
    server.fill(2)
    me, friend = (Player(**vars(t)) for t in server.targets[Realm.MAIN])
    for user in (1, 2):
        server.strengthen(user, *LUCKY)

    async def luck(player: Player):
        return (await data.refresh(server.deps, player, "luck")).value

    server.nexon.fail[personal_key(1)] = "OPENAPI00001"
    assert await luck(me) is Missing.UNAVAILABLE
    del server.nexon.fail[personal_key(1)]
    assert await luck(me) is Missing.UNAVAILABLE  # 방금 실패해 다시 묻지 않는다
    data.forget(1)
    assert isinstance(await luck(me), data.Luck)
    await luck(friend)
    await data.refresh(server.deps, me, "level")
    data.forget(1)
    assert set(data._values) == {("luck", 2), ("level", "o1")}


async def test_luck_that_arrives_after_the_key_changed_is_not_kept(server):
    """받는 동안 키를 바꿨다."""
    server.fill(1)
    server.strengthen(1, *LUCKY)
    server.nexon.latency = 0.01
    [me] = server.targets[Realm.MAIN]
    asking = asyncio.create_task(data.refresh(server.deps, Player(**vars(me)), "luck"))
    while not server.nexon.history:
        await asyncio.sleep(0)
    data.forget(1)
    await asking
    assert ("luck", 1) not in data._values and ("luck", 1) not in data._failed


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
