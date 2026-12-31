"""시간 제한. 고침이 빠졌을 때 테스트가 멈춰 있지 않고 실패하게 한다."""

from __future__ import annotations

import signal
from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def within(seconds: float) -> Iterator[None]:
    """안의 코드가 이보다 오래 걸리면 그 자리에서 멈추고 실패한다. 정규식 하나가 도는 중에도 멈춘다."""

    def stop(*_) -> None:
        raise AssertionError(f"{seconds}초를 넘었다")

    before = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)
