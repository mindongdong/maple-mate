"""config.py fail-fast 단위테스트 (handoff §6: .env 누락 시 예외)."""

from __future__ import annotations

import pytest

from maple_mate.config import Config, ConfigError

_VALID = {
    "DISCORD_BOT_TOKEN": "token",
    "NEXON_APP_KEY": "appkey",
    "FERNET_MASTER_KEY": "masterkey",
    "OPERATOR_TOKEN": "optoken",
    "DATABASE_URL": "postgresql+asyncpg://u@localhost/db",
    "ADMIN_CHANNEL_ID": "123",
    "DEV_GUILD_ID": "456",
}


def test_valid_env_builds_config():
    cfg = Config.from_env(_VALID)
    assert cfg.discord_bot_token == "token"
    assert cfg.admin_channel_id == 123
    assert cfg.dev_guild_id == 456


def test_missing_keys_raise_with_names():
    env = {
        k: v for k, v in _VALID.items() if k not in ("NEXON_APP_KEY", "DATABASE_URL")
    }
    with pytest.raises(ConfigError) as exc:
        Config.from_env(env)
    assert set(exc.value.missing) == {"NEXON_APP_KEY", "DATABASE_URL"}


def test_empty_string_counts_as_missing():
    env = {**_VALID, "DISCORD_BOT_TOKEN": "   "}
    with pytest.raises(ConfigError) as exc:
        Config.from_env(env)
    assert "DISCORD_BOT_TOKEN" in exc.value.missing


def test_non_integer_id_is_invalid():
    env = {**_VALID, "ADMIN_CHANNEL_ID": "not-a-number"}
    with pytest.raises(ConfigError) as exc:
        Config.from_env(env)
    assert "ADMIN_CHANNEL_ID" in exc.value.invalid


def test_config_is_frozen():
    cfg = Config.from_env(_VALID)
    with pytest.raises(Exception):
        cfg.discord_bot_token = "x"  # type: ignore[misc]


def test_config_repr_hides_secrets():
    secrets = {
        k: f"fake-{k}-value"
        for k in _VALID
        if k not in ("ADMIN_CHANNEL_ID", "DEV_GUILD_ID")
    }
    shown = repr(Config.from_env({**_VALID, **secrets}))
    assert "123" in shown
    assert not [k for k, value in secrets.items() if value in shown]


def test_dev_guild_id_absent_is_none():
    # 운영 배포: DEV_GUILD_ID 미설정 → 기동 성공 + None(글로벌 동기화).
    env = {k: v for k, v in _VALID.items() if k != "DEV_GUILD_ID"}
    cfg = Config.from_env(env)
    assert cfg.dev_guild_id is None


def test_dev_guild_id_empty_is_none():
    cfg = Config.from_env({**_VALID, "DEV_GUILD_ID": "   "})
    assert cfg.dev_guild_id is None


def test_dev_guild_id_invalid_still_errors():
    # 값이 있으면 정수여야 함 — 잘못된 값은 여전히 형식오류.
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "DEV_GUILD_ID": "not-int"})
    assert "DEV_GUILD_ID" in exc.value.invalid


# ── NEXON_THROTTLE (스케일 튜닝 3-1, ADR-0004) ───────────────────────


def test_nexon_throttle_absent_uses_default():
    cfg = Config.from_env(_VALID)
    assert cfg.nexon_throttle == 0.25


def test_nexon_throttle_parsed_as_float():
    cfg = Config.from_env({**_VALID, "NEXON_THROTTLE": "0.02"})
    assert cfg.nexon_throttle == 0.02


def test_nexon_throttle_empty_is_default():
    cfg = Config.from_env({**_VALID, "NEXON_THROTTLE": "  "})
    assert cfg.nexon_throttle == 0.25


def test_nexon_throttle_invalid_errors():
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "NEXON_THROTTLE": "fast"})
    assert "NEXON_THROTTLE" in exc.value.invalid


# ── COMPARE_WARM (#142), LUCK_BACKFILL (#400) ────────────────────────


@pytest.mark.parametrize("key", ["COMPARE_WARM", "LUCK_BACKFILL"])
@pytest.mark.parametrize(
    ("value", "expected"),
    [(None, True), (" ", True), ("1", True), ("0", False), (" 0 ", False)],
)
def test_filling_ahead_is_on_unless_zero(key, value, expected):
    env = _VALID if value is None else {**_VALID, key: value}
    assert getattr(Config.from_env(env), key.lower()) is expected


@pytest.mark.parametrize("key", ["COMPARE_WARM", "LUCK_BACKFILL"])
@pytest.mark.parametrize("value", ["off", "false", "2"])
def test_filling_ahead_takes_only_zero_or_one(key, value):
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, key: value})
    assert exc.value.invalid == [key]


