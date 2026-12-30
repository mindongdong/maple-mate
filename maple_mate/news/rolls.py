"""레전드리가 유니크에서 몇 번 만인지 세기 (순수, #306).

이력에는 아이템의 고유 번호가 없다. 돌리기 전 옵션이 앞 기록에서 이어지는지를 보며 거꾸로 간다. 이름이 같은 다른
장비가 섞였거나 기록이 빠졌으면 이어지지 않고, 그때는 세지 않는다. 틀린 횟수보다 횟수 없는 소식이 낫다.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import takewhile

from ..history.potential_service import CubeRecord, ResetRecord, _from_grade, _kind_of
from .enhance import Rolls, _time

Row = CubeRecord | ResetRecord
Lines = tuple[tuple[str, str], ...]


def _top(lines: Lines) -> str | None:
    return _from_grade(tuple(grade for grade, _ in lines))


def links(row: Row, later: Row) -> bool:
    """row 바로 뒤에 later 를 돌렸을 수 있는지. 새 옵션을 골랐든 옛 옵션을 그대로 뒀든 이어진다."""
    if (row.item_part, row.item_level) != (later.item_part, later.item_level):
        return False
    return _readable(later) and later.before_lines in (
        row.before_lines,
        row.after_lines,
    )


def _readable(row: Row) -> bool:
    """돌리기 전 옵션의 글이 다 있는지. 없으면 앞 기록과 이어지는지 알 수 없다."""
    return bool(row.before_lines) and all(text for _, text in row.before_lines)


def count(last: Row, rows: Sequence[Row]) -> Rolls | None:
    """last = 유니크에서 레전드리로 오른 기록, rows = 그 계정의 큐브와 재설정 기록. 셀 수 없으면 None."""
    at, kind = _time(last.date_create), _kind_of(last)
    timed = [
        (_time(row.date_create), row)
        for row in dict.fromkeys(rows)  # 같은 기록이 두 번 와도 한 번만 센다
        if row != last and row.target_item == last.target_item and _kind_of(row) == kind
    ]
    if not _readable(last) or None in (at, *(when for when, _ in timed)):
        return None
    # 레전드리가 된 뒤의 기록은 뺀다. 시각이 같으면 돌리기 전 등급으로 안다
    left = [
        (when, row)
        for when, row in timed
        if when < at or (when == at and _top(row.before_lines) != "레전드리")
    ]
    left.sort(key=lambda found: found[0], reverse=True)

    row, tries = last, 1
    while left:
        # 시각이 같은 기록의 순서는 알 수 없다. 옛 옵션을 그대로 둔 것이 더 나중이다
        when = left[0][0]
        group = [r for _, r in takewhile(lambda found: found[0] == when, left)]
        linked = [r for r in group if links(r, row)]
        if not linked:
            return None
        now = row.before_lines
        row = min(linked, key=lambda r: r.before_lines != now)
        change = _top(row.before_lines), _top(row.after_lines)
        if change == ("에픽", "유니크"):
            rest = (r for r in group if r is not row)
            if any(_top(r.before_lines) != "에픽" for r in rest):
                return None
            return Rolls(tries, started=True)
        if change != ("유니크", "유니크"):
            return None
        left.remove((when, row))
        tries += 1
    return Rolls(tries, started=False)
