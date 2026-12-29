"""공개 레포에 올릴 글의 확인 (#161) — `docs/cs-privacy.md` 의 "올리기 전 확인".

찾은 값은 돌려주지 않는다. 무엇이 있었는지의 이름만 준다.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from maple_mate.cs.table import KEY, clean

_FOUND = {
    "긴 숫자(디스코드 ID)": re.compile(r"\d{15,}"),
    "멘션": re.compile(r"<[@#]"),
    "메시지 링크": re.compile(r"discord(app)?\.com/channels", re.I),
    "키 모양": KEY,
    "이메일": re.compile(r"[\w.+-]+@[\w-]+\.\w"),
    "전화번호": re.compile(r"(?<!\d)01\d[-. ]?\d{3,4}[-. ]?\d{4}(?!\d)"),
}


def problems(text: str, names: Iterable[str] = ()) -> list[str]:
    """올리면 안 되는 것의 이름. names = 비공개 이슈에 나온 이름들. 비어 있으면 올려도 된다."""
    text = unicodedata.normalize("NFKC", clean(text)).casefold()
    found = [name for name, pattern in _FOUND.items() if pattern.search(text)]
    plain = (unicodedata.normalize("NFKC", clean(name)).casefold() for name in names)
    if any(name.strip() and name.strip() in text for name in plain):
        found.append("문의에 나온 이름")
    return found
