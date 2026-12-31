"""캐릭터 자동 갱신을 실제 Postgres 에서 — 넣기와 고치기, 두 번 이어서 빠진 것 지우기, 하루 한 번 도는 잡 (#108 #109)."""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from datetime import date
from types import SimpleNamespace

import httpx
import pytest
import sqlalchemy as sa

from maple_mate.history.service import get_users_history_targets
from maple_mate.news.service import owners
from maple_mate.nexon.client import NexonClient
from maple_mate.registration import auto_sync, service
from maple_mate.registration.auto_sync import (
    MAX_SAVED_CHARACTERS,
    run_account_sync_job,
    sync_characters,
)
from maple_mate.registration.models import UserCharacter, UserProfile

from .helpers import alembic, bot, fetch, insert, on_db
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
    """매일 갱신이 한 사람에게 하는 일."""
    return bot(url, lambda sf: _sync(sf, nexon, user, daily=True))


def register(url: str, nexon: Nexon) -> bool:
    """키를 등록한 직후의 갱신."""
    return bot(url, lambda sf: _sync(sf, nexon))


async def _sync(sf, nexon: Nexon, user: int = ME, **kwargs) -> bool:
    return await sync_characters(
        nexon=nexon.client(),
        cipher=CIPHER,
        session_factory=sf,
        discord_user_id=user,
        **kwargs,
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


def missed(url: str, user: int = ME) -> dict[str, int]:
    """순위에서 한 번 빠진 캐릭터 → 그날(2027년 1월의 날짜)."""
    rows = fetch(
        url,
        "SELECT ocid, missed_on FROM user_character"
        f" WHERE discord_user_id = {user} AND missed_on IS NOT NULL",
    )
    return {ocid: day.day for ocid, day in rows}


_NEWS = ("news_state", "news_best", "news_pair_state", "news_pending")


def _news(url: str) -> dict[str, int]:
    """소식의 기억마다 행 수."""
    return {t: fetch(url, f"SELECT count(*) FROM {t}")[0][0] for t in _NEWS}


@pytest.fixture
def day(monkeypatch):
    """`day(3)` = 2027-01-03 로 옮긴다. 1일에서 시작한다."""

    def go(number: int) -> None:
        monkeypatch.setattr(auto_sync, "_today", lambda: date(2027, 1, number))

    go(1)
    return go


# ── 넣기와 고치기 ───────────────────────────────────────────────────────


def test_a_new_character_is_added(user_db):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    assert sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(*range(2, 12))
    nexon.accounts[ME].append(character("a12", 212))  # 새로 키운 캐릭터
    assert sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 13))  # 11위로 밀린 a02 도 남는다
    assert after["a12"] == ("이름a12", 212, "스카니아", False, False)


