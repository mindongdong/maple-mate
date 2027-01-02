"""환경변수(.env) fail-fast 로딩 (빌드 단위 #2).

필수 키가 비어 있거나 형식이 잘못되면 기동을 거부한다. 누락/형식오류 항목을 한 번에 모아서
명확한 메시지로 보고한다. `Config.from_env` 은 순수 함수라 .env 없이 단위테스트 가능.
필수 키 목록은 docs/phase1-handoff.md §4 표 기준.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field

from .security.crypto import KeyCipher

# 비어 있으면 안 되는 문자열 키
_REQUIRED_STR_KEYS = (
    "DISCORD_BOT_TOKEN",
    "NEXON_APP_KEY",
    "FERNET_MASTER_KEY",
    "OPERATOR_TOKEN",
    "DATABASE_URL",
)
# 정수(Discord snowflake)로 파싱돼야 하는 필수 키
_REQUIRED_INT_KEYS = ("ADMIN_CHANNEL_ID",)
# 선택 정수 키 — 없으면 None(운영 글로벌 동기화), 있으면 정수여야 함(잘못된 값은 오류).
_OPTIONAL_INT_KEYS = ("DEV_GUILD_ID",)
# 앱 키 넥슨 호출 간격(초). 개발단계 기본 0.25(4/s), 서비스단계 등록 후 0.02 로 하향(ADR-0004).
_NEXON_THROTTLE_KEY = "NEXON_THROTTLE"
DEFAULT_NEXON_THROTTLE = 0.25
# `/비교` 의 값 미리 받기. 하루 1,000회인 개발 단계 앱 키에서는 0 으로 끈다(#142).
_COMPARE_WARM_KEY = "COMPARE_WARM"
# `/ops/switches` 만 여는 토큰 (#158). 없으면 운영자 토큰만 받는다.
_SWITCH_TOKEN_KEY = "SWITCH_TOKEN"
# 문의 (#161). 셋이 모두 있어야 켜진다.
_CS_KEYS = _CS_TOKEN_KEY, _CS_REPO_KEY, _CS_CHANNEL_KEY = (
    "CS_GITHUB_TOKEN",
    "CS_REPO",
    "CS_CHANNEL_ID",
)
# 강화 운의 지난 1년 기록 미리 받기. 0 이면 이미 다 받은 사람만 강화 운에 나온다(#400).
_LUCK_BACKFILL_KEY = "LUCK_BACKFILL"
# 한 번 움직이고 멈추는 카드. 0 이면 마지막 장만 보낸다(#295).
_CARD_MOTION_KEY = "CARD_MOTION"
# 메이플 업적 소식. 0 이면 조회, 저장, 소식, 동의 화면의 업적이 모두 없다(#309).
_GAME_ACHIEVEMENTS_KEY = "GAME_ACHIEVEMENTS"
# 기존 서버에 한 번 올리는 개편 안내. 소유자가 글을 본 뒤 1 로 켠다(#275).
_RENEWAL_NOTICE_KEY = "RENEWAL_NOTICE"
# 결과 공유 링크(#367). 0 이면 새로 만들지 않고, close 면 열린 링크도 모두 닫는다. 지우는 일은 늘 돈다.
_SHARE_LINKS_KEY = "SHARE_LINKS"
# 기존 참여자에게 공유 링크를 알리는 글. 소유자가 글을 본 뒤 1 로 켠다. 공유 링크도 켜져 있어야 나간다(#369).
_SHARE_NOTICE_KEY = "SHARE_NOTICE"
SHARE_OFF, SHARE_ON, SHARE_CLOSE = "0", "1", "close"
# 공유 링크의 그림을 두는 저장소(S3 호환). `ShareBucket` 의 순서다. 켜거나 모두 닫을 때는 다 있어야 하고,
# 일부만 적은 것은 언제나 잘못이다.
_SHARE_BUCKET_KEYS = (
    "SHARE_BUCKET_ENDPOINT",
    "SHARE_BUCKET_NAME",
    "SHARE_BUCKET_REGION",
    "SHARE_BUCKET_ACCESS_KEY_ID",
    "SHARE_BUCKET_SECRET_ACCESS_KEY",
)
# 잘못 적은 값이 주소가 되지 않게 모양을 본다
_BUCKET_SHAPES = {
    "SHARE_BUCKET_ENDPOINT": re.compile(r"https://[a-z0-9.-]+/?"),
    "SHARE_BUCKET_NAME": re.compile(r"[a-z0-9][a-z0-9.-]+"),
}


class ConfigError(RuntimeError):
    """필수 환경변수 누락/형식오류. 기동 거부 신호."""

    def __init__(self, missing: list[str], invalid: list[str]):
        self.missing = list(missing)
        self.invalid = list(invalid)
        parts: list[str] = []
        if self.missing:
            parts.append("누락된 필수 환경변수: " + ", ".join(self.missing))
        if self.invalid:
            parts.append("형식이 잘못된 환경변수: " + ", ".join(self.invalid))
        super().__init__(" / ".join(parts) or "환경설정 오류")


@dataclass(frozen=True)
class Cs:
    """문의를 받는 채널과 글을 두는 비공개 레포."""

    token: str = field(repr=False)
    repo: str  # "<계정>/<레포>"
    channel_id: int


@dataclass(frozen=True)
class ShareBucket:
    """공유 링크의 저장소. 주소와 이름도 로그에 남기지 않는다."""

    endpoint: str = field(repr=False)
    name: str = field(repr=False)
    region: str = field(repr=False)
    access_key_id: str = field(repr=False)
    secret_access_key: str = field(repr=False)


@dataclass(frozen=True)
class Config:
    # 비밀은 repr 에서 뺀다 — 객체가 로그나 오류에 찍혀도 값이 나오지 않는다.
    discord_bot_token: str = field(repr=False)
    nexon_app_key: str = field(repr=False)
    fernet_master_key: str = field(repr=False)
    operator_token: str = field(repr=False)
    database_url: str = field(repr=False)
    admin_channel_id: int
    dev_guild_id: int | None  # 없으면 None → 운영 글로벌 동기화
    nexon_throttle: float  # 앱 키 호출 간격(초). 기본 0.25, 서비스단계 등록 후 0.02
    compare_warm: bool  # `/비교` 의 값을 30분마다 미리 받는지. 기본은 켬
    luck_backfill: bool  # 강화 운의 지난 1년 기록을 미리 받는지. 기본은 켬
    card_motion: bool  # 카드를 움직이는지. 끄면 모두 멈춘 그림이다. 기본은 켬
    game_achievements: bool  # 메이플 업적을 소식으로 올리는지. 기본은 켬
    renewal_notice: bool  # 기존 서버에 개편 안내를 한 번 올리는지. 기본은 끔
    share_notice: bool  # 기존 참여자에게 공유 링크를 한 번 알리는지. 기본은 끔
    share_links: str  # SHARE_OFF, SHARE_ON, SHARE_CLOSE. 기본은 SHARE_OFF
    share_bucket: ShareBucket | None  # 저장소의 변수가 없으면 None
    cs: Cs | None = None  # 없으면 문의를 받지 않는다
    switch_token: str | None = field(default=None, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Config":
        """매핑(os.environ 등)에서 Config 생성. 누락/형식오류 시 ConfigError."""
        missing: list[str] = []
        invalid: list[str] = []
        strs: dict[str, str] = {}
        ints: dict[str, int] = {}
        opt_ints: dict[str, int | None] = {}

        for key in _REQUIRED_STR_KEYS:
            value = (env.get(key) or "").strip()
            if not value:
                missing.append(key)
            else:
                strs[key] = value

        for key in _REQUIRED_INT_KEYS:
            raw = (env.get(key) or "").strip()
            if not raw:
                missing.append(key)
                continue
            try:
                ints[key] = int(raw)
            except ValueError:
                invalid.append(key)

        # 선택 정수: 비어 있으면 None, 값이 있으면 정수여야 함(잘못된 값은 invalid).
        for key in _OPTIONAL_INT_KEYS:
            raw = (env.get(key) or "").strip()
            if not raw:
                opt_ints[key] = None
                continue
            try:
                opt_ints[key] = int(raw)
            except ValueError:
                invalid.append(key)

        # 선택 실수: 비어 있으면 기본값, 값이 있으면 float 여야 함(잘못된 값은 invalid).
        nexon_throttle = DEFAULT_NEXON_THROTTLE
        raw_throttle = (env.get(_NEXON_THROTTLE_KEY) or "").strip()
        if raw_throttle:
            try:
                nexon_throttle = float(raw_throttle)
            except ValueError:
                invalid.append(_NEXON_THROTTLE_KEY)

        # 선택 스위치: 비어 있으면 기본값. 0 과 1 만 받는다.
        switches: dict[str, bool] = {}
        for key, default in (
            (_COMPARE_WARM_KEY, "1"),
            (_LUCK_BACKFILL_KEY, "1"),
            (_CARD_MOTION_KEY, "1"),
            (_GAME_ACHIEVEMENTS_KEY, "1"),
            (_RENEWAL_NOTICE_KEY, "0"),
            (_SHARE_NOTICE_KEY, "0"),
        ):
            raw = (env.get(key) or "").strip() or default
            if raw not in ("0", "1"):
                invalid.append(key)
            switches[key] = raw == "1"

        # 문의: 셋 중 하나라도 비면 끈다. 모두 있으면 모양을 본다.
        cs = None
        token, repo, channel = ((env.get(key) or "").strip() for key in _CS_KEYS)
        if token and repo and channel:
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII):
                invalid.append(_CS_REPO_KEY)
            elif not channel.isdecimal():
                invalid.append(_CS_CHANNEL_KEY)
            else:
                cs = Cs(token, repo, int(channel))

        # 스위치 토큰은 GitHub에도 둔다. 같은 값이면 운영자 토큰을 거기 둔 것이 된다.
        switch_token = (env.get(_SWITCH_TOKEN_KEY) or "").strip() or None
        if switch_token and switch_token == strs.get("OPERATOR_TOKEN"):
            invalid.append(_SWITCH_TOKEN_KEY)

        share_links = (env.get(_SHARE_LINKS_KEY) or "").strip() or SHARE_OFF
        if share_links not in (SHARE_OFF, SHARE_ON, SHARE_CLOSE):
            invalid.append(_SHARE_LINKS_KEY)
        bucket = {key: (env.get(key) or "").strip() for key in _SHARE_BUCKET_KEYS}
        if share_links in (SHARE_ON, SHARE_CLOSE) or any(bucket.values()):
            missing += [key for key, value in bucket.items() if not value]
        invalid += [
            key
            for key, shape in _BUCKET_SHAPES.items()
            if bucket[key] and not shape.fullmatch(bucket[key])
        ]

        if missing or invalid:
            raise ConfigError(missing, invalid)

        return cls(
            discord_bot_token=strs["DISCORD_BOT_TOKEN"],
            nexon_app_key=strs["NEXON_APP_KEY"],
            fernet_master_key=strs["FERNET_MASTER_KEY"],
            operator_token=strs["OPERATOR_TOKEN"],
            database_url=strs["DATABASE_URL"],
            admin_channel_id=ints["ADMIN_CHANNEL_ID"],
            dev_guild_id=opt_ints["DEV_GUILD_ID"],
            nexon_throttle=nexon_throttle,
            compare_warm=switches[_COMPARE_WARM_KEY],
            luck_backfill=switches[_LUCK_BACKFILL_KEY],
            card_motion=switches[_CARD_MOTION_KEY],
            game_achievements=switches[_GAME_ACHIEVEMENTS_KEY],
            renewal_notice=switches[_RENEWAL_NOTICE_KEY],
            cs=cs,
            switch_token=switch_token,
            share_notice=switches[_SHARE_NOTICE_KEY],
            share_links=share_links,
            share_bucket=ShareBucket(*bucket.values())
            if all(bucket.values())
            else None,
        )


def load_config(dotenv_path: str | None = None) -> Config:
    """.env 를 os.environ 으로 로드한 뒤 Config 생성. 기동 진입점에서 사용."""
    from dotenv import load_dotenv

    load_dotenv(dotenv_path)  # 이미 설정된 os.environ 값은 보존(override=False 기본)
    return Config.from_env(os.environ)


def load_or_exit() -> Config:
    """봇이 뜰 때. 설정이 잘못됐으면 변수의 이름만 말하고 코드 1로 끝낸다."""
    try:
        config = load_config()
        try:
            KeyCipher(config.fernet_master_key)
        except ValueError:
            raise ConfigError([], ["FERNET_MASTER_KEY"]) from None
    except ConfigError as exc:
        print(f"[기동 거부] {exc}", file=sys.stderr)
        print(
            "→ .env 의 필수 항목을 채운 뒤 다시 실행하세요 (.env.example 참고).",
            file=sys.stderr,
        )
        sys.exit(1)
    return config


if __name__ == "__main__":  # 시작 명령이 DB 에 닿기 전에 먼저 본다 (Dockerfile)
    load_or_exit()
