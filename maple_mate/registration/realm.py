"""realm(본서버/챌린저스) 판정 — 순수 술어 + 모드 enum (ADR-0009).

realm 신호 = `UserCharacter.world` 접두 `챌린저스`. NULL/빈값 = 본서버(레거시). `챌린저스N` 은
전부 한 realm 으로 본다. discord/sqlalchemy 비의존 — 어디서든 import 가능(순환 회피).

핵심 불변식: 본서버 비교·리더보드에 챌린저스 캐릭터가 절대 섞이지 않는다(위반=버그).
단, **유저 간 비교 한정** — 본인 캐릭터끼리인 `/내캐릭터`는 realm 혼합(ADR-0018).
"""

from __future__ import annotations

from enum import Enum

# realm 신호 접두. `챌린저스3` 처럼 번호가 붙어도 전부 한 realm(결정 3).
CHALLENGERS_PREFIX = "챌린저스"

# 챌린저스 판정 스위치. 시즌이 끝나 캐릭터가 일반 서버로 이전되면 False 로 끈다 — 그러면 DB 에
# 남은 `챌린저스N` world(이전 전 스냅샷)를 무시하고 전 캐릭터를 본서버로 본다. 시즌 중에는 True.
CHALLENGERS_ENABLED = True


class Realm(str, Enum):
    """캐릭터/명령이 속한 서버 구분. 값은 `모드` 파라미터 choices 와 일치(본서버/챌린저스, 결정 2)."""

    MAIN = "본서버"
    CHALLENGERS = "챌린저스"


def is_challengers(world: str | None) -> bool:
    """world_name 이 챌린저스 서버인지(realm 신호). NULL/빈값 = 본서버(레거시)."""
    return CHALLENGERS_ENABLED and bool(world) and world.startswith(CHALLENGERS_PREFIX)


def realm_of(world: str | None) -> Realm:
    """world_name → realm. 챌린저스 접두면 CHALLENGERS, 그 외(NULL 포함)는 MAIN."""
    return Realm.CHALLENGERS if is_challengers(world) else Realm.MAIN


def in_realm(world: str | None, realm: Realm) -> bool:
    """이 world 의 캐릭터가 주어진 realm 에 속하는가(get_targets realm 필터 술어)."""
    return realm_of(world) is realm


_LABEL_PREFIX = "🏆 챌린저스"


def realm_prefix(realm: Realm) -> str:
    """제목 프리픽스. 챌린저스만 `🏆 챌린저스 `, 본서버는 빈 문자열(시각적 회귀 0, 결정 9)."""
    return f"{_LABEL_PREFIX} " if realm is Realm.CHALLENGERS else ""


def realm_title(base: str, realm: Realm) -> str:
    """임베드/표 제목에 realm 라벨 적용. 본서버는 base 그대로(무라벨)."""
    return f"{realm_prefix(realm)}{base}"


# ── 자격/안내 메시지 (챌린저스만 분기 — 본서버는 명령별 기존 문구 유지로 회귀 0) ──
#
# 챌린저스 모드는 슬래시 파라미터로 전원에게 보이므로(결정 7), 미보유 유저에겐 런타임 안내로
# 처리한다. 본서버 모드 문구는 각 명령의 기존 리터럴을 그대로 쓴다(시각적 회귀 0).

CHALLENGERS_NO_TARGET = "챌린저스 캐릭터를 등록하지 않았어요. `/캐릭터등록` 으로 챌린저스 캐릭터를 추가해 주세요."
CHALLENGERS_NO_REGISTRANTS = (
    "이 서버의 참여자 중 챌린저스 캐릭터가 있는 사람이 없어요."
    " 챌린저스 캐릭터를 `/캐릭터등록` 하고 `/소식설정`에서 참여하면 같이 보여요."
)


def nickname_realm_mismatch(realm: Realm) -> str:
    """`닉네임`으로 지정한 캐릭터가 조회 모드의 realm 이 아닐 때의 부분성공 행 문구."""
    if realm is Realm.CHALLENGERS:
        return "챌린저스 캐릭터가 아니라 챌린저스 모드 비교에서 뺐어요."
    return "챌린저스 캐릭터라 본서버 비교에서 뺐어요. `모드: 챌린저스`로 조회해 주세요."