@pytest.mark.parametrize("shared", [False, True])
def test_the_news_of_a_removed_character_leaves_with_it(user_db, day, shared):
    """그 뒤에 키를 삭제해도 남는 것이 없다. 친구도 가진 캐릭터의 것과 다른 캐릭터의 것은 둔다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
    add_characters(user_db, FRIEND, "friend", *(["a02"] if shared else []))
    nexon = Nexon(u101=account(12), u102=[character("friend", 250)])
    nexon.accounts[ME].append(character("old", 250))
    sync(user_db, nexon)
    where = {"guild_id": 1, "realm": "본서버"}
    both = ("old", "friend")
    insert(
        user_db,
        "news_state",
        [{**where, "ocid": o, "level": 250, "progress": 250.5} for o in both],
    )
    insert(
        user_db, "news_best", [{"ocid": o, "kind": "level", "value": 250} for o in both]
    )
    pair = {"ocid_a": "friend", "ocid_b": "old", "leader": "old"}
    insert(user_db, "news_pair_state", [{**where, **pair}])
    fetch(
        user_db,
        "INSERT INTO news_pending (guild_id, realm, ocid, kind, detail) VALUES"
        """ (1, '본서버', 'old', 'level', '{"value": 250}'),"""
        """ (1, '본서버', 'friend', 'level', '{"value": 250}'),"""
        """ (1, '본서버', 'friend', 'overtake', '{"value": 0, "others": ["old"]}')"""
        " RETURNING 1",
    )
    if shared:
        add_characters(user_db, FRIEND, "old")
    before = _news(user_db)
    nexon.accounts[ME] = account(12)
    sync(user_db, nexon)
    assert "old" in saved(user_db) and _news(user_db) == before
    day(2)
    sync(user_db, nexon)
    assert "old" not in saved(user_db)
    if shared:
        assert _news(user_db) == before
        return
    assert _news(user_db) == {
        "news_state": 1,
        "news_best": 1,
        "news_pair_state": 0,
        "news_pending": 1,
    }
    bot(user_db, lambda sf: service.delete_user(sf, CIPHER, ME))
    for table in _NEWS:
        assert not fetch(user_db, f"SELECT 1 FROM {table} t WHERE t::text LIKE '%old%'")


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


# ── 두 번 이어서 빠진 캐릭터 지우기 (#108) ───────────────────────────────────


@pytest.mark.parametrize("deleted_in_game", [False, True])
def test_a_character_leaves_after_missing_two_days_in_a_row(
    user_db, day, deleted_in_game
):
    """11위로 밀렸거나 계정에서 없어졌다. 잡이 하루에 여러 번 돌아도 한 번으로 센다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    sync(user_db, nexon)
    assert missed(user_db) == {}
    if deleted_in_game:
        del nexon.accounts[ME][2]
    else:
        nexon.accounts[ME].append(character("a12", 212))
    now = ocids(1, *range(3, 12)) if deleted_in_game else ocids(*range(3, 13))
    day(2)
    for _ in range(3):
        assert sync(user_db, nexon)
        assert saved(user_db).keys() == now | {"a02"}
        assert missed(user_db) == {"a02": 2}
    day(3)
    assert sync(user_db, nexon)
    assert saved(user_db).keys() == now and missed(user_db) == {}


def test_only_the_daily_job_counts(user_db, day):
    """23:59 와 00:01 의 키 등록, 저녁의 키 등록과 다음 날 08:20 의 잡이 두 번으로 세지지 않는다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    nexon.accounts[ME] = account(4)[1:]
    for number in (1, 2):
        day(number)
        assert register(user_db, nexon)
        assert saved(user_db).keys() == ocids(0, 1, 2, 3) and missed(user_db) == {}
    day(3)
    run_job(user_db, nexon)
    for number in (3, 4):  # 세던 것이 있어도 지우지 않는다
        day(number)
        register(user_db, nexon)
        assert saved(user_db).keys() == ocids(0, 1, 2, 3)
        assert missed(user_db) == {"a00": 3}
    run_job(user_db, nexon)
    assert saved(user_db).keys() == ocids(1, 2, 3)


def test_coming_back_at_a_key_registration_starts_the_count_over(user_db, day):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    nexon.accounts[ME] = account(3)[1:]
    day(2)
    run_job(user_db, nexon)
    assert missed(user_db) == {"a00": 2}
    nexon.accounts[ME] = account(3)
    register(user_db, nexon)
    assert missed(user_db) == {}


def test_coming_back_starts_the_count_over(user_db, day):
    add_profile(user_db, ME)
    listed, without = account(3), account(3)[1:]
    nexon = Nexon(u101=listed)
    for number, answer in enumerate([listed, without, listed, without], start=1):
        day(number)
        nexon.accounts[ME] = answer
        sync(user_db, nexon)
        assert missed(user_db) == ({"a00": number} if answer is without else {})
        assert saved(user_db).keys() == ocids(0, 1, 2)
    day(5)
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(1, 2)


NO_LEVEL = character("x", 0)
NO_WORLD = character("x", 210, "")
BROKEN = {
    "빈 목록": [],
    "빈 계정 목록": {"account_list": []},
    "점검": "OPENAPI00010",
    "오류": "OPENAPI00001",
    "이름 없는 항목": [*account(3)[1:], {"ocid": "x"}],
    "레벨 0": [*account(3)[1:], NO_LEVEL],
    "월드 없음": [*account(3)[1:], NO_WORLD],
    "낮은 레벨이 먼저 온 중복": [character("a02", 1), *account(3)[1:]],
    "낮은 레벨이 나중에 온 중복": [*account(3)[1:], character("a02", 1)],
    "레벨 0이 나중에 온 중복": [*account(3)[1:], character("a02", 0)],
    "깨진 계정": {
        "account_list": [{"character_list": account(3)[1:]}, {"character_list": None}]
    },
}


@pytest.mark.parametrize("answer", BROKEN.values(), ids=BROKEN)
def test_a_broken_list_is_not_counted(user_db, day, answer):
    """깨진 목록만 며칠 이어져도 남고, 온전한 목록 사이에 끼어도 세던 것이 그대로다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    sync(user_db, nexon)
    nexon.accounts[ME] = answer
    for number in (2, 3, 4):
        day(number)
        sync(user_db, nexon)
    assert ocids(0, 1, 2) <= saved(user_db).keys() and missed(user_db) == {}
    nexon.accounts[ME] = account(3)[1:]
    day(5)
    sync(user_db, nexon)
    assert missed(user_db)["a00"] == 5
    nexon.accounts[ME] = answer
    day(6)
    sync(user_db, nexon)
    assert "a00" in saved(user_db) and missed(user_db)["a00"] == 5
    nexon.accounts[ME] = account(3)[1:]
    day(7)
    sync(user_db, nexon)
    assert saved(user_db).keys() - {"x"} == ocids(1, 2)


