"""캐릭터 동작 GIF (ADR-0030) — 넥슨 캐릭터 이미지의 동작 프레임을 받아 움직이는 GIF 로 묶는다.

`character/basic` 의 `character_image` 주소에 `action=A02.N` 을 붙이면 걷기 동작의 N번째 프레임이
온다(실호출 확인: 걷기 A02 = 4프레임, 서기 A00 = 3프레임, 없는 프레임은 0번 프레임으로 돌아온다.
이미지는 300×300 투명 PNG, 크기·좌표 파라미터는 무시된다). 프레임을 받아 캐릭터 영역만 잘라 GIF 로 만든다.

꾸밈 요소라 실패는 조용히 None — 호출자는 그림 없이 그대로 보낸다. 완성 GIF 만 상한 있는 캐시에 둔다
(주소가 외형마다 달라 프레임 원본까지 영구 캐시하면 끝없이 늘어난다).
"""

from __future__ import annotations

import asyncio
import io
import logging
from collections import OrderedDict
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from PIL import Image

from ..nexon.client import NexonClient
from ..nexon.errors import NexonAPIError

log = logging.getLogger(__name__)

ACTION = "A02"  # 걷기
FRAME_COUNT = 4
FRAME_MS = 180  # 인게임 걷기 프레임 간격
GIF_FILENAME = "character.gif"

_SCALE = 2  # 도트 그림이라 정수배·최근접 확대(임베드 썸네일에서 뭉개지지 않게)
_PADDING = 4
_TIMEOUT = 4.0  # 그림 때문에 조회 응답이 늦어지지 않게 하는 전체 시한(초)
_CACHE_MAX = 256
_cache: OrderedDict[str, bytes] = OrderedDict()  # 캐릭터 이미지 주소 → GIF


def _with_query(image_url: str, **overrides: str) -> str:
    """캐릭터 이미지 주소의 일부 쿼리만 바꾼다. 나머지 쿼리는 유지한다."""
    parts = urlsplit(image_url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in overrides]
    return urlunsplit(parts._replace(query=urlencode([*query, *overrides.items()])))


def frame_urls(image_url: str) -> list[str]:
    """캐릭터 이미지 주소 → 동작 프레임 주소들. 기존 쿼리(무기 모션 등)는 유지한다."""
    return [_with_query(image_url, action=f"{ACTION}.{i}") for i in range(FRAME_COUNT)]


def pose_url(image_url: str, action: str, emotion: str) -> str:
    """동작·표정을 지정한 정지 이미지 주소. 무기는 뺀다(W04) — 이펙트가 화면을 덮는다."""
    return _with_query(image_url, action=action, emotion=emotion, wmotion="W04")


def compose_gif(frames: list[bytes]) -> bytes:
    """프레임 PNG 들 → 투명 배경 GIF(순수). 전 프레임 공통 영역으로 잘라 캐릭터가 흔들리지 않게 한다."""
    images = [Image.open(io.BytesIO(f)).convert("RGBA") for f in frames]
    boxes = [box for box in (im.getbbox() for im in images) if box is not None]
    if not boxes:
        raise ValueError("빈 캐릭터 이미지")
    width, height = images[0].size
    box = (
        max(0, min(b[0] for b in boxes) - _PADDING),
        max(0, min(b[1] for b in boxes) - _PADDING),
        min(width, max(b[2] for b in boxes) + _PADDING),
        min(height, max(b[3] for b in boxes) + _PADDING),
    )
    paletted = []
    for image in images:
        cut = image.crop(box)
        cut = cut.resize((cut.width * _SCALE, cut.height * _SCALE), Image.NEAREST)
        # GIF 투명은 1비트 — 알파 절반에서 자르고 255번 인덱스를 투명으로 쓴다.
        frame = cut.convert("RGB").quantize(colors=255, method=Image.Quantize.MEDIANCUT)
        frame.paste(
            255, mask=cut.getchannel("A").point(lambda a: 255 if a < 128 else 0)
        )
        paletted.append(frame)
    out = io.BytesIO()
    paletted[0].save(
        out,
        format="GIF",
        save_all=True,
        append_images=paletted[1:],
        duration=FRAME_MS,
        loop=0,
        transparency=255,
        disposal=2,  # 프레임마다 지우고 다시 그림 — 투명 배경에 잔상이 남지 않게
    )
    return out.getvalue()


async def _build(nexon: NexonClient, image_url: str) -> bytes:
    frames = await asyncio.gather(
        *(
            nexon.fetch_image(url, cache=False, max_retry=0)
            for url in frame_urls(image_url)
        )
    )
    return await asyncio.to_thread(compose_gif, list(frames))


async def character_gif(nexon: NexonClient, image_url: str | None) -> bytes | None:
    """캐릭터 걷기 GIF. 주소가 없거나 받지 못하면 None(호출자는 그림 없이 진행)."""
    if not image_url:
        return None
    cached = _cache.get(image_url)
    if cached is not None:
        _cache.move_to_end(image_url)
        return cached
    try:
        gif = await asyncio.wait_for(_build(nexon, image_url), _TIMEOUT)
    except (NexonAPIError, TimeoutError) as exc:  # 못 받음·시한 초과 — 흔한 생략
        log.debug("캐릭터 동작 GIF 생략: %s", exc)
        return None
    except Exception:
        # 깨진 이미지 등 예상 밖 오류(Pillow 는 SyntaxError·EOFError 도 던진다)도 조회를 막으면 안 된다.
        log.warning("캐릭터 동작 GIF 합성 실패 — 그림 없이 진행", exc_info=True)
        return None
    _cache[image_url] = gif
    if len(_cache) > _CACHE_MAX:
        _cache.popitem(last=False)
    return gif


async def walk_frames(
    nexon: NexonClient, image_url: str | None, emotion: str
) -> list[bytes]:
    """표정을 지정한 걷기 프레임 PNG 들(300×300 투명). 하나라도 받지 못하면 빈 목록."""
    if not image_url:
        return []
    frames = await asyncio.gather(
        *(
            pose_image(nexon, image_url, f"{ACTION}.{i}", emotion)
            for i in range(FRAME_COUNT)
        )
    )
    return [] if None in frames else frames


async def pose_image(
    nexon: NexonClient, image_url: str | None, action: str, emotion: str
) -> bytes | None:
    """동작·표정을 지정한 정지 이미지 PNG(300×300 투명). 받지 못하면 None."""
    if not image_url:
        return None
    try:
        return await asyncio.wait_for(
            nexon.fetch_image(
                pose_url(image_url, action, emotion), cache=False, max_retry=1
            ),
            _TIMEOUT,
        )
    except (NexonAPIError, TimeoutError) as exc:
        log.debug("캐릭터 자세 이미지 생략: %s", exc)
        return None
