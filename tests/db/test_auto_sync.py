"""캐릭터 자동 갱신을 실제 Postgres 에서 — 넣기와 고치기, 지우지 않기, 하루 한 번 도는 잡 (#109)."""

from __future__ import annotations

import logging
from collections import Counter
from types import SimpleNamespace

import httpx
import pytest

from maple_mate.nexon.client import NexonClient
from maple_mate.registration import service
from maple_mate.registration.auto_sync import (
    MAX_SAVED_CHARACTERS,
    run_account_sync_job,
    sync_characters,
)

from .helpers import bot, fetch, on_db
from .test_accounts import CIPHER, FRIEND, ME, T0, add_characters, add_profile

pytestmark = pytest.mark.db

OTHER = 103
_HTTP = {"OPENAPI00001": 500, "OPENAPI00005": 400, "OPENAPI00010": 503}


def character(ocid: str, level: int | None, world: str = "스카니아") -> dict:
    return {
        "ocid": ocid,
        "character_name": f"이름{ocid}",
        "world_name": world,
        "character_level": level,
    }


def account(count: int) -> list[dict]:
    """a00 이 가장 낮고(200) 뒤로 갈수록 높다."""
    return [character(f"a{i:02}", 200 + i) for i in range(count)]


class Nexon:
    """진짜 `NexonClient` 뒤의 가짜 서버. 유저마다 캐릭터 목록, 응답 본문, 오류 코드 중 하나를 준다."""

    def __init__(self, **accounts) -> None:
        self.accounts = {int(user[1:]): value for user, value in accounts.items()}
        self.calls: Counter[tuple[int, str]] = Counter()
        self.before_answer = None  # 목록을 주기 직전에 한 번 부른다

    async def _answer(self, request: httpx.Request) -> httpx.Response:
        user = int(request.headers["x-nxopen-api-key"].rpartition("-")[2])
        self.calls[user, request.url.path.rpartition("/v1/")[2]] += 1
        if self.before_answer:
            hook, self.before_answer = self.before_answer, None
            await hook()
        answer = self.accounts[user]
        if isinstance(answer, str):
            error = {"error": {"name": answer, "message": "x"}}
            return httpx.Response(_HTTP[answer], json=error)
        body = answer
        if isinstance(answer, list):
            body = {"account_list": [{"character_list": answer}]}
        return httpx.Response(200, json=body)

    def client(self) -> NexonClient:
        return NexonClient(
            "app_key",
            throttle=0,
            personal_throttle=0,
            retry_wait=0,
            transport=httpx.MockTransport(self._answer),
        )


def sync(url: str, nexon: Nexon, user: int = ME) -> bool:
    return bot(url, lambda sf: _sync(sf, nexon, user))


async def _sync(sf, nexon: Nexon, user: int = ME) -> bool:
    return await sync_characters(
        nexon=nexon.client(), cipher=CIPHER, session_factory=sf, discord_user_id=user
    )


def run_job(url: str, nexon: Nexon) -> None:
    async def go(sf):
        deps = SimpleNamespace(nexon=nexon.client(), cipher=CIPHER, session_factory=sf)
        await run_account_sync_job(object(), deps)

    bot(url, go)


def saved(url: str, user: int = ME) -> dict[str, tuple]:
    rows = fetch(
        url,
        "SELECT ocid, maple_nickname, level, world, pinned, excluded"
        f" FROM user_character WHERE discord_user_id = {user}",
    )
    return {ocid: tuple(rest) for ocid, *rest in rows}


def ocids(*numbers: int) -> set[str]:
    return {f"a{i:02}" for i in numbers}


# ── 넣기와 고치기 ───────────────────────────────────────────────────────


def test_a_new_character_is_added_and_nobody_leaves(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    assert sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12))
    nexon.accounts[ME].append(character("a12", 212))  # 새로 키운 캐릭터
    assert sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 13))  # 11위로 밀린 a02 도 남는다
    assert after["a12"] == ("이름a12", 212, "스카니아", False, False)