def test_a_top_character_listed_twice_with_a_low_level_stays(user_db, day):
    """낮은 레벨이 먼저 오면 순위 밖으로 보인다. 며칠 이어져도 지우지 않는다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(12))
    sync(user_db, nexon)
    nexon.accounts[ME] = [character("a11", 1), *account(12)]
    for number in (2, 3, 4):
        day(number)
        assert sync(user_db, nexon)
    assert "a11" in saved(user_db) and missed(user_db) == {}


def test_the_same_item_twice_is_still_a_whole_list(user_db, day):
    add_profile(user_db, ME)
    sync(user_db, Nexon(u101=account(3)))
    day(2)
    sync(user_db, Nexon(u101=account(3)[1:] * 2))
    assert missed(user_db) == {"a00": 2}


@pytest.mark.parametrize("partial", ["월드 하나", "계정 하나", "빈 계정 하나"])
def test_a_partial_list_that_looks_fine_erases_nothing(user_db, day, partial):
    """모양이 멀쩡해 한 번 빠진 것으로 세지만, 다음 날 제대로 오면 잃은 것이 없다."""
    add_profile(user_db, ME)
    main = {"character_list": account(3)}
    other = {"character_list": [character("b1", 260, "루나")]}
    nexon = Nexon(u101={"account_list": [main, other]})
    sync(user_db, nexon)
    before = saved(user_db)
    short = {
        "월드 하나": [main, {"character_list": [character("b2", 250)]}],
        "계정 하나": [main],
        "빈 계정 하나": [main, {"character_list": []}],
    }[partial]
    for number in range(2, 8):
        day(number)
        answer = short if number % 2 == 0 else [main, other]
        nexon.accounts[ME] = {"account_list": answer}
        assert sync(user_db, nexon)
        assert before.items() <= saved(user_db).items()
    assert "b1" not in missed(user_db)


@pytest.mark.parametrize("in_account", [True, False])
def test_what_i_chose_never_leaves(user_db, day, in_account):
    """직접 등록한 것(pinned), 고른 대표, 뺀 것(excluded)은 순위 밖이거나 계정에 없어도 남는다."""
    add_profile(user_db, ME, representative_ocid="rep")
    add_characters(user_db, ME, "pin", pinned=True)
    add_characters(user_db, ME, "out", excluded=True)
    add_characters(user_db, ME, "rep", "auto")
    add_profile(user_db, FRIEND)
    add_characters(user_db, FRIEND, "auto")
    before, friend = saved(user_db), saved(user_db, FRIEND)
    mine = [character(ocid, 100) for ocid in before]
    best = character("c1", 150, "챌린저스")
    nexon = Nexon(u101=[*account(12), best, *(mine if in_account else [])], u102=[])
    for number in range(1, 5):
        day(number)
        run_job(user_db, nexon)
        assert missed(user_db) == ({"auto": 1} if number == 1 else {})
    after = saved(user_db)
    assert after.keys() == ocids(*range(2, 12)) | {"c1", "pin", "out", "rep"}
    for ocid in ("pin", "out", "rep"):
        values = (f"이름{ocid}", 100, "스카니아") if in_account else before[ocid][:3]
        assert after[ocid] == (*values, ocid == "pin", ocid == "out")
    assert saved(user_db, FRIEND) == friend
    rep = f"SELECT representative_ocid FROM user_profile WHERE discord_user_id = {ME}"
    assert fetch(user_db, rep) == [("rep",)]


def test_an_excluded_character_stays_excluded_when_it_returns(user_db, day):
    """행을 지우면 다시 순위에 들 때 새 캐릭터로 들어와 보인다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    sync(user_db, nexon)
    nexon.accounts[ME] = account(3)[1:]
    day(2)
    sync(user_db, nexon)
    bot(user_db, lambda sf: service.exclude_characters(sf, ME, ["a00"]))
    for number in (3, 4, 5):
        day(number)
        sync(user_db, nexon)
    nexon.accounts[ME] = account(3)
    day(6)
    sync(user_db, nexon)
    assert saved(user_db)["a00"][-1] is True and missed(user_db) == {}


