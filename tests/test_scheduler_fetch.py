"""스케줄러 홈의 값 받기 (#181) — 대상 고르기, 못 받은 캐릭터 가르기, 10초 안의 값 다시 쓰기."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from maple_mate.compare import warm
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import key_state
from maple_mate.registration.service import CharacterInfo
from maple_mate.scheduler import fetch
from maple_mate.settings import me

ME = 10


class Nexon:
    """가짜 넥슨. ocid 별로 답을 정하고, 부른 것을 calls 에 남긴다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.answers: dict[str, object] = {}
        self.past: dict[str, object] = {}  # 지난 날짜(`2026-12-30`)의 답
        self.no_picture: set[str] = set()

    async def scheduler_character_state(
        self, api_key: str, ocid: str, date_iso: str | None = None
    ) -> dict:
        assert api_key == "개인 키"
        self.calls.append(
            ("past", f"{ocid} {date_iso}") if date_iso else ("state", ocid)
        )
        await asyncio.sleep(0)
        answer = self.answers.get(ocid, {"character_name": ocid.upper()})
        if date_iso:
            answer = self.past.get(date_iso, answer)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def character_basic(self, ocid: str) -> dict:
        if ocid in self.no_picture:
            raise error("OPENAPI00001")
        return {"character_image": f"https://image/{ocid}"}

    async def fetch_image(self, url: str, **kwargs) -> bytes:
        self.calls.append(("image", url))
        return url.encode()

    def count(self, kind: str) -> int:
        return sum(1 for name, _ in self.calls if name == kind)


def error(code: str) -> NexonAPIError:
    return NexonAPIError(code, "넥슨이 준 원문", http_status=400)


@pytest.fixture
def nexon() -> Nexon:
    return Nexon()


@pytest.fixture
def load(monkeypatch, nexon):
    """load(fresh=…). load.saved 가 저장된 (키, 캐릭터들), load.hidden 이 스케줄러에서만 뺀 ocid 들이다."""

    async def target(session_factory, user_id):
        key, characters = call.saved
        return SimpleNamespace(api_key_encrypted=key) if characters else None

    async def get_characters(session_factory, user_id):
        return [
            CharacterInfo(ocid, name, 200, False, scheduler_hidden=ocid in call.hidden)
            for ocid, name in call.saved[1]
        ]

    async def call(user_id=ME, **kwargs):
        return await fetch.load(call.deps, user_id, **kwargs)

    call.saved = "암호문", [("a", "가"), ("b", "나"), ("c", "다")]
    call.hidden = set()
    cipher = SimpleNamespace(decrypt=lambda encrypted: "개인 키")
    call.deps = SimpleNamespace(session_factory=None, nexon=nexon, cipher=cipher)
    monkeypatch.setattr(fetch.service, "get_my_history_target", target)
    monkeypatch.setattr(fetch.service, "get_characters", get_characters)
    monkeypatch.setattr(fetch, "_loaded", {})
    monkeypatch.setattr(fetch, "_today", {})
    monkeypatch.setattr(fetch, "_past", {})
    monkeypatch.setattr(fetch, "_asked", {})
    return call


async def test_only_the_top_twenty_five_are_asked(load, nexon):
    """저장된 목록은 뺀 캐릭터가 없고 레벨이 높은 순이다(`get_characters`)."""
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(28)]
    got = await load()
    asked = [ocid for kind, ocid in nexon.calls if kind == "state"]
    assert sorted(asked) == sorted(f"o{i}" for i in range(25))
    assert [c.ocid for c in got.characters] == [f"o{i}" for i in range(25)]


# ── 스케줄러에서만 뺀 캐릭터 (#190) ─────────────────────────────────────────


async def test_hidden_characters_are_not_asked(load, nexon):
    load.hidden = {"b"}
    got = await load()
    assert [ocid for kind, ocid in nexon.calls if kind == "state"] == ["a", "c"]
    assert [c.ocid for c in got.characters] == ["a", "c"]
    assert got.hidden == 1 and got.failed == ()


