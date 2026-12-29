"""서버별이던 옛 테이블을 다루는 곳은 `registration/legacy.py` 하나다 (#105)."""

from __future__ import annotations

import re
from pathlib import Path

_PACKAGE = Path(__file__).resolve().parents[1] / "maple_mate"
_OLD_MODELS = re.compile(
    r"\b(Registration|Character|ExpSnapshot|SchedulerSubscription"
    r"|NotificationSubscription)\b"
)


def test_only_the_legacy_module_uses_the_old_tables():
    users = {
        path.relative_to(_PACKAGE).as_posix()
        for path in _PACKAGE.rglob("*.py")
        if path.name != "models.py"
        and any(
            _OLD_MODELS.search(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith(("#", '"""'))
        )
    }
    assert users == {"registration/legacy.py"}
