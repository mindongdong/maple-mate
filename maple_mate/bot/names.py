"""메시지·임베드 글에 넣는 이름의 안전 처리와 조사 (#143).

닉네임·서버 별명은 유저가 정한 글이라 그대로 넣으면 꾸밈·멘션·링크로 풀린다. 글로 만드는 순간에만
쓴다 — 버튼·선택 메뉴·자동완성·그림은 마크다운을 풀지 않아 역슬래시가 그대로 보인다.
"""

from __future__ import annotations

import re

import discord

# 공백이 아닌 제어 문자와 글 방향을 바꾸는 문자
_HIDDEN = re.compile(
    r"[\x00-\x08\x0e-\x1b\x7f-\x84\x86-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]"
)
# 꾸밈·멘션·링크를 여는 기호. discord 의 escape_markdown 은 `<` 와 둘째 링크부터를 남겨 직접 막는다.
_MARKUP = re.compile(r"[\\*_~`|<\[]|://|^[#>-]")


def safe_name(name: str) -> str:
    """이름을 화면에 같은 글자로 보이면서 꾸밈·멘션·링크가 되지 않는 한 줄 글로."""
    line = " ".join(_HIDDEN.sub("", name).split())
    return _MARKUP.sub(r"\\\g<0>", discord.utils.escape_mentions(line))


def with_topic(name: str) -> str:
    """`safe_name` 에 `은`·`는` 을 붙인다. 한글과 숫자만 소리로 고르고, 그 밖은 `은(는)`."""
    last = name[-1:]
    if "가" <= last <= "힣":
        particle = "은" if (ord(last) - ord("가")) % 28 else "는"
    elif last and last in "0123456789":
        particle = "은" if last in "013678" else "는"  # 영 일 삼 육 칠 팔
    else:
        particle = "은(는)"
    return f"{safe_name(name)}{particle}"