async def test_hiding_does_not_bring_up_the_twenty_sixth(load, nexon):
    """메뉴에 나오는 25개 안에서만 뺀다. 그 밖의 캐릭터는 빼 두었어도 세지 않는다."""
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(28)]
    load.hidden = {"o0", "o1", "o27"}
    got = await load()
    assert [c.ocid for c in got.characters] == [f"o{i}" for i in range(2, 25)]
    assert nexon.count("state") == 23 and got.hidden == 2


async def test_when_only_hidden_ones_are_left_they_come_back(load):
    """남긴 하나를 비교에서도 빼거나 그 캐릭터가 지워졌다. 빈 화면 대신 남은 것이 모두 나온다."""
    load.hidden = {"b", "c"}
    load.saved = "암호문", [("b", "나"), ("c", "다")]
    got = await load()
    assert [c.ocid for c in got.characters] == ["b", "c"] and got.hidden == 0


async def test_hiding_or_bringing_back_is_asked_again(load, nexon):
    await load()
    load.hidden = {"a"}
    assert [c.ocid for c in (await load()).characters] == ["b", "c"]
    load.hidden = set()
    assert [c.ocid for c in (await load()).characters] == ["a", "b", "c"]
    assert nexon.count("state") == 3 + 2 + 3


@pytest.mark.parametrize("code", ["OPENAPI00003", "OPENAPI00004"])
async def test_characters_nexon_does_not_cover_are_not_failures(load, nexon, code):
    nexon.answers["b"] = error(code)
    got = await load()
    assert [c.ocid for c in got.characters] == ["a", "c"]
    assert got.failed == ()


@pytest.mark.parametrize(
    "answer",
    [
        error("OPENAPI00011"),
        error("OPENAPI00002"),
        NexonAPIError("TIMEOUT", None, error_class=ErrorClass.TIMEOUT),
        ValueError("200 인데 JSON 이 아님"),
        ["목록이 왔다"],
    ],
)
async def test_failures_are_kept_apart(load, nexon, answer, caplog):
    """한 캐릭터의 오류나 이상한 응답이 나머지를 막지 않는다. 응답의 원문은 로그에 남기지 않는다."""
    nexon.answers["b"] = answer
    with caplog.at_level(logging.DEBUG):
        got = await load()
    assert [c.ocid for c in got.characters] == ["a", "c"]
    assert got.failed == ("나",)
    assert "스케줄러" in caplog.text
    assert "원문" not in caplog.text and "개인 키" not in caplog.text


async def test_a_dead_key_is_not_used_for_the_rest(load, nexon, monkeypatch):
    """같은 키로 나머지를 부르지 않는다. 받아 둔 것도 보여 주지 않는다 (#109)."""
    died = []

    async def mark_invalid(session_factory, user_id, api_key_encrypted):
        died.append((user_id, api_key_encrypted))
        return True

    async def one_at_a_time(api_key, ocid):  # 진짜 클라이언트는 키마다 간격을 둔다
        async with turn:
            await asyncio.sleep(0.01)
            return await answer(api_key, ocid)

    turn, answer = asyncio.Lock(), nexon.scheduler_character_state
    monkeypatch.setattr(nexon, "scheduler_character_state", one_at_a_time)
    monkeypatch.setattr(key_state, "mark_invalid", mark_invalid)
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(5)]
    nexon.answers["o1"] = error("OPENAPI00005")
    got = await load()
    assert [ocid for kind, ocid in nexon.calls if kind == "state"] == ["o0", "o1"]
    assert died == [(ME, "암호문")]
    assert got.characters == () and len(got.failed) == 5


async def test_a_character_that_never_answers_is_given_up(load, nexon, monkeypatch):
    async def never(api_key, ocid):
        await asyncio.sleep(60)

    monkeypatch.setattr(fetch, "CHARACTER_LIMIT", 0.01)
    monkeypatch.setattr(nexon, "scheduler_character_state", never)
    got = await load()
    assert got.characters == () and got.failed == ("가", "나", "다")


async def test_the_name_comes_from_nexon_or_the_saved_one(load, nexon):
    nexon.answers["b"] = {}
    got = await load()
    names = [c.homework.character_name for c in got.characters]
    assert names == ["A", "나", "C"]


