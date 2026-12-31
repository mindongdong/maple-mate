"""카드 그리기의 동시 수와 줄 (`bot/drawing.py`)."""

from __future__ import annotations

import asyncio
import threading

import pytest

from maple_mate.bot import drawing
from maple_mate.bot.cooldowns import TooSoon


@pytest.fixture
def slow():
    """놓아줄 때까지 끝나지 않는 그림. most = 함께 그린 가장 큰 수."""

    class Slow:
        def __init__(self) -> None:
            self.go, self.lock = threading.Event(), threading.Lock()
            self.now = self.most = 0

        def __call__(self, value: int) -> int:
            with self.lock:
                self.now += 1
                self.most = max(self.most, self.now)
            self.go.wait(5)
            with self.lock:
                self.now -= 1
            return value

    slow = Slow()
    yield slow
    slow.go.set()


async def test_only_a_few_cards_are_drawn_at_once(slow):
    cards = [asyncio.create_task(drawing.draw(slow, i)) for i in range(10)]
    await asyncio.sleep(0.1)
    slow.go.set()
    assert await asyncio.gather(*cards) == list(range(10))
    assert slow.most == drawing.AT_ONCE


async def test_a_long_line_asks_to_come_back(slow, monkeypatch):
    monkeypatch.setattr(drawing, "LINE_MAX", 5)
    cards = [asyncio.create_task(drawing.draw(slow, i)) for i in range(5)]
    await asyncio.sleep(0)
    with pytest.raises(TooSoon) as held:
        await drawing.draw(slow, 9)
    assert held.value.retry_after > 0
    with drawing.patient():
        news = asyncio.create_task(drawing.draw(slow, 7))  # 소식은 기다린다
    await asyncio.sleep(0)
    slow.go.set()
    assert await news == 7
    await asyncio.gather(*cards)
    assert await drawing.draw(slow, 9) == 9


async def test_a_given_up_or_failed_card_leaves_the_line(slow, monkeypatch):
    monkeypatch.setattr(drawing, "LINE_MAX", 1)
    with pytest.raises(TimeoutError):
        await asyncio.wait_for(drawing.draw(slow, 1), 0.01)
    slow.go.set()

    def broken() -> None:
        raise ValueError

    for _ in range(2):
        with pytest.raises(ValueError):
            await drawing.draw(broken)
