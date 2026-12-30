"""경험치 그래프의 조회와 매일의 30일 채우기를 실제 Postgres 에서 (#270)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from types import SimpleNamespace

import pytest

from maple_mate.leaderboard import broadcast
from maple_mate.leaderboard import service as exp
from maple_mate.nexon.client import KST
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.service import get_representatives

from .helpers import bot, fetch, insert
from .test_accounts import add_characters, add_profile, join

pytestmark = pytest.mark.db

DAY = date(2026, 12, 28)


def _row(user: int, ocid: str, day: date, level: int, rate: float | None) -> dict:
    return {
        "discord_user_id": user,
        "ocid": ocid,
        "snapshot_date": day,
        "realm": "본서버",
        "character_level": level,
        "exp_rate": rate,
    }


def test_records_are_read_by_the_person_and_the_character(user_db):
    before = DAY - timedelta(days=1)
    rows = [
        _row(1, "같은", before, 280, 10.0),
        _row(1, "같은", DAY, 280, 50.0),
        _row(2, "같은", DAY, 270, 25.0),  # 두 사람이 한 캐릭터를 두었다
        _row(2, "다른", before, 260, None),  # 경험치를 못 받은 날
        _row(1, "남의", DAY, 299, 0.0),
    ]
    insert(user_db, "user_exp_snapshot", rows)
    whose = [(2, "같은"), (1, "같은"), (2, "다른"), (3, "없음")]
    found = bot(user_db, lambda sf: exp.history_of(sf, whose, [before, DAY]))
    assert found == {
        (2, "같은"): [(before, None), (DAY, 270.25)],
        (1, "같은"): [(before, pytest.approx(280.1)), (DAY, 280.5)],
        (2, "다른"): [(before, None), (DAY, None)],
        (3, "없음"): [(before, None), (DAY, None)],
    }


def _people(url: str) -> None:
    """1은 두 서버에 참여, 2는 챌린저스도, 3은 참여 안 함, 4는 키가 무효다."""
    for user in (1, 2, 3, 4):
        add_profile(
            url, user, **({"key_invalid_at": datetime.now(KST)} if user == 4 else {})
        )
        add_characters(url, user, f"a{user}", world="스카니아")
    add_characters(url, 1, "부캐", world="스카니아", level=100)
    add_characters(url, 2, "c2", world="챌린저스")
    join(url, (1, 1), (2, 1), (1, 2), (1, 4))


def test_the_daily_job_fills_a_month_for_who_joined(user_db, challengers_enabled):
    _people(user_db)
    targets = bot(user_db, get_representatives)
    assert [(t.discord_user_id, t.ocid) for t in targets] == [
        (1, "a1"),
        (2, "a2"),
        (2, "c2"),
    ]
    born = DAY - timedelta(days=12)
    calls: list[tuple[str, date]] = []

    async def character_basic(ocid, day):
        day = date.fromisoformat(day)
        calls.append((ocid, day))
        if ocid == "c2" and day < born:
            raise NexonAPIError("x", "x", error_class=ErrorClass.DATA_NOT_READY)
        return {"character_level": 280, "character_exp_rate": "10.0"}

    nexon = SimpleNamespace(character_basic=character_basic)

    async def job(sf):
        deps = SimpleNamespace(session_factory=sf, nexon=nexon)
        await broadcast._fill_month(deps, DAY)

    def fill() -> int:
        calls.clear()
        bot(user_db, job)
        return len(calls)

    dates = exp.sample_dates(DAY, 30)
    assert fill() == len(dates) * 2 + sum(day >= born for day in dates) + 1
    assert fill() == 1  # 만들기 전의 날 하루만 다시 묻는다
    stored = fetch(user_db, "SELECT DISTINCT ocid FROM user_exp_snapshot ORDER BY ocid")
    assert stored == [("a1",), ("a2",), ("c2",)]
