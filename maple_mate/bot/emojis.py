"""봇 전용 이모지 (ADR-0029) — 마스코트 GIF 와 별 막대의 별을 디스코드 앱 이모지로 올려 문구에 넣는다.

앱 이모지는 봇 소유라 서버 이모지 칸·외부 이모지 권한과 무관하게 어느 서버·DM 에서나 쓸 수 있다.
그림은 `assets/emoji/` 에 있고(scripts/make_emojis.py 로 생성), 기동 때 `sync` 가 아직 없는 것만 올린다.
올리지 못했거나 동기화 전(테스트 포함)이면 `get` 은 유니코드 대체 이모지를 돌려준다 — 문구는 항상 읽힌다.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path

import discord

log = logging.getLogger(__name__)

_ASSET_DIR = Path(__file__).parent / "assets" / "emoji"


@dataclass(frozen=True)
class _Spec:
    name: str  # 디스코드 앱 이모지 이름 = assets/emoji/ 의 파일 이름
    fallback: str  # 올리지 못했을 때 대신 쓰는 유니코드 글자
    suffix: str = ".gif"


_SPECS: dict[str, _Spec] = {
    "loading": _Spec("mate_loading", "⏳"),  # 통통 튀기 — 불러오는 중
    "cheer": _Spec("mate_cheer", "🎉"),  # 폴짝 — 등록 완료
    "hello": _Spec("mate_hello", "🍄"),  # 까딱 — 패널 인사
    "star_on": _Spec("mate_star_on", "★", ".png"),  # 별 막대의 켜진 별 (#416)
    "star_off": _Spec("mate_star_off", "☆", ".png"),
}
_UPLOADED: dict[str, str] = {}  # 용도 → '<a:name:id>'
_EMBED_TITLE_LIMIT = 256  # 디스코드 임베드 제목 상한 — 넘으면 메시지 전체가 거부된다


def get(key: str) -> str:
    """용도(`loading`·`cheer`·`hello`)에 맞는 이모지 문자열. 없으면 유니코드 대체."""
    return _UPLOADED.get(key, _SPECS[key].fallback)


def stars(lit: int) -> str:
    """별 열 개의 막대. 둘 중 하나라도 올리지 못했으면 모두 글자로 쓴다."""
    on, off = "star_on", "star_off"
    if on in _UPLOADED and off in _UPLOADED:
        return get(on) * lit + get(off) * (10 - lit)
    return _SPECS[on].fallback * lit + _SPECS[off].fallback * (10 - lit)


def with_title(key: str, title: str) -> str:
    """임베드 제목 앞에 이모지를 붙인다. 제목 상한(256자)을 넘으면 제목 쪽을 줄인다."""
    prefix = f"{get(key)} "
    room = _EMBED_TITLE_LIMIT - len(prefix)
    return prefix + (title if len(title) <= room else title[: room - 1] + "…")


async def sync(client: discord.Client) -> None:
    """기동 때 1회: 앱 이모지 목록을 받아 없는 것만 올리고 표를 채운다.

    실패해도 봇은 뜬다 — 못 올린 이모지는 유니코드 대체로 남는다. 이름이 같으면 다시 올리지 않으므로,
    그림을 바꾸려면 개발자 포털에서 그 이모지를 지운 뒤 재기동한다.
    """
    _UPLOADED.clear()
    # 이모지는 꾸밈이다 — 어떤 오류든 기동(setup_hook)을 막지 않게 전부 잡는다.
    try:
        existing = {e.name: e for e in await client.fetch_application_emojis()}
    except Exception:
        log.warning("앱 이모지 목록 조회 실패 — 유니코드 대체로 동작", exc_info=True)
        return
    for key, spec in _SPECS.items():
        emoji = existing.get(spec.name)
        if emoji is None:
            try:
                image = (_ASSET_DIR / f"{spec.name}{spec.suffix}").read_bytes()
                emoji = await client.create_application_emoji(
                    name=spec.name, image=image
                )
            except Exception:
                log.warning("앱 이모지 업로드 실패: %s", spec.name, exc_info=True)
                continue
        _UPLOADED[key] = str(emoji)
    log.info("앱 이모지 준비: %d/%d", len(_UPLOADED), len(_SPECS))
