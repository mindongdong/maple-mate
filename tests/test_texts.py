"""안내 문구 (#123) — 유저가 읽는 문장은 `bot/texts.py` 한 곳에 있고 DESIGN.md 의 말투를 따른다."""

from __future__ import annotations

import ast
import re
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[1] / "maple_mate"
_TEXTS = "bot/texts.py"

_POLITE = re.compile(r"[가-힣]*(?:요|죠|니다)(?![가-힣])")
_NOUNS = ("필요", "중요", "주요", "개요")
_BANNED = ("숙제", "분발", "조심하세요")


def _strings(source: str) -> list[str]:
    """유저에게 갈 수 있는 글자열. 설명 주석, 로그, 출력, 예외는 뺀다. f-string 의 값은 `{}` 로 둔다."""
    found: list[str] = []

    def visit(node: ast.AST) -> None:
        match node:
            case ast.Expr(value=ast.Constant()) | ast.Raise():
                return
            case ast.Call(func=ast.Name(id="print")):
                return
            case ast.Call(func=ast.Attribute(value=ast.Name(id="log"))):
                return
            case ast.JoinedStr(values=values):
                found.append(
                    "".join(
                        v.value if isinstance(v, ast.Constant) else "{}" for v in values
                    )
                )
                for value in values:  # {} 안에 든 글자열
                    if isinstance(value, ast.FormattedValue):
                        visit(value.value)
                return
            case ast.Constant(value=str() as text):
                found.append(text)
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(ast.parse(source))
    return found


def _is_sentence(text: str) -> bool:
    polite = any(not word.endswith(_NOUNS) for word in _POLITE.findall(text))
    return polite or any(word in text for word in _BANNED)


def _sentences(source: str) -> list[str]:
    return [text for text in _strings(source) if _is_sentence(text)]


# ── 흩어진 문장 ─────────────────────────────────────────────────────────────

# 없애거나 새로 만들 화면에 남은 문장의 상한과, 그 화면을 바꾸는 이슈. 줄이기만 하고 늘리지 않는다.
_REGISTRATION = "#106 #107 #108 #111"
_SETTINGS = "#110 #111 #122"
_SCHEDULER = "#181 #182 #183"
_OLD_COMMANDS = "#124"
_LEGACY = {
    "registration/commands.py": (40, _REGISTRATION),
    "registration/realm.py": (4, _REGISTRATION),
    "registration/service.py": (14, _REGISTRATION),
    "guide/commands.py": (3, _SETTINGS),
    "news/commands.py": (19, _SETTINGS),
    "notification/commands.py": (11, _SETTINGS),
    "notification/toggle.py": (3, _SETTINGS),
    "panel/commands.py": (5, _SETTINGS),
    "bot/scheduler_card.py": (4, _SCHEDULER),
    "scheduler/commands.py": (12, _SCHEDULER),
    "scheduler/service.py": (3, _SCHEDULER),
    "bitik/commands.py": (19, _OLD_COMMANDS),
    "bot/comparison.py": (5, _OLD_COMMANDS),
    "bot/comparison_tabs.py": (8, _OLD_COMMANDS),
    "bot/embeds.py": (1, _OLD_COMMANDS),
    "bot/leaderboard_image.py": (1, _OLD_COMMANDS),
    "bot/scope.py": (1, _OLD_COMMANDS),
    "character/commands.py": (8, _OLD_COMMANDS),
    "history/commands.py": (11, _OLD_COMMANDS),
    "history/potential_commands.py": (9, _OLD_COMMANDS),
    "leaderboard/broadcast.py": (1, _OLD_COMMANDS),
    "leaderboard/commands.py": (7, _OLD_COMMANDS),
    "mychar/commands.py": (7, _OLD_COMMANDS),
    "union/commands.py": (3, _OLD_COMMANDS),
}


def _scattered() -> dict[str, list[str]]:
    """`texts.py` 밖의 문장. 파일 → 문장들."""
    found = {}
    for path in _PACKAGE.rglob("*.py"):
        name = path.relative_to(_PACKAGE).as_posix()
        if name != _TEXTS and not name.startswith("alembic/"):
            found[name] = _sentences(path.read_text(encoding="utf-8"))
    return {name: sentences for name, sentences in found.items() if sentences}


def test_checker_finds_sentences_only():
    source = '''
"""모듈 설명이에요."""
log.warning("보내지 못했어요")
print("끝났어요")
A = "등록했어요"
B = f"{name} 님은 {'아직이에요' if new else '친구'} {count}개"
C = ("이어서 " "썼어요 ⏳")
D = "남은 숙제"
E = ("키가 필요", "중요", "주요 능력치", "개요", "월요일", "N개 남음")
def f():
    """함수 설명이에요."""
    raise ValueError("틀렸어요")
'''
    assert _sentences(source) == [
        "등록했어요",
        "아직이에요",
        "이어서 썼어요 ⏳",
        "남은 숙제",
    ]


def test_new_sentences_go_to_texts():
    over = {
        name: sentences
        for name, sentences in _scattered().items()
        if len(sentences) > _LEGACY.get(name, (0, ""))[0]
    }
    assert not over, f"문장은 maple_mate/{_TEXTS} 에 둔다: {over}"


def test_legacy_table_has_no_finished_files():
    finished = _LEGACY.keys() - _scattered().keys()
    assert not finished, f"문장이 없는 파일은 표에서 지운다: {finished}"


# ── 말투 ────────────────────────────────────────────────────────────────────


def test_texts_follow_the_tone_rules():
    texts = _strings((_PACKAGE / _TEXTS).read_text(encoding="utf-8"))
    assert texts
    for text in texts:
        assert not re.search(r"니다(?![가-힣])", text), text
        assert not any(word in text for word in _BANNED), text
        assert not re.search(r"\S주세요", text), text  # '해 주세요'로 띄어 쓴다
        assert not re.search(r"\.\s*(\n|$)", text), text  # 마지막 문장의 마침표
