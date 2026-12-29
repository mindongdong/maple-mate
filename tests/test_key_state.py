"""죽은 키 알아채기 (#109) — 무엇을 무효로 보고, 몇 번 알리고, 무엇을 남기지 않는지. DB 는 `tests/db` 가 본다."""

from __future__ import annotations

import ast
import asyncio
import logging
from pathlib import Path

import pytest

from maple_mate.nexon.errors import NexonAPIError
from maple_mate.registration import key_state

ME = 9
CIPHERTEXT = "gAAAA-암호문"
_PACKAGE = Path(__file__).resolve().parents[1] / "maple_mate"


@pytest.fixture
def seen(monkeypatch):
    """표시한 것과 알린 유저. seen.valid 는 DB 의 '아직 무효가 아니다'."""

    class Seen:
        valid = True
        marked: list = []
        told: list = []

    seen = Seen()
    seen.marked, seen.told = [], []

    async def mark_invalid(session_factory, user_id, api_key_encrypted):
        await asyncio.sleep(0)
        seen.marked.append((user_id, api_key_encrypted))
        newly, seen.valid = seen.valid, False
        return newly

    async def on_dead(user_id):
        await asyncio.sleep(0.01)
        seen.told.append(user_id)

    monkeypatch.setattr(key_state, "mark_invalid", mark_invalid)
    monkeypatch.setattr(key_state, "on_dead", on_dead)
    return seen


async def _call(exc: Exception | None = None):
    async with key_state.watch(None, ME, CIPHERTEXT):
        if exc:
            raise exc
        return "답"


def _dead() -> NexonAPIError:
    return NexonAPIError("OPENAPI00005", "bad live_secret", http_status=400)


async def test_a_dead_key_is_marked_and_told_once(seen):
    for _ in range(3):
        with pytest.raises(NexonAPIError):
            await _call(_dead())
    assert seen.marked == [(ME, CIPHERTEXT)] * 3 and seen.told == [ME]


@pytest.mark.parametrize(
    "exc",
    [
        *(NexonAPIError(f"OPENAPI{n:05}", "x") for n in range(1, 12) if n != 5),
        NexonAPIError("TIMEOUT", "x"),
        NexonAPIError(None, "<html>점검</html>", http_status=503),
        TimeoutError(),
        RuntimeError("OPENAPI00005"),
    ],
    ids=str,
)
async def test_other_errors_keep_the_key(seen, exc):
    with pytest.raises(type(exc)):
        await _call(exc)
    assert await _call() == "답"
    assert seen.marked == seen.told == []


async def test_a_cancelled_lookup_still_tells(seen):
    """강화 운은 스타포스와 잠재를 함께 부르고 하나가 실패하면 다른 하나를 멈춘다. 시간 제한도 있다."""
    with pytest.raises(ExceptionGroup):
        async with asyncio.TaskGroup() as group:
            for _ in range(3):
                group.create_task(_call(_dead()))
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0):
            await _call(_dead())
    await asyncio.gather(*key_state._marking)
    assert seen.told == [ME]


@pytest.mark.parametrize("broken", ["mark_invalid", "on_dead"])
async def test_trouble_in_telling_does_not_change_the_answer(
    seen, monkeypatch, caplog, broken
):
    async def fail(*args):
        raise RuntimeError(f"[parameters: {CIPHERTEXT} live_secret]")

    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(key_state, broken, fail)
    with pytest.raises(NexonAPIError) as raised:
        await _call(_dead())
    assert raised.value.code == "OPENAPI00005"
    assert "죽은 키 처리 실패" in caplog.text
    assert CIPHERTEXT not in caplog.text and "live_secret" not in caplog.text


# ── 빠진 호출부 ─────────────────────────────────────────────────────────────

_PERSONAL = {
    "character_list",
    "starforce_history",
    "cube_history",
    "potential_history",
    "scheduler_character_state",
}


def _personal_calls(tree: ast.AST) -> dict[bool, list[str]]:
    """개인 키로 넥슨을 부르는 곳. `watch` 안인지 → 함수 이름들."""
    found: dict[bool, list[str]] = {True: [], False: []}

    def visit(node: ast.AST, watched: bool) -> None:
        if isinstance(node, ast.AsyncWith):
            watched |= any("watch(" in ast.unparse(item) for item in node.items)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in _PERSONAL:
                found[watched].append(node.func.attr)
        for child in ast.iter_child_nodes(node):
            visit(child, watched)

    visit(tree, False)
    return found


def test_every_call_with_a_personal_key_is_watched():
    watched, bare = {}, {}
    for path in _PACKAGE.rglob("*.py"):
        name = path.relative_to(_PACKAGE).as_posix()
        if name == "nexon/client.py":
            continue
        calls = _personal_calls(ast.parse(path.read_text(encoding="utf-8")))
        if calls[True]:
            watched[name] = calls[True]
        if calls[False]:
            bare[name] = calls[False]
    assert not bare, f"개인 키로 부르는 곳은 `key_state.watch` 로 감싼다: {bare}"
    assert {name for names in watched.values() for name in names} == _PERSONAL
