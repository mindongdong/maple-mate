"""캐릭터 자동 갱신을 실제 Postgres 에서 — 넣기, 고치기, 빼기와 남기기, 하루 한 번 도는 잡 (#108)."""

from __future__ import annotations

import logging
from collections import Counter
from types import SimpleNamespace

import httpx
import pytest

from maple_mate.nexon.client import NexonClient
from maple_mate.registration import service
from maple_mate.registration.auto_sync import run_account_sync_job, sync_characters
from maple_mate.registration.models import UserCharacter, UserProfile

from .helpers import bot, fetch, insert, on_db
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
    """진짜 `NexonClient` 뒤의 가짜 서버. 유저마다 계정 목록이나 오류 코드를 준다."""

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


# ── 넣기, 고치기, 빼기 ───────────────────────────────────────────────────────


def test_a_new_character_takes_the_place_of_the_lowest(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    assert sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12))
    nexon.accounts[ME].append(character("a12", 212))  # 새로 키운 캐릭터
    assert sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(3, 13))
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


def test_an_unreadable_level_neither_erases_nor_drops_a_character(user_db):
    """레벨을 못 읽었다고 순위 밖으로 밀려 빠지면 안 된다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    sync(user_db, nexon)
    nexon.accounts[ME][11]["character_level"] = None
    sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) and after["a11"][1] == 211


def test_a_character_deleted_in_the_game_is_removed(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    sync(user_db, nexon)
    del nexon.accounts[ME][1]
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(0, 2)


@pytest.mark.parametrize("in_account", [True, False])
def test_what_i_chose_is_never_removed(user_db, in_account):
    """직접 고른 것(pinned), 지정한 대표, 뺀 것(excluded)은 순위 밖이거나 계정에 없어도 남는다."""
    add_profile(user_db, ME, representative_ocid="rep")
    add_characters(user_db, ME, "pin", pinned=True)
    add_characters(user_db, ME, "out", excluded=True)
    add_characters(user_db, ME, "rep", "auto")
    before = saved(user_db)
    mine = [character(ocid, 100) for ocid in ("pin", "out", "rep", "auto")]
    nexon = Nexon(u101=account(12) + (mine if in_account else []))
    assert sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) | {"pin", "out", "rep"}
    for ocid in ("pin", "out", "rep"):
        values = (f"이름{ocid}", 100, "스카니아") if in_account else before[ocid][:3]
        assert after[ocid] == (*values, ocid == "pin", ocid == "out")
    rep = "SELECT representative_ocid FROM user_profile"
    assert fetch(user_db, rep) == [("rep",)]


def test_the_best_challengers_character_is_kept_outside_the_top_ten(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(
        u101=account(12)
        + [character("c1", 150, "챌린저스"), character("c2", 160, "챌린저스2")]
    )
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12)) | {"c2"}
    nexon.accounts[ME][12]["character_level"] = 170  # 다른 챌린저스가 앞질렀다
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12)) | {"c1"}
    bot(user_db, lambda sf: service.exclude_characters(sf, ME, ["c1"]))
    sync(user_db, nexon)  # 뺀 것은 되살리지 않고 그다음 챌린저스를 넣는다
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) | {"c1", "c2"}
    assert after["c1"][-1] is True and after["c2"][-1] is False


def test_a_key_of_another_account_replaces_the_automatic_ones(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "pin", pinned=True)
    nexon = Nexon(u101=account(2))
    sync(user_db, nexon)
    nexon.accounts[ME] = [character("b1", 250)]
    sync(user_db, nexon)
    assert saved(user_db).keys() == {"pin", "b1"}


def test_experience_records_and_other_users_stay(user_db):
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, "gone")
    record = {"discord_user_id": ME, "ocid": "gone", "character_level": 200}
    record |= {"snapshot_date": T0.date(), "fetched_at": T0, "realm": "본서버"}
    insert(user_db, "user_exp_snapshot", [record])
    sync(user_db, Nexon(u101=account(1)))
    assert saved(user_db).keys() == ocids(0)
    assert saved(user_db, FRIEND).keys() == {"gone"}
    assert fetch(user_db, "SELECT count(*) FROM user_exp_snapshot") == [(1,)]


# ── 아무것도 바꾸지 않는 경우 ────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("answer", "listed"),
    [
        ([], True),
        ([{"character_name": "ocid 없음"}], True),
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


def test_a_failure_in_the_middle_undoes_everything(user_db):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "gone", "a00")
    before = saved(user_db)
    too_long = character("a01", 201) | {"character_name": "가" * 65}
    with pytest.raises(Exception, match="value too long"):
        sync(user_db, Nexon(u101=[character("a00", 299), too_long]))
    assert saved(user_db) == before


def test_a_key_replaced_meanwhile_is_not_overwritten_by_the_old_list(user_db):
    """옛 키의 목록으로 새 계정의 캐릭터를 지우면 안 된다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))

    async def go(sf):
        async def replace_key():
            async with sf() as session:
                profile = await session.get(UserProfile, ME)
                profile.api_key_encrypted = CIPHER.encrypt(f"new-{ME}")
                session.add(
                    UserCharacter(
                        discord_user_id=ME, ocid="new", maple_nickname="새계정"
                    )
                )
                await session.commit()

        nexon.before_answer = replace_key
        return await _sync(sf, nexon)

    assert bot(user_db, go) is False
    assert saved(user_db).keys() == {"new"}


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
