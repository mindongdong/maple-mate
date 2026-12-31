"""캐릭터 동작 그림 (ADR-0030) — 넥슨 캐릭터 이미지의 자세와 걷기 프레임을 받는다.

`character/basic` 의 `character_image` 주소에 `action=A02.N` 을 붙이면 걷기 동작의 N번째 프레임이
온다(실호출 확인: 걷기 A02 = 4프레임, 서기 A00 = 3프레임, 없는 프레임은 0번 프레임으로 돌아온다.
이미지는 300×300 투명 PNG, 크기·좌표 파라미터는 무시된다).

꾸밈 요소라 실패는 조용히 None — 호출자는 그림 없이 그대로 보낸다. 주소가 외형마다 달라 캐시하면 끝없이
늘어나므로 저장하지 않는다.
"""

from __future__ import annotations

import asyncio
import logging
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from ..nexon.client import NexonClient
from ..nexon.errors import NexonAPIError

log = logging.getLogger(__name__)

ACTION = "A02"  # 걷기
FRAME_COUNT = 4
FRAME_MS = 180  # 인게임 걷기 프레임 간격

_TIMEOUT = 4.0  # 그림 때문에 조회 응답이 늦어지지 않게 하는 전체 시한(초)


def _with_query(image_url: str, **overrides: str) -> str:
    """캐릭터 이미지 주소의 일부 쿼리만 바꾼다. 나머지 쿼리는 유지한다."""
    parts = urlsplit(image_url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k not in overrides]
    return urlunsplit(parts._replace(query=urlencode([*query, *overrides.items()])))


def pose_url(image_url: str, action: str, emotion: str) -> str:
    """동작·표정을 지정한 정지 이미지 주소. 무기는 뺀다(W04) — 이펙트가 화면을 덮는다."""
    return _with_query(image_url, action=action, emotion=emotion, wmotion="W04")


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
    if not image_url or not isinstance(image_url, str):
        return None
    try:
        return await asyncio.wait_for(
            nexon.fetch_image(
                pose_url(image_url, action, emotion), cache=False, max_retry=1
            ),
            _TIMEOUT,
        )
    except (NexonAPIError, TimeoutError, ValueError) as exc:  # 깨진 주소는 ValueError
        log.debug("캐릭터 자세 이미지 생략: %s", exc)
        return None
