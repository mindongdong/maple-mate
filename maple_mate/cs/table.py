"""문의의 표 (#161) — 비공개 이슈의 라벨과 본문의 모양, 종류마다 고를 수 있는 답.

봇과 `ops/cs.py` 가 함께 쓴다. `ops/` 는 패키지 없이 돌아 이 파일은 표준 라이브러리만 쓴다.
"""

from __future__ import annotations

import re
import unicodedata

CS = "cs"
# 상태. 접수(분류 전) → 답 대기 → 답함이나 전달 실패
NEW, WAITING, DONE, FAILED = "접수", "답 대기", "답함", "전달 실패"
STATES = (NEW, WAITING, DONE, FAILED)
ANSWER = "답:"  # `답:compare` 처럼 라벨에 답 이름을 적는다
MAX_ANSWERS = 3
LATER = "later"  # 운영자가 직접 볼 문의

# 종류 → 고를 수 있는 답. 답의 문구는 `bot/texts.py` 의 CS_ANSWERS 에 있다
KINDS = {
    "사용법": ("start", "compare", "scheduler", "plan", "news", LATER),
    "계정·개인정보": ("key", "delete"),
    "버그": ("bug", "more"),
    "제안": ("idea",),
    "그 밖": (LATER,),
}
# 답 → 근거가 되는 사이트의 절 (제목, 문서, id)
LINKS = {
    "start": ("시작하기 버튼", "getting-started", "start"),
    "compare": ("비교하기", "getting-started", "compare"),
    "scheduler": ("혼자 쓰기", "getting-started", "scheduler"),
    "plan": ("서버에서", "commands", "server"),
    "news": ("소식", "getting-started", "news"),
    "key": ("API 키 보관", "privacy", "key"),
    "delete": ("지우는 방법", "privacy", "delete"),
}

# 넥슨 키와 웹후크 주소, 그 밖에 숫자가 섞인 긴 영문(봇 토큰, GitHub 토큰, JWT)
KEY = re.compile(
    r"(?:live|test)_[0-9a-z]{8,}|\S*/api/webhooks/\S+"
    r"|(?=[a-z_.-]*\d)[a-z0-9_.-]{40,}",
    re.I | re.A,
)
REMOVED = "[지운 키]"

# 첫 줄에만 있다. 유저의 글은 넉 칸 들여 쓰므로 이 줄을 흉내 낼 수 없다
_OWNER = re.compile(r"<!-- cs:user:([0-9]{15,20}) -->\r?\n\r?\n")


def clean(text: str) -> str:
    """보이지 않는 글자(글 방향, 폭 없는 칸, 태그 문자)를 뺀다."""
    return "".join(
        char
        for char in text
        if char == "\n" or unicodedata.category(char) not in ("Cc", "Cf")
    )


def write_body(user_id: int, text: str) -> str:
    """이슈 본문. 글은 코드 칸에 두어 멘션, 이슈 링크, 그림으로 풀리지 않는다."""
    lines = "\n".join(f"    {line}" for line in text.splitlines())
    return f"<!-- cs:user:{user_id} -->\n\n{lines}"


def owner_of(body: str | None) -> int | None:
    """문의한 사람의 디스코드 ID."""
    found = _OWNER.match(body or "")
    return int(found[1]) if found else None


def text_of(body: str | None) -> str:
    """디스코드 ID 를 뺀 유저의 글."""
    lines = _OWNER.sub("", body or "", count=1).splitlines()
    return "\n".join(line.removeprefix("    ") for line in lines)
