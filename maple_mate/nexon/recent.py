"""잠깐만 기억하는 답 — 방금 값이 없다고 했거나 실패한 것을 곧바로 다시 묻지 않는다."""

from __future__ import annotations

import time
from collections.abc import Hashable

_KEPT = 1000  # 넘으면 기한이 지난 것을 지운다


class Recent[T]:
    def __init__(self) -> None:
        self._kept: dict[Hashable, tuple[float, T]] = {}

    def put(self, key: Hashable, value: T, seconds: float) -> None:
        now = time.monotonic()
        if len(self._kept) >= _KEPT:
            self._kept = {k: v for k, v in self._kept.items() if v[0] > now}
        self._kept[key] = now + seconds, value

    def get(self, key: Hashable) -> T | None:
        until, value = self._kept.get(key, (0.0, None))
        return value if time.monotonic() < until else None

    def clear(self) -> None:
        self._kept.clear()
