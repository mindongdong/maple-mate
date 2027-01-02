"""메시지·임베드 글에 넣는 이름의 안전 처리와 조사 (#143).

닉네임·서버 별명은 유저가 정한 글이라 그대로 넣으면 꾸밈·멘션·링크로 풀린다. 글로 만드는 순간에만
쓴다 — 버튼·선택 메뉴·자동완성·그림은 마크다운을 풀지 않아 역슬래시가 그대로 보인다.
"""

from __future__ import annotations

import re

import discord

from . import texts

# 공백이 아닌 제어 문자와 글 방향을 바꾸는 문자
_HIDDEN = re.compile(
    r"[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
# 꾸밈·멘션·링크를 여는 기호. discord 의 escape_markdown 은 `<` 와 둘째 링크부터를 남겨 직접 막는다.
# `/` 를 막는 까닭: `discord.gg/…` 는 `://` 없이도 초대로 읽힌다.
_MARKUP = re.compile(r"[\\*_~`|<\[/]|:(?=/)|^[#>-]")
# 줄 앞의 "1. " 은 번호 목록이 된다. 숫자 앞의 역슬래시는 그대로 보여 점을 막는다.
_NUMBERED = re.compile(r"^(\d+)\.")


def plain_name(name: str) -> str:
    """디스코드 밖으로 나가는 글에 넣을 이름. 숨은 문자만 빼고 한 줄로 만든다."""
    return " ".join(_HIDDEN.sub("", name).split())


def safe_name(name: str) -> str:
    """이름을 화면에 같은 글자로 보이면서 꾸밈·멘션·링크가 되지 않는 한 줄 글로."""
    line = plain_name(name)
    line = _MARKUP.sub(r"\\\g<0>", discord.utils.escape_mentions(line))
    return _NUMBERED.sub(r"\1\\.", line)


def with_topic(name: str) -> str:
    """`safe_name` 에 `은`·`는` 을 붙인다. 한글과 숫자만 소리로 고르고, 그 밖은 `은(는)`."""
    return safe_name(name) + _by_sound(name, "은", "는", "은(는)")


def with_object(name: str) -> str:
    """`safe_name` 에 `을`·`를` 을 붙인다. 소리를 모르면 `을(를)`."""
    return safe_name(name) + _by_sound(name, "을", "를", "을(를)")


def with_subject(name: str) -> str:
    """`safe_name` 에 `이`·`가` 를 붙인다. 소리를 모르면 `이(가)`."""
    return safe_name(name) + _by_sound(name, "이", "가", "이(가)")


def with_is(name: str) -> str:
    """`safe_name` 에 `이에요`·`예요` 를 붙인다. 소리를 모르면 `이에요`."""
    return safe_name(name) + _by_sound(name, *texts.IS, texts.IS[0])


def _by_sound(name: str, closed: str, opened: str, unknown: str) -> str:
    """마지막 글자에 받침이 있으면 closed, 없으면 opened."""
    last = name[-1:]
    if "가" <= last <= "힣":
        return closed if (ord(last) - ord("가")) % 28 else opened
    if last and last in "0123456789":
        return closed if last in "013678" else opened  # 영 일 삼 육 칠 팔
    return unknown