async def test_without_characters_nothing_is_asked(load, nexon):
    load.saved = "암호문", []
    got = await load()
    assert got.characters == () and got.failed == ()
    assert nexon.calls == []


# ── 10초 안의 값 ────────────────────────────────────────────────────────────


async def test_values_are_used_again_for_ten_seconds(load, nexon, monkeypatch):
    first = await load()
    assert await load() is first
    assert nexon.count("state") == 3
    assert fetch.FRESH == timedelta(seconds=10)
    monkeypatch.setattr(fetch, "FRESH", timedelta(0))
    assert await load() is not first
    assert nexon.count("state") == 6


async def test_refresh_always_asks(load, nexon):
    first = await load()
    second = await load(fresh=True)
    assert second is not first and nexon.count("state") == 6
    assert await load() is second


async def test_failures_are_also_remembered(load, nexon):
    """막힌 동안 여는 버튼을 눌러도 넥슨을 다시 부르지 않는다."""
    nexon.answers = dict.fromkeys("abc", error("OPENAPI00011"))
    await load()
    assert (await load()).failed == ("가", "나", "다")
    assert nexon.count("state") == 3


@pytest.mark.parametrize(
    "saved",
    [("암호문", [("a", "가"), ("c", "다")]), ("새 키", [("a", "가"), ("b", "나")])],
)
async def test_changed_key_or_characters_are_asked_again(load, nexon, saved):
    await load()
    load.saved = saved
    got = await load()
    assert [c.ocid for c in got.characters] == [ocid for ocid, _ in saved[1]]
    assert nexon.count("state") == 5


async def test_values_are_not_shared_between_users(load, nexon):
    await load()
    await load(user_id=ME + 1)
    assert nexon.count("state") == 6


async def test_pressing_twice_at_once_asks_once(load, nexon):
    one, two = await asyncio.gather(load(), load())
    assert one is two and nexon.count("state") == 3


async def test_old_values_do_not_pile_up(load, monkeypatch):
    await load()
    monkeypatch.setattr(fetch, "FRESH", timedelta(0))
    await load(user_id=ME + 1)
    assert list(fetch._loaded) == [ME + 1]


async def test_the_saved_key_is_not_in_the_repr(load):
    assert "암호문" not in repr(await load())


# ── 오늘 받은 값 (#186) ─────────────────────────────────────────────────────

_DOWN = error("OPENAPI00011")


@pytest.fixture
def clock(monkeypatch):
    """fetch 가 보는 시각. clock(시, 분, day=…) 로 옮긴다."""

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return move.at

    def move(hour, minute, *, day=28):
        move.at = datetime(2026, 12, day, hour, minute, tzinfo=fetch.KST)

    move(9, 40)
    monkeypatch.setattr(fetch, "datetime", Clock)
    return move


async def test_a_failure_does_not_erase_what_came_today(load, nexon, clock):
    await load()
    clock(12, 0)
    nexon.answers["b"] = _DOWN
    got = await load()  # 가, 다는 12:00 에 다시 받았다
    assert got.failed == ("나",)
    assert [(c.ocid, f"{c.at:%H:%M}") for c in got.last] == [("b", "09:40")]
    clock(21, 4)
    nexon.answers = dict.fromkeys("abc", _DOWN)
    got = await load()
    assert got.characters == ()
    times = [(c.ocid, f"{c.at:%H:%M}") for c in got.last]
    assert times == [("a", "12:00"), ("b", "09:40"), ("c", "12:00")]


async def test_yesterdays_values_are_never_used(load, nexon, clock):
    clock(23, 59)
    await load()
    clock(0, 0, day=29)  # 받아 둔 지 10초가 안 됐어도, 아직 지우지 않았어도
    nexon.answers = dict.fromkeys("abc", _DOWN)
    got = await load()
    assert got.characters == got.last == ()
    assert fetch._today
    fetch.forget_old()
    assert fetch._today == {}


async def test_forgetting_leaves_other_users_alone(load, nexon, clock):
    await load()
    await load(user_id=ME + 1)
    fetch.forget(ME)
    nexon.answers = dict.fromkeys("abc", _DOWN)
    assert (await load(fresh=True)).last == ()
    assert len((await load(user_id=ME + 1, fresh=True)).last) == 3


