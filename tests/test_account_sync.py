"""계정 캐릭터 목록(ADR-0025) 단위테스트 — 클라이언트(`character/list` 평탄화), 변환, 조회 실패 분기.

DB·넥슨은 모두 가짜. 저장된 캐릭터와 맞추는 일은 `tests/db/test_auto_sync.py` 가 본다.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from cryptography.fernet import Fernet

from maple_mate.bot import texts
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import NexonAPIError
from maple_mate.registration import service
from maple_mate.registration.service import AccountCharacter, CharacterInfo
from maple_mate.security.crypto import KeyCipher


def _acc(ocid, nick, level, world="크로아", job="히어로") -> AccountCharacter:
    return AccountCharacter(ocid=ocid, nickname=nick, world=world, job=job, level=level)


def _info(ocid, nick, level, world="크로아", rep=False) -> CharacterInfo:
    return CharacterInfo(
        ocid=ocid, nickname=nick, level=level, is_representative=rep, world=world
    )


# ── 클라이언트 ───────────────────────────────────────────────────────────────


async def test_character_list_flattens_accounts_with_personal_key():
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["key"] = request.headers["x-nxopen-api-key"]
        return httpx.Response(
            200,
            json={
                "account_list": [
                    {"account_id": "a1", "character_list": [{"ocid": "o1"}]},
                    {"account_id": "a2", "character_list": [{"ocid": "o2"}]},
                ]
            },
        )

    client = NexonClient(
        "app_key",
        throttle=0,
        personal_throttle=0,
        transport=httpx.MockTransport(handler),
    )
    assert await client.character_list("personal") == [{"ocid": "o1"}, {"ocid": "o2"}]
    assert seen == {"path": "/maplestory/v1/character/list", "key": "personal"}
    await client.aclose()


@pytest.mark.parametrize("broken", [None, {}, {"character_list": None}])
async def test_character_list_with_a_broken_account_is_an_error(broken):
    body = {"account_list": [{"character_list": [{"ocid": "o1"}]}, broken]}
    client = NexonClient(
        "app_key",
        throttle=0,
        personal_throttle=0,
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=body)),
    )
    with pytest.raises(NexonAPIError):
        await client.character_list("personal")
    await client.aclose()


# ── 순수 변환 ───────────────────────────────────────────────────────────


def test_to_account_characters_parses():
    rows = service.to_account_characters(
        [
            {
                "ocid": "o1",
                "character_name": "본캐",
                "world_name": "크로아",
                "character_class": "히어로",
                "character_level": "285",
            },
            {"ocid": "o3", "character_name": "레벨이상", "character_level": "?"},
            {"ocid": "o1", "character_name": "또 온 본캐", "character_level": 1},
        ]
    )
    assert rows == [
        replace(_acc("o1", "본캐", 285), mixed_level=True),
        AccountCharacter(
            ocid="o3", nickname="레벨이상", world=None, job=None, level=None
        ),
    ]


@pytest.mark.parametrize(
    "broken",
    [
        {"ocid": "", "character_name": "빈ocid"},
        {"ocid": "o2"},
        {"ocid": 2, "character_name": "숫자"},
        {"ocid": "o2", "character_name": ["배열"]},
        None,
    ],
)
def test_one_broken_item_makes_the_whole_list_unreadable(broken):
    good = {"ocid": "o1", "character_name": "본캐"}
    assert service.to_account_characters([good, broken]) is None


def test_unread_level_and_world_keep_the_stored_ones():
    unread = _acc("o1", "새닉", None, world=None).filled(level=280, world="크로아")
    assert unread == _acc("o1", "새닉", 280, world="크로아")
    read = _acc("o1", "본캐", 285, world="스카니아")
    assert read.filled(level=280, world="크로아") == read


# ── 서비스 ───────────────────────────────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _Session:
    def __init__(self, *, reg=None, chars=()):
        self.reg = reg
        self.chars = list(chars)
        self.statements: list = []
        self.committed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, model, key):
        return self.reg

    async def execute(self, stmt):
        self.statements.append(stmt)
        return _Rows(self.chars) if stmt.is_select else SimpleNamespace(rowcount=1)

    async def commit(self):
        self.committed = True


_CIPHER = KeyCipher(Fernet.generate_key())


class _Nexon:
    def __init__(self, rows=None, error=None):
        self.rows, self.error, self.keys = rows or [], error, []

    async def character_list(self, api_key):
        self.keys.append(api_key)
        if self.error:
            raise self.error
        return self.rows


async def _fetch(session, nexon):
    return await service.fetch_account_characters(
        nexon=nexon,
        cipher=_CIPHER,
        session_factory=lambda: session,
        discord_user_id=10,
    )


async def test_fetch_account_characters_paths():
    reg = SimpleNamespace(
        api_key_encrypted=_CIPHER.encrypt("my-key"), key_invalid_at=None
    )
    nexon = _Nexon(
        rows=[{"ocid": "o1", "character_name": "본캐", "character_level": 285}]
    )
    chars, error = await _fetch(_Session(reg=reg), nexon)
    assert error is None and [c.ocid for c in chars] == ["o1"]
    assert nexon.keys == ["my-key"]  # 복호화한 개인 키로 1콜

    missing = await _fetch(_Session(reg=None), _Nexon())
    assert missing == (None, texts.ME_CHARACTER_NO_KEY)
    invalid = _Nexon(error=NexonAPIError("OPENAPI00005", "x", http_status=400))
    assert await _fetch(_Session(reg=reg), invalid) == (None, texts.KEY_DEAD)
    broken = _Nexon(rows=[{"ocid": "o1", "character_name": "본캐"}, {"ocid": "o2"}])
    unavailable = (None, texts.COMPARE_UNAVAILABLE)
    assert await _fetch(_Session(reg=reg), broken) == unavailable
    limited = _Nexon(error=NexonAPIError("OPENAPI00007", "x", http_status=429))
    assert await _fetch(_Session(reg=reg), limited) == unavailable
    other_master = KeyCipher(Fernet.generate_key()).encrypt("my-key")
    unreadable = SimpleNamespace(api_key_encrypted=other_master, key_invalid_at=None)
    nexon = _Nexon()
    assert await _fetch(_Session(reg=unreadable), nexon) == (None, texts.KEY_DEAD)
    assert nexon.keys == []  # 복호화 실패면 넥슨 호출 없음
