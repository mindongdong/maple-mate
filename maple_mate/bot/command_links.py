"""누르는 명령 링크 (ADR-0026) — 안내 문구의 `` `/명령` `` 을 디스코드 명령 멘션으로 바꾼다.

명령 멘션(`</이름:ID>`)은 누르면 입력창에 그 명령이 채워진다. ID 는 트리 동기화 결과에만
있으므로 봇이 동기화 직후 `register` 로 한 번 채운다. 채워지기 전(테스트·동기화 실패)이나
모르는 명령(숨김 `/비틱` 등)은 원문 그대로 둔다 — 문구 쪽은 지금처럼 `` `/명령` `` 으로 쓰면 된다.

멘션은 메시지 글과 임베드 설명·필드 값에서 렌더된다(제목·푸터는 원문 유지).
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import discord
from discord import app_commands

_MENTIONS: dict[str, str] = {}  # 'qualified name' → '</qualified name:id>'
_BACKTICKED = re.compile(r"`/([^`]+)`")


def register(commands: Iterable[app_commands.AppCommand]) -> None:
    """동기화된 명령으로 멘션 표를 다시 채운다. 그룹은 실행 가능한 서브커맨드만 담는다."""
    _MENTIONS.clear()
    for command in commands:
        if command.type is not discord.AppCommandType.chat_input:
            continue  # 우클릭 메뉴 명령은 멘션이 없다
        subs = [
            o for o in command.options if isinstance(o, app_commands.AppCommandGroup)
        ]
        if not subs:
            _MENTIONS[command.name] = command.mention
        for sub in subs:
            _MENTIONS[sub.qualified_name] = sub.mention


def link_commands(text: str) -> str:
    """`` `/명령` `` → 명령 멘션. 표에 없는 명령은 그대로."""
    return _BACKTICKED.sub(lambda m: _MENTIONS.get(m[1], m[0]), text)
