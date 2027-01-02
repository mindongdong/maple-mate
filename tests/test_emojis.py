"""봇 전용 이모지 단위테스트 (ADR-0029) — 자산 규격 + 기동 동기화 + 대체 표시."""

from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest
from PIL import Image

from maple_mate.bot import emojis


@pytest.fixture(autouse=True)
def clean_table():
    emojis._UPLOADED.clear()
    yield
    emojis._UPLOADED.clear()  # 전역 표 원복 — 다른 테스트는 유니코드 대체를 전제한다


class _Client:
    def __init__(self, existing=(), *, fetch_error=False, fail_names=()):
        self._existing = list(existing)
        self._fetch_error = fetch_error
        self._fail_names = set(fail_names)
        self.created: list[tuple[str, int]] = []

    async def fetch_application_emojis(self):
        if self._fetch_error:
            raise discord.HTTPException(SimpleNamespace(status=500, reason="x"), "down")
        return self._existing

    async def create_application_emoji(self, *, name: str, image: bytes):
        if name in self._fail_names:
            raise discord.HTTPException(SimpleNamespace(status=400, reason="x"), "bad")
        self.created.append((name, len(image)))
        return f"<a:{name}:999>"  # str(Emoji) 와 같은 모양


class _Existing:
    """이미 올라가 있는 앱 이모지 — 이름과 문자열 표현(`<a:name:id>`)만 쓴다."""

    def __init__(self, name: str, text: str) -> None:
        self.name = name
        self._text = text

    def __str__(self) -> str:
        return self._text


# ── 자산 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("spec", emojis._SPECS.values(), ids=lambda s: s.name)
def test_asset_fits_discord_emoji_limits(spec):
    path = emojis._ASSET_DIR / f"{spec.name}{spec.suffix}"
    assert path.stat().st_size <= 256 * 1024  # 디스코드 이모지 파일 상한
    with Image.open(path) as gif:
        assert gif.size == (128, 128)
        # 마스코트는 움직이고 별 막대의 별은 멈춰 있다
        assert (gif.n_frames > 1) is not spec.name.startswith("mate_star")
    assert 2 <= len(spec.name) <= 32 and spec.name.replace("_", "").isalnum()


# ── 대체 표시 ────────────────────────────────────────────────────────────────


def test_unsynced_emoji_falls_back_to_unicode():
    assert emojis.get("loading") == "⏳"
    assert emojis.get("cheer") == "🎉"
    assert emojis.get("hello") == "🍄"


def test_with_title_prefixes_and_keeps_embed_title_limit():
    assert emojis.with_title("hello", "정기 점검") == "🍄 정기 점검"
    emojis._UPLOADED["hello"] = "<a:mate_hello:1234567890123456789>"
    long_title = emojis.with_title("hello", "가" * 300)
    assert len(long_title) == 256 and long_title.endswith(
        "…"
    )  # 넘으면 발송 자체가 거부된다
    assert long_title.startswith("<a:mate_hello:1234567890123456789> 가")


# ── 기동 동기화 ──────────────────────────────────────────────────────────────


async def test_sync_uploads_only_missing_emojis():
    client = _Client(existing=[_Existing("mate_loading", "<a:mate_loading:1>")])
    await emojis.sync(client)

    assert [name for name, _ in client.created] == [
        "mate_cheer",
        "mate_hello",
        "mate_star_on",
        "mate_star_off",
    ]
    assert all(size > 0 for _, size in client.created)  # 자산 파일 바이트를 그대로 올림
    assert emojis.get("loading") == "<a:mate_loading:1>"
    assert emojis.get("cheer") == "<a:mate_cheer:999>"


async def test_sync_failure_keeps_bot_running_with_fallbacks():
    await emojis.sync(_Client(fetch_error=True))
    assert emojis.get("loading") == "⏳"  # 목록 조회 실패 = 전부 대체

    await emojis.sync(_Client(fail_names={"mate_cheer"}))
    assert emojis.get("cheer") == "🎉"  # 하나만 실패해도 나머지는 올라간다
    assert emojis.get("hello") == "<a:mate_hello:999>"


async def test_unexpected_sync_errors_do_not_stop_startup():
    """HTTP 오류가 아닌 예외(자산 형식 오류 등)가 나도 setup_hook 을 막지 않는다."""

    class _Odd(_Client):
        async def create_application_emoji(self, *, name: str, image: bytes):
            raise ValueError("Unsupported image type given")

    await emojis.sync(_Odd())
    assert emojis.get("loading") == "⏳"

    class _Down(_Client):
        async def fetch_application_emojis(self):
            raise RuntimeError("세션 없음")

    await emojis.sync(_Down())
    assert emojis.get("hello") == "🍄"