def test_putting_a_character_back_starts_a_new_count(user_db, day):
    """어제 한 번 빠진 캐릭터를 오늘 뺐다가 바로 다시 넣었다. 그대로 둔 것은 세던 대로다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(4))
    sync(user_db, nexon)
    nexon.accounts[ME] = account(4)[2:]
    day(2)
    sync(user_db, nexon)
    menu = sorted(ocids(0, 1, 2, 3))
    for chosen in (menu[1:], menu):
        assert bot(
            user_db, lambda sf, c=chosen: service.show_characters(sf, ME, menu, c)
        )
    assert missed(user_db) == {"a01": 2}
    day(3)
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(0, 2, 3) and missed(user_db) == {"a00": 3}


def test_changing_the_representative_starts_a_new_count(user_db, day):
    add_profile(user_db, ME, representative_ocid="a00")
    add_characters(user_db, ME, "a00")
    nexon = Nexon(u101=account(12))
    for number in (1, 2, 3):
        day(number)
        sync(user_db, nexon)
    bot(user_db, lambda sf: service.reset_representative(sf, ME))
    day(4)
    sync(user_db, nexon)
    assert missed(user_db) == {"a00": 4}
    day(5)
    sync(user_db, nexon)
    assert "a00" not in saved(user_db)


def test_the_best_challengers_character_follows_the_level(user_db, day):
    add_profile(user_db, ME)
    first, second = character("c1", 150, "챌린저스"), character("c2", 160, "챌린저스2")
    nexon = Nexon(u101=[*account(12), first, second])
    top = ocids(*range(2, 12))
    sync(user_db, nexon)
    first["character_level"] = 170  # 다른 챌린저스가 앞질렀다
    day(2)
    sync(user_db, nexon)
    assert saved(user_db).keys() == top | {"c1", "c2"}
    day(3)
    sync(user_db, nexon)
    assert saved(user_db).keys() == top | {"c1"}


def test_a_key_of_another_account_replaces_the_automatic_ones(user_db, day):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "pin", pinned=True)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    nexon.accounts[ME] = [character("b1", 250)]
    register(user_db, nexon)  # 같은 날 키를 바꿨다
    day(2)
    sync(user_db, nexon)
    assert saved(user_db).keys() == ocids(0, 1) | {"pin", "b1"}
    day(3)
    sync(user_db, nexon)
    assert saved(user_db).keys() == {"pin", "b1"}


def _change_key(url: str, nexon: Nexon, key: str, characters: list[dict]) -> None:
    """키를 바꿔 등록한다. 목록까지 받는 것이 시작하기의 제출과 같다."""

    async def go(sf):
        result = await service.register_key(
            nexon=nexon.client(),
            cipher=CIPHER,
            session_factory=sf,
            discord_user_id=ME,
            api_key=f"{key}-{ME}",
        )
        assert result.ok
        await _sync(sf, nexon)

    nexon.accounts[ME] = characters
    bot(url, go)


def _representative(url: str) -> str | None:
    sql = f"SELECT representative_ocid FROM user_profile WHERE discord_user_id = {ME}"
    return fetch(url, sql)[0][0]


def _pick(url: str, ocid: str) -> None:
    assert bot(url, lambda sf: service.set_representative(sf, ME, ocid))


def _exclude(url: str, *ocids: str) -> None:
    bot(url, lambda sf: service.exclude_characters(sf, ME, ocids))


def test_nothing_i_chose_in_another_account_stays(user_db, day):
    """대표는 바로 자동으로 돌아가고, 뺀 것까지 다음 매일 갱신에서 사라진다. 직접 등록한 것만 남는다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "pin", pinned=True)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    _pick(user_db, "a00")
    _exclude(user_db, "a01")
    mine = [character("b1", 250), character("b2", 210)]
    _change_key(user_db, nexon, "mine", mine)
    assert _representative(user_db) is None
    assert saved(user_db).keys() == ocids(0, 1, 2) | {"pin", "b1", "b2"}
    # 지워지기 전에도 보이지 않고, 열어 둔 화면에서 다시 고를 수 없다
    assert _shown(user_db) == {"pin", "b1", "b2"}
    assert not bot(user_db, lambda sf: service.set_representative(sf, ME, "a00"))
    menu = ["a00", "a01", "b1", "b2"]
    assert not bot(user_db, lambda sf: service.show_characters(sf, ME, menu, menu))
    day(2)
    sync(user_db, nexon)
    assert saved(user_db).keys() == {"pin", "b1", "b2"}
    assert _representative(user_db) is None


