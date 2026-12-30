"""QA 순회표(`docs/qa-checklist.md`)의 예외 표가 `PRODUCT.md` 를 빠짐없이 담는지 (#151)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _rows(text: str, title: str) -> list[list[str]]:
    """`#… 제목` 바로 밑 첫 표의 줄들. 머리 두 줄은 뺀다."""
    [after] = re.findall(rf"^#+ {title}\n(.*?)(?=^#|\Z)", text, re.M | re.S)
    lines = [line for line in after.splitlines() if line.startswith("|")]
    return [line.strip("| ").split(" | ") for line in lines[2:]]


def test_every_exception_has_a_row():
    product = (ROOT / "PRODUCT.md").read_text(encoding="utf-8")
    checklist = (ROOT / "docs/qa-checklist.md").read_text(encoding="utf-8")
    expected = [
        row[0]
        for title in ("예외 상황", "스케줄러의 예외")
        for row in _rows(product, title)
    ]
    rows = _rows(checklist, "예외")
    assert len(expected) == 24
    assert [row[0] for row in rows] == expected
    for situation, *_, automatic in rows:
        files = re.findall(r"tests/[\w/]+\.py", automatic)
        assert files, situation
        assert all((ROOT / file).exists() for file in files), situation
