"""캐릭터 동작 GIF 단위테스트 (ADR-0030) — 프레임 주소·GIF 합성·캐시·실패 시 생략."""

from __future__ import annotations

import io
from types import SimpleNamespace

import pytest
from PIL import Image

from maple_mate.character import commands as char_commands
from maple_mate.character import motion
from maple_mate.nexon.errors import ErrorClass, NexonAPIError
from maple_mate.registration.service import Target

_URL = "https://open.api.nexon.com/static/maplestory/character/look/TOKEN?wmotion=W01"


def _frame(shift: int) -> bytes:
    """300×300 투명 캔버스에 작은 캐릭터(사각형) — 프레임마다 위치가 조금 다르다."""
    image = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    for x in range(110 + shift, 150 + shift):
        for y in range(130, 200):
            image.putpixel((x, y), (200, 80, 40, 255))
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


class _Nexon:
    def __init__(self, *, error: bool = False) -> None:
        self.calls: list[tuple[str, bool, int | None]] = []
        self._error = error

    async def fetch_image(self, url, *, cache=True, max_retry=None):
        self.calls.append((url, cache, max_retry))
        if self._error:
            raise NexonAPIError(
                "IMAGE_FETCH", "down", http_status=None, error_class=ErrorClass.TIMEOUT
            )
        return _frame(int(url.rsplit(".", 1)[1]))


@pytest.fixture(autouse=True)
def empty_cache():
    motion._cache.clear()
    yield
    motion._cache.clear()


def test_frame_urls_keep_query_and_number_the_walk_frames():
    urls = motion.frame_urls(_URL)
    assert urls == [f"{_URL}&action=A02.{i}" for i in range(4)]
    # 이미 action 이 붙은 주소여도 걷기 프레임으로 바꾼다.
    assert motion.frame_urls(_URL + "&action=A00")[0] == f"{_URL}&action=A02.0"


def test_compose_gif_crops_to_character_and_animates():
    gif = Image.open(io.BytesIO(motion.compose_gif([_frame(i) for i in range(4)])))
    assert gif.format == "GIF" and gif.n_frames == 4
    assert gif.info["duration"] == motion.FRAME_MS and gif.info["loop"] == 0
    # 300×300 캔버스가 아니라 전 프레임 공통 영역(43+여백 × 70+여백)의 2배.
    assert gif.size == ((43 + 8) * 2, (70 + 8) * 2)
    rgba = gif.convert("RGBA")
    assert rgba.getpixel((0, 0))[3] == 0  # 배경은 투명
    assert rgba.getpixel((gif.width // 2, gif.height // 2))[3] == 255  # 캐릭터는 불투명


async def test_character_gif_fetches_frames_once_then_serves_from_cache():
    nexon = _Nexon()
    first = await motion.character_gif(nexon, _URL)
    second = await motion.character_gif(nexon, _URL)
    assert first is not None and first is second
    assert len(nexon.calls) == 4  # 두 번째는 넥슨 요청 없음
    # 프레임 원본은 영구 캐시에 넣지 않고, 꾸밈용이라 재시도도 하지 않는다.
    assert all(cache is False and retry == 0 for _, cache, retry in nexon.calls)


async def test_character_gif_is_skipped_quietly_on_failure_or_missing_url():
    assert await motion.character_gif(_Nexon(), None) is None
    failing = _Nexon(error=True)
    assert await motion.character_gif(failing, _URL) is None
    assert motion._cache == {}  # 실패는 캐시하지 않는다 — 다음 조회에서 다시 시도


async def test_broken_image_never_breaks_the_lookup(monkeypatch):
    """깨진 이미지가 와도 그림만 빠지고 조회는 이어진다.

    Pillow 는 깨진 PNG 에서 OSError 말고 SyntaxError("broken PNG file …") 도 던진다
    (청크 길이 필드가 어긋난 경우 등) — 꾸밈 요소라 어떤 예외든 삼킨다.
    """

    def broken(frames):
        raise SyntaxError("broken PNG file (chunk b'\\x00\\x00\\x00\\x00')")

    monkeypatch.setattr(motion, "compose_gif", broken)
    nexon = _Nexon()
    assert await motion.character_gif(nexon, _URL) is None
    assert len(nexon.calls) == 4  # 프레임은 받았고, 합성 단계에서 실패
    assert motion._cache == {}  # 실패는 캐시하지 않는다


async def test_cache_is_bounded(monkeypatch):
    monkeypatch.setattr(motion, "_CACHE_MAX", 2)
    nexon = _Nexon()
    for token in ("a", "b", "c"):
        await motion.character_gif(nexon, _URL.replace("TOKEN", token))
    assert len(motion._cache) == 2 and _URL.replace("TOKEN", "a") not in motion._cache


def _info(image_url):
    return SimpleNamespace(
        date="2026-12-17",
        combat_power="100",
        level=280,
        job="히어로",
        ability_grade=None,
        abilities=(),
        symbols=SimpleNamespace(counts=()),
        hexa_cores=(),
        hexa_stats=(),
        image_url=image_url,
        best_power=None,
    )


async def test_single_detail_attaches_gif_as_thumbnail():
    target = Target(guild_id=1, discord_user_id=7, nickname="도적동민", ocid="o")
    deps = SimpleNamespace(nexon=_Nexon())
    message = await char_commands.single_detail_message(deps, target, _info(_URL), "f")
    assert message.file.filename == motion.GIF_FILENAME
    assert message.embed.thumbnail.url == f"attachment://{motion.GIF_FILENAME}"

    plain = await char_commands.single_detail_message(deps, target, _info(None), "f")
    assert plain.file is None and plain.embed.thumbnail.url is None