def test_going_back_the_same_day_brings_my_choices_back(user_db, day):
    """잘못 넣은 키를 바로잡으면 내가 고른 것은 그대로고, 그 사이 고른 남의 캐릭터만 사라진다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    _exclude(user_db, "a01")
    _change_key(user_db, nexon, "other", [character("b1", 299)])
    _pick(user_db, "b1")
    _change_key(user_db, nexon, "mine", account(3))
    assert _representative(user_db) is None
    day(2)
    sync(user_db, nexon)
    after = saved(user_db)
    assert after.keys() == ocids(0, 1, 2) and after["a01"][-1] is True


def test_a_new_key_of_the_same_account_keeps_my_choices(user_db, day):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    _pick(user_db, "a00")
    _exclude(user_db, "a01")
    before = saved(user_db)
    # 고른 캐릭터가 이 목록에 없어도 같은 계정이다
    _change_key(user_db, nexon, "again", account(3)[2:])
    for number in (2, 3, 4):
        day(number)
        sync(user_db, nexon)
    assert saved(user_db) == before and _representative(user_db) == "a00"


@pytest.mark.parametrize(
    "answer",
    [[], "OPENAPI00001", [character("b1", None)]],
    ids=["빈 목록", "장애", "덜 온 목록"],
)
def test_an_unsure_list_waits_for_the_next_one(user_db, day, answer):
    """어느 계정인지 모르면 그대로 두고, 온전한 목록이 오면 그때 가린다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _pick(user_db, "a00")
    _exclude(user_db, "a01")
    _change_key(user_db, nexon, "mine", account(2))
    nexon.accounts[ME] = answer
    encrypted = CIPHER.encrypt(f"other-{ME}")
    on_db(user_db, lambda conn: _swap_key(conn, encrypted))
    day(2)
    sync(user_db, nexon)
    assert _representative(user_db) == "a00" and ocids(0, 1) <= saved(user_db).keys()
    nexon.accounts[ME] = [character("b1", 250)]
    day(3)
    sync(user_db, nexon)
    assert _shown(user_db) == {"b1"} and _representative(user_db) is None
    assert ocids(0, 1) <= saved(user_db).keys()  # 다음 목록에도 없을 때 지운다
    day(4)
    sync(user_db, nexon)
    assert saved(user_db).keys() == {"b1"}