def test_a_renamed_or_moved_character_is_updated(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    sync(user_db, nexon)
    nexon.accounts[ME][0] |= {
        "character_name": "새이름",
        "character_level": 260,
        "world_name": "루나",
    }
    sync(user_db, nexon)
    assert saved(user_db)["a00"] == ("새이름", 260, "루나", False, False)


@pytest.mark.parametrize("level", [None, 0, "0", -1, False, True, 0.9, 210.5, "?", []])
def test_an_impossible_level_is_not_read(user_db, level):
    """저장된 레벨을 두고 순위도 그 값으로 센다. 0 으로 세면 11위였던 캐릭터가 들어온다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    sync(user_db, nexon)
    before = saved(user_db)
    nexon.accounts[ME][11]["character_level"] = level
    assert sync(user_db, nexon)
    assert saved(user_db) == before


@pytest.mark.parametrize("times", [1, 12])
def test_a_character_listed_twice_counts_once(user_db, times):
    """겹친 항목이 상위 10개의 자리를 차지하지 않는다."""
    add_profile(user_db, ME)
    listed = account(12)
    assert sync(user_db, Nexon(u101=listed + listed[-times:]))
    assert saved(user_db).keys() == ocids(*range(2, 12))


def test_the_best_challengers_character_is_added_outside_the_top_ten(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(
        u101=account(12)
        + [character("c1", 150, "챌린저스"), character("c2", 160, "챌린저스2")]
    )
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12)) | {"c2"}
    bot(user_db, lambda sf: service.exclude_characters(sf, ME, ["c2"]))
    sync(user_db, nexon)  # 뺀 것은 되살리지 않고 그다음 챌린저스를 넣는다
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) | {"c1", "c2"}
    assert after["c2"][-1] is True and after["c1"][-1] is False


# ── 지우지 않기 ──────────────────────────────────────────────────────────────


@pytest.mark.parametrize("other_account", [False, True])
def test_no_row_is_ever_deleted(user_db, other_account):
    """순위에서 밀리거나 계정에 없는 캐릭터의 행을 지우지 않는다. 언제 지울지는 소유자의 답을 기다린다(#108)."""
    add_profile(user_db, ME, representative_ocid="rep")
    add_characters(user_db, ME, "pin", pinned=True)
    add_characters(user_db, ME, "out", excluded=True)
    add_characters(user_db, ME, "rep", "auto")
    add_profile(user_db, FRIEND)
    add_characters(user_db, FRIEND, "auto")
    before, friend = saved(user_db), saved(user_db, FRIEND)
    on_db(user_db, _refuse_deletes)
    ranked_out = [character(ocid, 100) for ocid in before]
    nexon = Nexon(u101=account(12) + ([] if other_account else ranked_out), u102=[])
    run_job(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) | before.keys()
    for ocid, (*old, pinned, excluded) in before.items():
        values = old if other_account else [f"이름{ocid}", 100, "스카니아"]
        assert after[ocid] == (*values, pinned, excluded)
    nexon.accounts[ME] = [character("b1", 250)]  # 하나만 남은 계정
    run_job(user_db, nexon)
    assert saved(user_db) == after | {"b1": ("이름b1", 250, "스카니아", False, False)}
    assert saved(user_db, FRIEND) == friend
    rep = f"SELECT representative_ocid FROM user_profile WHERE discord_user_id = {ME}"
    assert fetch(user_db, rep) == [("rep",)]


def _refuse_deletes(conn) -> None:
    """지웠다가 다시 넣는 것도 잡는다."""
    conn.exec_driver_sql(
        "CREATE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS"
        " $$ BEGIN RAISE EXCEPTION 'deleted'; END $$"
    )
    conn.exec_driver_sql(
        "CREATE TRIGGER refuse BEFORE DELETE OR TRUNCATE ON user_character"
        " EXECUTE FUNCTION refuse()"
    )


def test_rows_stop_growing(user_db):
    """날마다 다른 캐릭터가 상위에 올라도 끝이 있다. 이미 있는 것은 끝에서도 고친다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "out", excluded=True)  # 뺀 것은 세지 않는다
    nexon = Nexon()
    for day in range(4):
        nexon.accounts[ME] = [character(f"d{day}-{i}", 200 + i) for i in range(11)]
        assert sync(user_db, nexon)
    names = saved(user_db).keys()
    assert len(names) == MAX_SAVED_CHARACTERS + 1 == 26
    assert {n for n in names if n.startswith("d2")} == {  # 남은 자리는 높은 것부터
        f"d2-{i}" for i in range(6, 11)
    }
    nexon.accounts[ME] = [character("d0-10", 290), character("new", 291)]
    assert sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == names and after["d0-10"][1] == 290


# ── 아무것도 바꾸지 않는 경우 ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("answer", "listed"),
    [
        ([], True),
        ([{"character_name": "ocid 없음"}], False),
        ("OPENAPI00001", False),
        ("OPENAPI00010", False),
        ("OPENAPI00005", False),
    ],
)
def test_an_empty_list_or_a_failure_changes_nothing(user_db, answer, listed):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "auto1", "auto2")
    add_characters(user_db, ME, "pin", pinned=True)
    before = saved(user_db)
    assert sync(user_db, Nexon(u101=answer)) is listed
    assert saved(user_db) == before


@pytest.mark.parametrize("field", ["ocid", "character_name"])
@pytest.mark.parametrize("value", [None, "", " ", 12345, True, ["a11"], {"a": 1}])
def test_a_list_with_a_broken_item_changes_nothing(user_db, field, value):
    """읽힌 것만으로 맞추지 않는다. 새 캐릭터와 바뀐 값도 넣지 않는다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(5))
    sync(user_db, nexon)
    before = saved(user_db)
    listed = nexon.accounts[ME]
    listed[0]["character_name"] = "새이름"
    listed.append(character("a05", 205))
    for broken in listed[1:4]:
        broken[field] = value
    assert sync(user_db, nexon) is False
    assert saved(user_db) == before


@pytest.mark.parametrize(
    "broken", [{"character_list": None}, {}, {"character_list": {}}, None]
)
def test_an_account_without_a_list_changes_nothing(user_db, broken):
    """메이플 계정이 둘인데 하나의 목록이 깨졌다."""
    add_profile(user_db, ME)
    first, second = {"character_list": account(2)}, [character("b1", 250)]
    nexon = Nexon(u101={"account_list": [first, {"character_list": second}]})
    sync(user_db, nexon)
    before = saved(user_db)
    assert before.keys() == ocids(0, 1) | {"b1"}
    first["character_list"].append(character("a02", 202))
    nexon.accounts[ME]["account_list"][1] = broken
    assert sync(user_db, nexon) is False
    assert saved(user_db) == before


def test_an_account_with_no_characters_is_not_broken(user_db):
    add_profile(user_db, ME)
    accounts = [{"character_list": []}, {"character_list": account(2)}]
    assert sync(user_db, Nexon(u101={"account_list": accounts}))
    assert saved(user_db).keys() == ocids(0, 1)


@pytest.mark.parametrize("world", [None, "", " ", 0, ["챌린저스"], "없음"])
def test_an_unreadable_world_keeps_the_saved_one(user_db, world):
    """월드가 비면 챌린저스 캐릭터가 본서버로 바뀐다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=[*account(12), character("c1", 150, "챌린저스")])
    sync(user_db, nexon)
    before = saved(user_db)
    assert before.keys() == ocids(*range(2, 12)) | {"c1"}
    for item in nexon.accounts[ME]:
        item["world_name"] = world
        if world == "없음":
            del item["world_name"]
    assert sync(user_db, nexon)
    assert saved(user_db) == before


def test_a_failure_in_the_middle_undoes_everything(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "auto", "a00")
    before = saved(user_db)
    too_long = character("a01", 201) | {"character_name": "가" * 65}
    with pytest.raises(Exception, match="value too long"):
        sync(user_db, Nexon(u101=[character("a00", 299), too_long]))
    assert saved(user_db) == before


def test_a_character_i_take_out_meanwhile_stays_out(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    sync(user_db, nexon)

    async def go(sf):
        async def take_out():
            await service.exclude_characters(sf, ME, ["a11"])

        nexon.before_answer = take_out
        return await _sync(sf, nexon)

    assert bot(user_db, go)
    after = saved(user_db)
    assert after["a11"][-1] is True and after["a01"][-1] is False
    assert len(after) == 11


# ── 하루 한 번 도는 잡 ───────────────────────────────────────────────────────


def test_the_job_asks_once_for_each_working_key(user_db, caplog):
    caplog.set_level(logging.DEBUG)
    add_profile(user_db, ME)
    add_profile(user_db, FRIEND)
    add_profile(user_db, OTHER, key=None)
    add_profile(user_db, 104, key_invalid_at=T0)
    nexon = Nexon(u101=account(12), u102=account(3))
    run_job(user_db, nexon)
    assert nexon.calls == {(u, "character/list"): 1 for u in (ME, FRIEND)}
    assert len(saved(user_db, ME)) == 10 and len(saved(user_db, FRIEND)) == 3
    assert f"key-{ME}" not in caplog.text


def test_one_failing_user_does_not_stop_the_next(user_db, caplog):
    """넥슨 오류, 읽지 못하는 키, DB 오류."""
    caplog.set_level(logging.DEBUG)
    add_profile(user_db, 1)
    add_profile(user_db, 2)
    add_profile(user_db, 3)
    add_profile(user_db, ME)
    on_db(
        user_db,
        lambda conn: conn.exec_driver_sql(
            "UPDATE user_profile SET api_key_encrypted = 'broken'"
            " WHERE discord_user_id = 2"
        ),
    )
    for user in (1, 2, 3):
        add_characters(user_db, user, "auto")
    too_long = character("x", 200) | {"character_name": "가" * 65}
    nexon = Nexon(u1="OPENAPI00001", u3=[too_long], u101=account(1))
    run_job(user_db, nexon)
    assert [saved(user_db, u).keys() for u in (1, 2, 3)] == [{"auto"}] * 3
    assert saved(user_db).keys() == ocids(0)
    assert "key-" not in caplog.text and "가가" not in caplog.text


def test_a_busy_nexon_is_not_asked_again_that_day(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101="OPENAPI00010")
    run_job(user_db, nexon)
    assert nexon.calls[ME, "character/list"] <= 4  # 클라이언트의 재시도까지
