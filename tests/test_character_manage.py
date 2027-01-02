"""캐릭터 빼기·대표 자동 복귀와 캐릭터 목록 그림 단위테스트 (ADR-0023, ADR-0033).

서비스는 가짜 세션으로 발행 SQL·반환값을 본다(DB·디스코드 없이). 키 삭제는
`tests/db/test_accounts.py` 가 실제 Postgres 로 본다.
"""

from __future__ import annotations

import asyncio
import io
from types import SimpleNamespace

import pytest
from PIL import Image
from sqlalchemy.dialects import postgresql

from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration import commands as reg_commands
from maple_mate.registration import service
from maple_mate.registration.service import CharacterInfo


def _info(ocid: str, nick: str, level: int, rep: bool = False) -> CharacterInfo:
    return CharacterInfo(ocid=ocid, nickname=nick, level=level, is_representative=rep)


def _char_row(ocid: str, nick: str):
    return SimpleNamespace(
        discord_user_id=10, ocid=ocid, maple_nickname=nick, level=200
    )


# ── 서비스: 가짜 세션 ────────────────────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _Session:
    def __init__(self, *, chars=(), reg=None, rowcount=0):
        self.chars = list(chars)
        self.reg = reg
        self.rowcount = rowcount
        self.statements: list = []
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def execute(self, stmt):
        self.statements.append(stmt)
        if stmt.is_select:
            return _Rows(self.chars)
        return SimpleNamespace(rowcount=self.rowcount)

    async def get(self, model, key):
        return self.reg

    async def commit(self):
        self.committed = True


def _sql(stmt) -> str:
    return str(stmt.compile())


async def test_exclude_characters_only_own_and_resets_rep_pointer():
    session = _Session(chars=[_char_row("o1", "본캐"), _char_row("o2", "부캐")])
    removed, unsubscribed = await service.exclude_characters(
        lambda: session, 10, ["o2", "남의것"]
    )

    assert (removed, unsubscribed) == (["부캐"], False)  # 1개 남음 → 구독 유지
    _, exclude_stmt, update_stmt, close_stmt = session.statements
    assert "user_character.ocid IN" in _sql(exclude_stmt)
    params = exclude_stmt.compile().params  # 행은 남기고 표시만 한다
    assert exclude_stmt.is_update and params["excluded"] is True
    assert params["ocid_1"] == ["o2"]  # 본인 것만
    # 뺀 캐릭터가 대표였으면 포인터를 NULL(자동)로 — 본인 행 범위로만
    assert update_stmt.is_update and "representative_ocid IN" in _sql(update_stmt)
    params = update_stmt.compile().params
    assert params["discord_user_id_1"] == 10
    assert params["representative_ocid_1"] == ["o2"]
    # 내가 나온 친구의 공유 링크도 닫는다 (#367)
    assert close_stmt.is_update and "share_link.friend_ids @>" in str(
        close_stmt.compile(dialect=postgresql.dialect())
    )
    assert session.committed


async def test_exclude_all_characters_turns_off_the_scheduler_alert():
    session = _Session(chars=[_char_row("o1", "본캐")], rowcount=1)
    removed, unsubscribed = await service.exclude_characters(
        lambda: session, 10, ["o1"]
    )
    assert (removed, unsubscribed) == (["본캐"], True)
    last = session.statements[-1]  # 시각과 묶음은 남는다
    assert last.is_update and "user_scheduler_subscription" in _sql(last)
    assert last.compile().params["enabled"] is False


async def test_exclude_characters_nothing_matching_is_noop():
    session = _Session(chars=[_char_row("o1", "본캐")])
    assert await service.exclude_characters(lambda: session, 10, ["x"]) == (
        [],
        False,
    )
    assert len(session.statements) == 1 and not session.committed  # 조회만
    assert await service.exclude_characters(lambda: _Session(), 10, []) == (
        [],
        False,
    )


async def test_reset_representative_sets_null():
    session = _Session()
    await service.reset_representative(lambda: session, 10)
    [stmt] = session.statements
    assert stmt.is_update and stmt.compile().params["representative_ocid"] is None


# ── 캐릭터 목록 그림 ─────────────────────────────────────────────────────────


class _Nexon:
    """basics = 조회한 ocid 기록."""

    def __init__(self) -> None:
        self.basics: list[str] = []

    async def character_basic(self, ocid: str) -> dict:
        self.basics.append(ocid)
        return {"character_level": 281, "world_name": "스카니아"}


async def test_picture_is_fetched_once_but_failures_are_retried(monkeypatch):
    pictures = iter([b"PNG", None, b"PNG"])

    async def pose_image(*args):
        return next(pictures)

    monkeypatch.setattr(reg_commands, "pose_image", pose_image)
    monkeypatch.setattr(reg_commands, "render_character_list", lambda *_: b"LIST")
    chars = [_info("o1", "본캐", 280, True), _info("o2", "부캐", 250)]
    deps, looks = SimpleNamespace(nexon=_Nexon()), {}
    for _ in range(3):  # o2 는 그림을 못 받음 → o2 만 다시 → 모두 있으니 안 받음
        assert await reg_commands.render_list(deps, chars, looks) == b"LIST"
    assert deps.nexon.basics == ["o1", "o2", "o2"]


@pytest.mark.parametrize(
    "error",
    [
        NexonAPIError("X", "x", http_status=500, error_class=ErrorClass.TIMEOUT),
        ValueError("JSON 이 아닌 점검 페이지"),
        None,  # 응답이 오지 않음
    ],
)
async def test_nexon_trouble_never_blocks_the_list(monkeypatch, error):
    async def down(ocid):
        if error is None:
            await asyncio.sleep(30)
        raise error

    monkeypatch.setattr(reg_commands, "_LOOK_TIMEOUT", 0.01)
    deps = SimpleNamespace(nexon=SimpleNamespace(character_basic=down))
    card = await reg_commands.render_list(deps, [_info("o1", "본캐", 280, True)], {})
    assert Image.open(io.BytesIO(card)).format == "WEBP"


async def test_list_tiles_show_live_level_and_each_realm_representative(monkeypatch):
    captured: list = []

    def fake_render(tiles, limit):
        captured.extend(tiles)
        return b"PNG"

    monkeypatch.setattr(reg_commands, "render_character_list", fake_render)
    chars = [
        CharacterInfo("c1", "챌캐", 290, True, "챌린저스3"),
        CharacterInfo("m1", "본캐", 280, False, "스카니아"),
        CharacterInfo("m2", "부캐", 270, False, None),
    ]
    looks = {
        "c1": reg_commands._Look(level=291),
        "m1": reg_commands._Look(),  # 조회 실패 → 저장된 레벨
        "m2": reg_commands._Look(level=285),
    }
    await reg_commands.render_list(object(), chars, looks)
    # 본서버 먼저, 보이는 레벨순. 대표는 본서버·챌린저스 각각(명령이 실제로 쓰는 캐릭터).
    assert [(t.name, t.level, t.representative) for t in captured] == [
        ("부캐", 285, False),
        ("본캐", 280, True),
        ("챌캐", 291, True),
    ]