async def test_values_that_arrive_after_forgetting_are_dropped(load, nexon):
    """받는 동안 키를 지웠다."""
    asking = asyncio.create_task(load())
    while not nexon.calls:
        await asyncio.sleep(0)
    fetch.forget(ME)
    await asking
    assert fetch._loaded == fetch._today == {}


async def test_characters_that_are_gone_are_not_shown(load, nexon, clock):
    await load()
    load.saved = "암호문", [("a", "가")]
    nexon.answers = dict.fromkeys("abc", _DOWN)
    assert [c.ocid for c in (await load()).last] == ["a"]


async def test_the_half_hourly_job_forgets_old_values(monkeypatch):
    """미리 받기를 끈 봇에서도 지운다(#142)."""
    done = []
    deps = SimpleNamespace(config=SimpleNamespace(compare_warm=False))
    monkeypatch.setattr(fetch, "forget_old", lambda: done.append(True))
    await warm.run_warm_job(SimpleNamespace(guilds=[]), deps)
    assert done == [True]


def test_every_change_of_key_or_characters_forgets_the_values():
    """키나 캐릭터를 바꾸는 저장 함수를 부르는 곳마다 `fetch.forget` 이 있다."""
    changes = re.compile(
        r"await service\.(register_key|delete_user|exclude_characters|show_characters"
        r"|show_in_scheduler)\("
    )
    found = {}
    for path in Path(fetch.__file__).parents[1].rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if count := len(changes.findall(source)):
            found[path.name] = (count, source.count("fetch.forget("))
    assert found == {"start.py": (1, 1), "me.py": (3, 3)}


def test_only_a_change_of_characters_keeps_the_daily_share():
    """캐릭터를 뺐다 넣어 지난 기록의 하루 몫을 되돌리지 못한다. 키를 지우면 남기지 않는다."""
    calls = re.compile(r"await service\.(\w+)\([^\n]*\n +fetch\.forget\((.*)\)")
    source = Path(me.__file__).read_text(encoding="utf-8")
    assert dict(calls.findall(source)) == {
        "show_characters": "me, same_key=True",
        "show_in_scheduler": "me, same_key=True",
        "delete_user": "me",
    }


def test_every_change_of_the_key_forgets_the_luck():
    """키를 바꾸는 저장 함수를 부르는 곳마다 비교의 `forget` 도 있다."""
    changes = re.compile(r"await service\.(register_key|delete_user)\(")
    found = {}
    for path in Path(fetch.__file__).parents[1].rglob("*.py"):
        source = path.read_text(encoding="utf-8")
        if count := len(changes.findall(source)):
            found[path.name] = (count, source.count("compare_data.forget("))
    assert found == {"start.py": (1, 1), "me.py": (1, 1)}


# ── 얼굴 ────────────────────────────────────────────────────────────────────


async def test_faces_are_kept_with_the_values(load, nexon):
    nexon.no_picture = {"b"}
    got = await load()
    wanted = {"a": "E02", "b": "E02", "c": "E09"}
    faces = await fetch.faces(load.deps, got, wanted)
    assert b"emotion=E02" in faces["a"] and b"action=A00" in faces["a"]
    assert b"emotion=E09" in faces["c"]
    assert faces["b"] is None
    await fetch.faces(load.deps, got, wanted)
    assert nexon.count("image") == 2
    # 다 끝내서 표정이 바뀐 캐릭터만 새로 받는다
    await fetch.faces(load.deps, got, wanted | {"a": "E09"})
    assert nexon.count("image") == 3


async def test_a_slow_picture_does_not_hold_the_values(load, nexon, monkeypatch):
    async def never(ocid):
        await asyncio.sleep(60)

    monkeypatch.setattr(fetch, "PICTURE_LIMIT", 0.01)
    monkeypatch.setattr(nexon, "character_basic", never)
    got = await load()
    assert len(got.characters) == 3
    assert await fetch.faces(load.deps, got, {"a": "E02"}) == {"a": None}