def test_changing_between_empty_accounts_still_lets_the_old_one_go(user_db, day):
    """빈 계정의 키로 거듭 바꿔도 앞 계정의 대표가 이어지지 않는다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _pick(user_db, "a00")
    for number, name in ((2, "one"), (3, "two"), (4, "three")):
        _change_key(user_db, nexon, name, [])
        day(number)
        sync(user_db, nexon)
    assert _representative(user_db) is None and saved(user_db) == {}


def test_a_character_of_the_account_i_left_is_used_nowhere(user_db):
    """가린 캐릭터는 경험치도 모으지 않고 강화 소식의 주인도 아니다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _change_key(user_db, nexon, "mine", [character("b1", 250)])
    assert ocids(0, 1) <= saved(user_db).keys()
    targets = bot(user_db, service.get_all_character_targets)
    assert {target.ocid for target in targets} == {"b1"}
    found = bot(user_db, lambda sf: owners(sf, [ME], ["a00", "a01", "b1"]))
    assert found == {"b1": ME}


@pytest.mark.parametrize("empty", [False, True], ids=["캐릭터가 있는 계정", "빈 계정"])
def test_hiding_all_of_mine_does_not_bring_the_other_account_back(user_db, day, empty):
    """새 계정에서 고를 캐릭터가 없어도 앞 계정의 캐릭터가 보이거나 남지 않는다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _change_key(user_db, nexon, "mine", [character("b1", 250)])
    _exclude(user_db, "b1")
    assert _shown(user_db) == set()
    assert bot(user_db, lambda sf: service.get_my_target(sf, ME)) is None
    assert not bot(user_db, lambda sf: get_users_history_targets(sf, [ME]))
    if empty:
        nexon.accounts[ME] = []
    day(2)
    sync(user_db, nexon)
    assert saved(user_db).keys() == {"b1"}


def test_an_account_without_characters_is_another_account(user_db, day):
    """빈 목록은 매일 갱신이 두 번 이어서 받아야 다른 계정으로 보고, 그다음에 지운다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _pick(user_db, "a00")
    _exclude(user_db, "a01")
    _change_key(user_db, nexon, "empty", [])
    register(user_db, nexon)  # 등록할 때의 빈 목록은 세지 않는다
    day(2)
    sync(user_db, nexon)
    assert _representative(user_db) == "a00" and _shown(user_db) == {"a00"}
    day(3)
    sync(user_db, nexon)
    assert _representative(user_db) is None and _shown(user_db) == set()
    day(4)
    sync(user_db, nexon)
    assert saved(user_db) == {}


def test_one_empty_list_of_my_account_changes_nothing(user_db, day):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    _pick(user_db, "a00")
    _exclude(user_db, "a01")
    before = saved(user_db)
    _change_key(user_db, nexon, "again", [])
    for number, answer in ((2, []), (3, account(3)), (4, []), (5, account(3))):
        nexon.accounts[ME] = answer
        day(number)
        sync(user_db, nexon)
        assert saved(user_db) == before and _representative(user_db) == "a00"
    assert missed(user_db) == {}


