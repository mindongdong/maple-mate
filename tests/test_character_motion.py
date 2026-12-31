"""캐릭터 동작 그림 단위테스트 (ADR-0030) — 걷기 프레임 주소, 실패 시 생략."""

from __future__ import annotations

import pytest

from maple_mate.character import motion
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import ErrorClass, NexonAPIError

_URL = "https://open.api.nexon.com/static/maplestory/character/look/TOKEN?wmotion=W01"


class _Nexon:
    def __init__(self, *, broken: str | None = None) -> None:
        self.calls: list[tuple[str, bool]] = []
        self._broken = broken

    async def fetch_image(self, url, *, cache=True, max_retry=None):
        self.calls.append((url, cache))
        if self._broken and self._broken in url:
            raise NexonAPIError("IMAGE_FETCH", "down", error_class=ErrorClass.TIMEOUT)
        return url.encode()


async def test_walk_frames_ask_for_each_step_without_the_weapon():
    nexon = _Nexon()
    frames = await motion.walk_frames(nexon, _URL, "E09")
    assert len(frames) == motion.FRAME_COUNT
    for i, (url, cache) in enumerate(nexon.calls):
        assert f"action=A02.{i}&emotion=E09&wmotion=W04" in url
        assert cache is False  # 주소가 외형마다 달라 캐시하면 끝없이 늘어난다


async def test_missing_pictures_are_skipped_quietly():
    assert await motion.walk_frames(_Nexon(), None, "E09") == []
    assert await motion.pose_image(_Nexon(), None, "A00", "E02") is None
    # 한 프레임이라도 못 받으면 걷지 않는다
    assert await motion.walk_frames(_Nexon(broken="A02.2"), _URL, "E09") == []


@pytest.mark.parametrize("url", ["https://[", "https://[::x]/a", 3, ["a"], "없음"])
async def test_a_broken_address_is_only_a_missing_picture(url):
    """한 사람의 깨진 주소가 여럿이 나오는 카드를 막지 않는다."""
    async with NexonClient("app_key", max_retry=0) as nexon:
        assert await motion.pose_image(nexon, url, "A00", "E02") is None
        assert await motion.walk_frames(nexon, url, "E09") == []
        with pytest.raises(NexonAPIError):
            await nexon.fetch_image(url)
