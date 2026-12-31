"""캐릭터 목록 그림 (ADR-0033) — 시작하기의 동의 화면, 내 설정과 스케줄러 설정의 캐릭터 칸이 쓴다."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass

from ..bot import drawing
from ..bot.character_card import (
    CharacterTile,
    render_character_list,
)
from ..character.motion import pose_image
from ..dependencies import Deps
from ..nexon.errors import NexonAPIError
from . import service
from .realm import is_challengers

log = logging.getLogger(__name__)


# ── 캐릭터 그림 (ADR-0033) ─────────────────────────────────────────────────

_STAND_POSE = ("A00", "E02")
_LOOK_TIMEOUT = 8.0  # 넥슨이 느려도 버튼은 나오게(초)


@dataclass(frozen=True)
class _Look:
    """넥슨에서 받은 지금 모습. 조회에 실패하면 전부 None."""

    level: int | None = None
    world: str | None = None
    image: bytes | None = None


async def _fetch_look(deps: Deps, ocid: str, pose: tuple[str, str]) -> _Look:
    """어떤 실패든 빈 _Look — 그림 때문에 버튼이 막히면 안 된다."""
    try:
        async with asyncio.timeout(_LOOK_TIMEOUT):
            basic = await deps.nexon.character_basic(ocid)
        image = await pose_image(deps.nexon, basic.get("character_image"), *pose)
    except (NexonAPIError, TimeoutError) as exc:
        log.debug("캐릭터 그림 생략 ocid=%s: %s", ocid, exc)
        return _Look()
    except Exception:  # 점검 페이지처럼 JSON 이 아닌 응답 등
        log.warning("캐릭터 그림 조회 실패 — 실루엣으로 진행", exc_info=True)
        return _Look()
    return _Look(basic.get("character_level"), basic.get("world_name"), image)


async def render_list(
    deps: Deps,
    characters: list[service.CharacterInfo],
    looks: dict[str, _Look],
) -> bytes | None:
    """캐릭터 목록 그림. 캐릭터가 없으면 None.

    looks = 화면이 열려 있는 동안 쓰는 그림 보관함 — 없는 캐릭터만 새로 받아 채운다.
    그림을 못 받은 캐릭터는 보관하지 않아 다음에 다시 받는다.
    """
    if not characters:
        return None
    new = [c.ocid for c in characters if c.ocid not in looks]
    fetched = await asyncio.gather(*(_fetch_look(deps, o, _STAND_POSE) for o in new))
    shown = {**looks, **dict(zip(new, fetched, strict=True))}
    looks.update((o, look) for o, look in shown.items() if look.image is not None)

    representatives = service.realm_representatives(characters)
    tiles = [
        CharacterTile(
            name=c.nickname,
            level=shown[c.ocid].level or c.level,
            challengers=is_challengers(c.world),
            representative=c.ocid in representatives,
            image=shown[c.ocid].image,
        )
        for c in characters
    ]
    # 본서버 먼저, 각각 레벨 높은 순(화면에 보이는 레벨 기준)
    tiles.sort(key=lambda t: (t.challengers, -(t.level or 0)))
    return await drawing.draw(
        render_character_list, tiles, service.MAX_CHARACTERS_PER_USER
    )