# ── CARD_MOTION (#295) ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"), [(None, True), ("", True), ("1", True), ("0", False)]
)
def test_card_motion_is_on_unless_zero(value, expected):
    env = _VALID if value is None else {**_VALID, "CARD_MOTION": value}
    assert Config.from_env(env).card_motion is expected


def test_card_motion_takes_only_zero_or_one():
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "CARD_MOTION": "off"})
    assert exc.value.invalid == ["CARD_MOTION"]


# ── GAME_ACHIEVEMENTS (#309) ─────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"), [(None, True), ("", True), ("1", True), ("0", False)]
)
def test_game_achievements_are_on_unless_zero(value, expected):
    env = _VALID if value is None else {**_VALID, "GAME_ACHIEVEMENTS": value}
    assert Config.from_env(env).game_achievements is expected


def test_game_achievements_take_only_zero_or_one():
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "GAME_ACHIEVEMENTS": "off"})
    assert exc.value.invalid == ["GAME_ACHIEVEMENTS"]


# ── RENEWAL_NOTICE (#275) ────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"), [(None, False), ("", False), ("1", True), ("0", False)]
)
def test_renewal_notice_is_off_unless_one(value, expected):
    env = _VALID if value is None else {**_VALID, "RENEWAL_NOTICE": value}
    assert Config.from_env(env).renewal_notice is expected


def test_renewal_notice_takes_only_zero_or_one():
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "RENEWAL_NOTICE": "on"})
    assert exc.value.invalid == ["RENEWAL_NOTICE"]


# ── SHARE_NOTICE (#369) ──────────────────────────────────────────────


@pytest.mark.parametrize(
    ("value", "expected"), [(None, False), ("", False), ("1", True), ("0", False)]
)
def test_share_notice_is_off_unless_one(value, expected):
    env = _VALID if value is None else {**_VALID, "SHARE_NOTICE": value}
    assert Config.from_env(env).share_notice is expected


async def test_build_deps_injects_nexon_throttle():
    # 조립부(main.build_deps)가 NEXON_THROTTLE 을 NexonClient 앱 키 버킷 간격으로 주입.
    from cryptography.fernet import Fernet

    from maple_mate.main import build_deps

    cfg = Config.from_env(
        {
            **_VALID,
            "FERNET_MASTER_KEY": Fernet.generate_key().decode(),
            "NEXON_THROTTLE": "0.07",
        }
    )
    deps, engine = build_deps(cfg)
    try:
        assert deps.nexon._throttle == 0.07
    finally:
        await deps.nexon.aclose()
        await engine.dispose()


# ── 문의 (#161) ──

_CS = {
    "CS_GITHUB_TOKEN": "fake-cs-token",
    "CS_REPO": "someone/private-cs",
    "CS_CHANNEL_ID": "789",
}


def test_inquiries_need_all_three_values():
    assert Config.from_env(_VALID).cs is None
    for name in _CS:
        assert Config.from_env({**_VALID, **_CS, name: " "}).cs is None
    cfg = Config.from_env({**_VALID, **_CS})
    assert (cfg.cs.repo, cfg.cs.channel_id) == ("someone/private-cs", 789)
    assert cfg.cs.token == "fake-cs-token" and "fake-cs-token" not in repr(cfg)


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CS_REPO", "https://github.com/someone/private-cs"),
        ("CS_REPO", "private-cs"),
        ("CS_CHANNEL_ID", "문의"),
    ],
)
def test_wrong_inquiry_values_are_named(name, value):
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, **_CS, name: value})
    assert exc.value.invalid == [name]


def test_switch_token_is_optional_and_hidden():
    assert Config.from_env(_VALID).switch_token is None
    assert Config.from_env({**_VALID, "SWITCH_TOKEN": " "}).switch_token is None
    cfg = Config.from_env({**_VALID, "SWITCH_TOKEN": "fake-switch-token\n"})
    assert cfg.switch_token == "fake-switch-token"
    assert "fake-switch-token" not in repr(cfg)


def test_switch_token_must_differ_from_the_operator_token():
    """같으면 GitHub에 둔 토큰으로 운영자 경로가 모두 열린다."""
    same = f" {_VALID['OPERATOR_TOKEN']}\n"
    with pytest.raises(ConfigError) as exc:
        Config.from_env({**_VALID, "SWITCH_TOKEN": same})
    assert exc.value.invalid == ["SWITCH_TOKEN"]
    with pytest.raises(ConfigError) as exc:  # 둘 다 비면 빠진 것만 말한다
        Config.from_env({**_VALID, "OPERATOR_TOKEN": ""})
    assert (exc.value.missing, exc.value.invalid) == (["OPERATOR_TOKEN"], [])