def test_one_wrong_list_of_my_account_deletes_nothing(user_db, day):
    """내 캐릭터가 모두 빠진 목록이 한 번 와도, 다음 목록에 있으면 뺀 것까지 그대로 돌아온다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    register(user_db, nexon)
    _exclude(user_db, "a01")
    before = saved(user_db)
    encrypted = CIPHER.encrypt(f"again-{ME}")
    on_db(user_db, lambda conn: _swap_key(conn, encrypted))
    for number, answer in ((2, [character("b1", 100)]), (3, account(3))):
        nexon.accounts[ME] = answer
        day(number)
        sync(user_db, nexon)
    after = saved(user_db)
    assert {ocid: after[ocid] for ocid in before} == before
    assert _shown(user_db) == {"a00", "a02", "b1"}


def test_the_same_names_are_the_same_account(user_db, day):
    """월드를 옮긴 캐릭터는 ocid 가 바뀐다. 이름이 같으면 내 계정의 새 키다."""
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(2))
    register(user_db, nexon)
    _pick(user_db, "a00")
    moved = [c | {"ocid": f"new-{c['ocid']}"} for c in account(2)]
    _change_key(user_db, nexon, "again", moved)
    assert _representative(user_db) == "a00" and missed(user_db) == {}


def _shown(url: str) -> set[str]:
    """내 설정에 보이는 캐릭터. 본인이 뺀 것은 세지 않는다."""
    return {c.ocid for c in bot(url, lambda sf: service.get_characters(sf, ME))}


def _swap_key(conn, encrypted: str) -> None:
    """키를 바꾼 직후, 아직 새 목록을 받지 못한 때."""
    conn.execute(sa.update(UserProfile).values(api_key_encrypted=encrypted))
    conn.execute(sa.update(UserCharacter).values(missed_on=service.KEY_CHANGED))


def test_the_same_key_again_marks_nothing(user_db, day):
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a00", "out", excluded=True)
    nexon = Nexon(u101=[character("b1", 250)])
    _change_key(user_db, nexon, "key", [character("b1", 250)])
    assert missed(user_db) == {}
    day(2)
    sync(user_db, nexon)
    assert "out" in saved(user_db)


def test_the_last_visible_character_stays(user_db, day):
    """계정의 캐릭터를 모두 뺐으면 저장할 것이 없다. 보이던 캐릭터까지 지우지 않는다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "a00", "a01", excluded=True)
    add_characters(user_db, ME, "old")
    for number in (1, 2, 3):
        day(number)
        assert sync(user_db, Nexon(u101=account(2)))
    assert "old" in saved(user_db) and missed(user_db) == {}


def test_records_of_a_character_that_left(user_db, day):
    """경험치 기록은 남아 다시 들면 이어진다. 강화 소식의 표시는 유저의 것이라 그대로다."""
    for user in (ME, FRIEND):
        add_profile(user_db, user)
        add_characters(user_db, user, "gone")
    record = {"discord_user_id": ME, "ocid": "gone", "character_level": 200}
    record |= {"snapshot_date": T0.date(), "fetched_at": T0, "realm": "본서버"}
    insert(user_db, "user_exp_snapshot", [record])
    mark = {"discord_user_id": ME, "kind": "starforce", "seen_at": T0}
    insert(user_db, "news_enhance_mark", [mark])
    for number in (1, 2):
        day(number)
        sync(user_db, Nexon(u101=account(1)))
    assert saved(user_db).keys() == ocids(0)
    assert saved(user_db, FRIEND).keys() == {"gone"}
    for table in ("user_exp_snapshot", "news_enhance_mark"):
        assert fetch(user_db, f"SELECT count(*) FROM {table}") == [(1,)]


def test_a_key_replaced_meanwhile_is_not_judged_by_the_old_list(user_db, day):
    """옛 키의 목록으로 새 계정의 캐릭터를 빠진 것으로 세거나 지우면 안 된다."""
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
        return await _sync(sf, nexon, daily=True)

    assert bot(user_db, go) is False
    assert saved(user_db).keys() == {"new"} and missed(user_db) == {}


