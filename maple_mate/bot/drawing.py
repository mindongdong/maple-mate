"""카드 그리기의 줄 — 몇 장씩만 함께 그린다.

그림은 스레드에서 그려 봇을 멈추지 않지만 CPU 는 나눠 쓴다. 운영은 작은 컨테이너라 한꺼번에 많이 그리면 모두 늦는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from functools import partial

from .cooldowns import TooSoon

AT_ONCE = 3
LINE_MAX = (
    40  # 그리는 중인 것과 기다리는 것. 한 장이 0.1~0.3초라 줄 끝도 몇 초 안에 온다
)
_COME_BACK = 5.0  # 줄이 길 때 다시 누르라고 할 때까지(초)

_pool = ThreadPoolExecutor(AT_ONCE, thread_name_prefix="draw")
_line = 0
_patient: ContextVar[bool] = ContextVar("patient", default=False)


@contextmanager
def patient() -> Iterator[None]:
    """소식과 알림처럼 다시 누를 사람이 없는 그림. 이 안에서는 줄이 길어도 차례를 기다린다."""
    token = _patient.set(True)
    try:
        yield
    finally:
        _patient.reset(token)


async def draw[T](render: Callable[..., T], *args, **kwargs) -> T:
    """스레드에서 그린다. 줄이 길면 그리지 않고 TooSoon."""
    global _line
    if _line >= LINE_MAX and not _patient.get():
        raise TooSoon(_COME_BACK)
    _line += 1
    try:
        call = partial(render, *args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(_pool, call)
    finally:
        _line -= 1
