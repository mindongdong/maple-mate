"""버튼 한 줄이 휴대폰에서 잘리지 않는 폭인지 세는 식 (#404).

안드로이드 디스코드의 그림 한 장에서 잰 값이다(화면 폭 360dp). 줄이 쓸 수 있는 292dp 에서 한글 두 글자만큼 뺐다.
실제 기기에서 다시 재면(`docs/qa-checklist.md`) 여기의 숫자를 고친다. `tests/conftest.py` 가 모든 테스트에서 본다.
"""

from __future__ import annotations

from collections.abc import Iterable

import discord

from maple_mate.bot import texts

LIMIT = 270.0
_HANGUL, _OTHER, _SPACE = 10.5, 7.0, 3.0
_PADDING, _GAP = 20.0, 10.0  # 버튼 안쪽 여백(좌우 합), 버튼 사이
_PICTURE = (
    22.0  # 이모지나, 디스코드가 링크 버튼의 끝에 붙이는 화살표. 재지 않은 어림이다
)
_ROWS = 2


def _letter(char: str) -> float:
    if char == " ":
        return _SPACE
    return _HANGUL if "가" <= char <= "힣" else _OTHER


def row_width(labels: Iterable[str], pictures: int = 0) -> float:
    """버튼의 글자들이 이 차례로 한 줄에 설 때의 폭(dp). pictures = 그림이 붙은 버튼의 수."""
    buttons = [sum(map(_letter, label)) + _PADDING for label in labels]
    return sum(buttons) + _GAP * (len(buttons) - 1) + _PICTURE * pictures


def problems(view: discord.ui.View) -> list[str]:
    """폭이 넘는 줄과, 두 줄을 넘는 버튼. 메뉴 줄은 보지 않고 `다시 시도` 만 있는 줄은 세지 않는다."""
    found, rows = [], 0
    for row in view.to_components():
        buttons = [part for part in row["components"] if part["type"] == 2]
        if not buttons:
            continue
        labels = [button.get("label") or "" for button in buttons]
        pictures = sum("url" in button or "emoji" in button for button in buttons)
        if (width := row_width(labels, pictures)) > LIMIT:
            found.append(f"{width:g}dp {labels}")
        rows += labels != [texts.RETRY]
    if rows > _ROWS:
        found.append(f"버튼 {rows}줄")
    return found
