"""스케줄러 홈의 값 받기 (#181) — 대상 고르기, 못 받은 캐릭터 가르기, 10초 안의 값 다시 쓰기."""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from types import SimpleNamespace

import pytest

from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import key_state
from maple_mate.scheduler import fetch

ME = 10


class Nexon:
    """가짜 넥슨. ocid 별로 답을 정하고, 부른 것을 calls 에 남긴다."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self.answers: dict[str, object] = {}
        self.no_picture: set[str] = set()

    async def scheduler_character_state(self, api_key: str, ocid: str) -> dict:
        assert api_key == "개인 키"
        self.calls.append(("state", ocid))
        await asyncio.sleep(0)
        answer = self.answers.get(ocid, {"character_name": ocid.upper()})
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
    """load(fresh=…). load.saved 가 저장된 (키, 캐릭터들) 이다."""

    async def resolve(session_factory, user_id):
        key, characters = call.saved
        return key, characters, None if characters else "캐릭터 없음"

    async def call(user_id=ME, **kwargs):
        return await fetch.load(call.deps, user_id, **kwargs)

    call.saved = "암호문", [("a", "가"), ("b", "나"), ("c", "다")]
    cipher = SimpleNamespace(decrypt=lambda encrypted: "개인 키")
    call.deps = SimpleNamespace(session_factory=None, nexon=nexon, cipher=cipher)
    monkeypatch.setattr(fetch.service, "resolve_self_characters", resolve)
    monkeypatch.setattr(fetch, "_loaded", {})
    return call


async def test_only_the_top_twenty_five_are_asked(load, nexon):
    """저장된 목록은 뺀 캐릭터가 없고 레벨이 높은 순이다(`get_characters`)."""
    load.saved = "암호문", [(f"o{i}", f"이름{i}") for i in range(28)]
    got = await load()
    asked = [ocid for kind, ocid in nexon.calls if kind == "state"]
    assert sorted(asked) == sorted(f"o{i}" for i in range(25))
    assert [c.ocid for c in got.characters] == [f"o{i}" for i in range(25)]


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