def test_a_representative_i_pick_meanwhile_stays(user_db, day):
    add_profile(user_db, ME)
    nexon = Nexon(u101=account(3))
    sync(user_db, nexon)
    nexon.accounts[ME] = account(3)[1:]
    day(2)
    sync(user_db, nexon)

    async def go(sf):
        async def pick():
            assert await service.set_representative(sf, ME, "a00")

        nexon.before_answer = pick
        return await _sync(sf, nexon, daily=True)

    day(3)
    assert bot(user_db, go)
    assert "a00" in saved(user_db) and missed(user_db) == {}


def test_a_character_that_is_leaving_cannot_be_picked(user_db):
    """지우는 중에 고르면 없는 캐릭터를 대표로 가리키지 않는다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "gone", "stay")

    async def go(sf):
        async with sf() as session:
            await session.get(UserProfile, ME, with_for_update=True)
            await session.delete(await session.get(UserCharacter, (ME, "gone")))
            await session.flush()
            picking = asyncio.create_task(service.set_representative(sf, ME, "gone"))
            await asyncio.sleep(0.3)
            await session.commit()
        return await picking

    assert bot(user_db, go) is None
    assert fetch(user_db, "SELECT representative_ocid FROM user_profile") == [(None,)]


def test_the_revision_only_adds_one_empty_column(user_db):
    def move(*args: str) -> None:
        run = alembic(user_db, *args)
        assert run.returncode == 0, run.stderr

    columns = (
        "SELECT table_name, column_name, is_nullable FROM information_schema.columns"
        " WHERE table_schema = 'public'"
    )
    add_characters(user_db, ME, "a", "b", pinned=True)
    move("downgrade", "a8d3b6e0f594")  # 그 뒤의 리비전은 보지 않는다
    kept, after = saved(user_db), set(fetch(user_db, columns))
    move("downgrade", "f7c2a5d9e483")
    before = set(fetch(user_db, columns))
    assert after - before == {("user_character", "missed_on", "YES")}
    assert before < after and saved(user_db) == kept
    move("upgrade", "a8d3b6e0f594")
    assert set(fetch(user_db, columns)) == after
    assert saved(user_db) == kept and missed(user_db) == {}
    move("upgrade", "head")
    move("check")


# ── 한 사람의 상한 ───────────────────────────────────────────────────────────


def test_someone_with_registered_characters_keeps_them_all(user_db, day):
    """서버별 등록에서 옮긴 유저의 첫 갱신. 자리가 없으면 넣지 않고, 있던 것은 며칠이 지나도 그대로다."""
    add_profile(user_db, ME)
    pins = {f"p{i:02}" for i in range(MAX_SAVED_CHARACTERS - 3)}
    add_characters(user_db, ME, *pins, pinned=True)
    for number in (1, 2, 3):
        day(number)
        sync(user_db, Nexon(u101=account(12)))
        assert saved(user_db).keys() == pins | ocids(9, 10, 11)
        assert missed(user_db) == {}


def test_a_character_that_left_makes_room(user_db, day):
    add_profile(user_db, ME)
    pins = {f"p{i:02}" for i in range(MAX_SAVED_CHARACTERS - 1)}
    add_characters(user_db, ME, *pins, pinned=True)
    add_characters(user_db, ME, "auto")
    sync(user_db, Nexon(u101=account(1)))
    assert saved(user_db).keys() == pins | {"auto"}
    day(2)
    sync(user_db, Nexon(u101=account(1)))
    assert saved(user_db).keys() == pins | {"a00"}


def test_rows_stop_growing(user_db, day):
    """하루에 키를 여러 번 바꿔도 끝이 있다. 이미 있는 것은 끝에서도 고친다."""
    add_profile(user_db, ME)
    add_characters(user_db, ME, "out", excluded=True)  # 뺀 것은 세지 않는다
    nexon = Nexon()
    for turn in range(4):
        nexon.accounts[ME] = [character(f"d{turn}-{i}", 200 + i) for i in range(11)]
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
    day(2)
    assert sync(user_db, nexon)
    assert saved(user_db).keys() == {"out", "d0-10", "new"}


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
        return await _sync(sf, nexon, daily=True)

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
