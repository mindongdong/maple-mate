"""QA 순회표(`docs/qa-checklist.md`)가 `PRODUCT.md` 의 예외를 빠짐없이 담고, 가리키는 줄과 테스트가 있는지 (#151, #364)."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKLIST = (ROOT / "docs/qa-checklist.md").read_text(encoding="utf-8")
WALK = (
    "먼저, 5분",
    "새로 만든 빈 서버",
    "소유자의 서버",
    "내 계정 전체에 영향이 가는 것",
    "하루 뒤와 월요일",
)


def _rows(text: str, title: str) -> list[list[str]]:
    """`#… 제목` 바로 밑 첫 표의 줄들. 머리 두 줄은 뺀다."""
    [after] = re.findall(rf"^#+ {title}\n(.*?)(?=^#|\Z)", text, re.M | re.S)
    lines = [line for line in after.splitlines() if line.startswith("|")]
    return [line.strip("| ").split(" | ") for line in lines[2:]]


def test_every_exception_has_a_row():
    product = (ROOT / "PRODUCT.md").read_text(encoding="utf-8")
    expected = [
        row[0]
        for title in ("예외 상황", "스케줄러의 예외")
        for row in _rows(product, title)
    ]
    rows = _rows(CHECKLIST, "예외")
    assert len(expected) == 32
    assert [row[0] for row in rows] == expected
    walked = {row[0].strip("*") for title in WALK for row in _rows(CHECKLIST, title)}
    for situation, by_hand, automatic in rows:
        assert _tests(automatic), situation
        for numbers in re.findall(r"([\d·]+)번(?!보다)", by_hand):
            assert {*numbers.split("·")} <= walked, situation


def _tests(cell: str) -> list[str]:
    """칸에 적은 테스트 파일들. 없는 파일을 적었으면 실패한다."""
    files = re.findall(r"tests/[\w/]+\.py", cell)
    assert all((ROOT / file).exists() for file in files), cell
    return files


def test_every_step_has_a_number_and_what_to_do_when_wrong():
    """굵은 줄은 바로 되돌리는 줄이고, 먼저 보는 5분은 모두 굵다."""
    steps = [row for title in WALK for row in _rows(CHECKLIST, title)]
    numbers = [int(row[0].strip("*")) for row in steps]
    assert numbers == [*range(1, len(steps) + 1)]
    assert all(len(row) == 4 and all(row) for row in steps)
    bold = {row[0] for row in steps if row[0].startswith("**")}
    assert bold == {row[0] for row in steps if row[3] == "**바로 되돌린다**"}
    assert {row[0] for row in _rows(CHECKLIST, WALK[0])} < bold


def test_no_number_is_used_twice():
    """절마다 따로 더해도 번호 하나가 한 줄만 가리킨다."""
    numbers = [int(n) for n in re.findall(r"^\| \**(\d+)\** \|", CHECKLIST, re.M)]
    assert sorted(numbers) == [*range(1, len(numbers) + 1)]


def test_what_is_not_done_in_production_is_seen_elsewhere():
    """대신 보는 테스트가 없으면 보지 못한다고 적는다."""
    rows = _rows(CHECKLIST, "운영에서 하지 않는 것")
    assert rows
    for step, _, instead in rows:
        assert _tests(instead) or "보지 못함" in instead, step
