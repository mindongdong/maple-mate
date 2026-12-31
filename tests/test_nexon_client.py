"""넥슨 클라이언트 단위테스트 (httpx mock). 실호출 없음 — handoff §6."""

from __future__ import annotations

import asyncio
import gzip
import io
import time
import traceback
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from maple_mate.nexon import client as client_mod
from maple_mate.nexon.client import NexonClient
from maple_mate.nexon.errors import ErrorClass, NexonAPIError


def _client(handler, **kwargs) -> NexonClient:
    # throttle/retry_wait=0 으로 테스트를 빠르게.
    return NexonClient(
        "app_key",
        throttle=0.0,
        retry_wait=0.0,
        transport=httpx.MockTransport(handler),
        **kwargs,
    )


def _error_response(status: int, code: str, message: str = "msg") -> httpx.Response:
    return httpx.Response(status, json={"error": {"name": code, "message": message}})


async def test_get_ocid_parses_payload():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/maplestory/v1/id"
        assert request.url.params["character_name"] == "손가락"
        return httpx.Response(200, json={"ocid": "abc123"})

    async with _client(handler) as client:
        assert await client.get_ocid("손가락") == "abc123"


async def test_request_sends_app_key_header_by_default():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-nxopen-api-key"] == "app_key"
        return httpx.Response(200, json={"ocid": "x"})

    async with _client(handler) as client:
        await client.get_ocid("c")


async def test_verify_personal_key_sends_count_and_date_with_personal_header():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/maplestory/v1/history/starforce"
        assert request.url.params["count"] == "10"
        # date 누락 시 실 API 가 OPENAPI00004 → 반드시 date(YYYY-MM-DD) 전달.
        assert "date" in request.url.params
        assert len(request.url.params["date"]) == 10
        assert request.headers["x-nxopen-api-key"] == "personal_key"
        return httpx.Response(200, json={"count": 0, "starforce_history": []})

    async with _client(handler) as client:
        assert await client.verify_personal_key("personal_key") is True


async def test_verify_personal_key_data_not_ready_treated_as_valid():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(
            400, "OPENAPI00009", "Please wait until the data is ready"
        )

    async with _client(handler) as client:
        # 데이터 미준비여도 키 인증은 성공 → 유효로 간주.
        assert await client.verify_personal_key("personal_key") is True


async def test_verify_personal_key_invalid_returns_false():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(400, "OPENAPI00005", "The apikey is not valid.")

    async with _client(handler) as client:
        assert await client.verify_personal_key("bad_key") is False


async def test_verify_personal_key_other_error_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(500, "OPENAPI00001", "internal")

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.verify_personal_key("k")
    assert exc.value.error_class is ErrorClass.NEXON_API


async def test_rate_limit_is_retried_then_succeeds():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return _error_response(429, "OPENAPI00007", "try again later")
        return httpx.Response(200, json={"ocid": "ok"})

    async with _client(handler, max_retry=3) as client:
        assert await client.get_ocid("c") == "ok"
    assert calls["n"] == 2  # 첫 429 → 재시도 → 200


async def test_rate_limit_exhausts_retries_and_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(429, "OPENAPI00007", "try again later")

    async with _client(handler, max_retry=2) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("c")
    assert exc.value.error_class is ErrorClass.RATE_LIMIT


async def test_data_not_ready_raises_typed_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(
            400, "OPENAPI00009", "Please wait until the data is ready"
        )

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("c")
    assert exc.value.error_class is ErrorClass.DATA_NOT_READY


async def test_invalid_param_for_missing_nickname():
    def handler(request: httpx.Request) -> httpx.Response:
        return _error_response(400, "OPENAPI00004", "Please input valid parameter")

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("없는닉")
    assert exc.value.error_class is ErrorClass.INVALID_PARAM


async def test_timeout_is_retried_then_raises_timeout():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        raise httpx.ConnectTimeout("timeout")

    async with _client(handler, max_retry=2) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("c")
    assert exc.value.error_class is ErrorClass.TIMEOUT
    assert calls["n"] == 3  # 최초 1 + 재시도 2


@pytest.mark.parametrize("personal", [None, "fake_personal_key"])
async def test_errors_never_carry_the_key(personal):
    key = personal or "app_key"

    def disconnected(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"boom {key}")

    def refused(request: httpx.Request) -> httpx.Response:
        return _error_response(500, "OPENAPI00001", f"bad key {key}")

    for handler, message in (
        (disconnected, "ConnectError"),
        (refused, "bad key ***"),
    ):
        async with _client(handler, max_retry=0) as client:
            with pytest.raises(NexonAPIError) as exc:
                await client._request("maplestory/v1/id", api_key=personal)
        assert exc.value.message == message
        assert key not in "".join(traceback.format_exception(exc.value))


@pytest.mark.parametrize(
    "name", ["bad fake_personal_key", "openapi 5", "", None, 5, ["OPENAPI00005"]]
)
async def test_only_a_nexon_code_is_kept_as_the_name(name):
    def refused(request: httpx.Request) -> httpx.Response:
        return _error_response(400, name, "x")

    async with _client(refused, max_retry=0) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client._request("maplestory/v1/id", api_key="fake_personal_key")
    assert exc.value.code is None and str(exc.value) == "[400] None: x"
    assert exc.value.error_class is ErrorClass.UNKNOWN


async def test_a_nexon_code_is_read_with_spaces_and_small_letters():
    def refused(request: httpx.Request) -> httpx.Response:
        return _error_response(400, " openapi00005 ", "x")

    async with _client(refused, max_retry=0) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("a")
    assert exc.value.code == "OPENAPI00005"
    assert exc.value.error_class is ErrorClass.AUTH_INVALID


def _image(fmt: str = "PNG", size: tuple[int, int] = (1, 1)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size).save(out, fmt)
    return out.getvalue()


async def test_fetch_image_downloads_and_caches():
    calls = {"n": 0}
    png = _image()
    url = "https://open.api.nexon.com/static/maplestory/item/icon/ABC"

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, content=png, headers={"content-type": "image/png"})

    async with _client(handler) as client:
        assert await client.fetch_image(url) == png
        assert await client.fetch_image(url) == png
    assert calls["n"] == 1  # 두 번째는 캐시 → 네트워크 1회만


async def test_kept_icons_do_not_pile_up(monkeypatch):
    monkeypatch.setattr(client_mod, "IMAGE_CACHE_MAX", 2)
    png, asked = _image(), []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, content=png, headers={"content-type": "image/png"})

    async with _client(handler) as client:
        for name in "abcbca":  # c 가 오면 가장 먼저 받은 a 를 버린다
            await client.fetch_image(f"https://x.nexon.com/{name}")
    assert asked == ["/a", "/b", "/c", "/a"]


async def test_fetch_image_failure_raises_timeout_class():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    async with _client(handler, max_retry=1) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.fetch_image("https://x.nexon.com/icon")
    assert exc.value.error_class is ErrorClass.TIMEOUT


@pytest.mark.parametrize("fmt", ["PNG", "GIF", "WEBP"])
async def test_fetch_image_accepts_supported_formats(fmt):
    data = _image(fmt, (300, 300))

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=data, headers={"content-type": "image/x"})

    async with _client(handler) as client:
        assert await client.fetch_image("https://x.nexon.com/icon") == data


async def test_fetch_image_uses_its_own_connection():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "x-nxopen-api-key" not in request.headers
        return httpx.Response(
            200, content=_image(), headers={"content-type": "image/png"}
        )

    async with _client(handler) as client:
        await client.fetch_image("https://open.api.nexon.com/static/icon")
    assert client._client.is_closed and client._image_client.is_closed


@pytest.mark.parametrize("cache", [True, False])
@pytest.mark.parametrize(
    "body, headers",
    [
        pytest.param(b"\x89PNG-bytes", {}, id="깨진 파일"),
        pytest.param(_image()[:20], {}, id="잘린 헤더"),
        pytest.param(_image("BMP"), {}, id="지원하지 않는 형식"),
        pytest.param(_image("JPEG"), {}, id="쓰지 않는 형식"),
        pytest.param(_image(size=(1001, 1)), {}, id="넓은 그림"),
        pytest.param(_image(size=(1, 1001)), {}, id="긴 그림"),
        pytest.param(_image() + bytes(client_mod.IMAGE_MAX_BYTES), {}, id="큰 용량"),
        pytest.param(_image(), {"content-encoding": "br"}, id="압축된 응답"),
    ],
)
async def test_fetch_image_rejects_unsafe_image_without_retry_or_cache(
    body, headers, cache
):
    calls = {"n": 0}

    async def stream():
        yield body

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200, content=stream(), headers={"content-type": "image/png", **headers}
        )

    async with _client(handler) as client:
        for _ in range(2):
            with pytest.raises(NexonAPIError) as exc:
                await client.fetch_image("https://x.nexon.com/icon", cache=cache)
            assert exc.value.code == "IMAGE_FETCH"
            assert exc.value.error_class is ErrorClass.TIMEOUT
    assert calls["n"] == 2  # 부를 때마다 한 번씩 — 재시도도 캐시도 없다


@pytest.mark.parametrize(
    "url",
    [
        "http://open.api.nexon.com/a",
        "https://img.example/a",
        "https://nexon.com.example/a",
        "https://notnexon.com/a",
        "https://xn--a.nexon.com/a",
        "https://open.api.nexon.com@img.example/a",
        "https://127.0.0.1/a",
        "https://[",
        "",
    ],
)
async def test_pictures_come_only_from_nexon(url):
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("열지 않는다")

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.fetch_image(url)
    assert exc.value.code == "IMAGE_FETCH"


async def test_fetch_image_stops_reading_an_endless_body():
    sent = {"bytes": 0}

    async def endless():
        while True:
            sent["bytes"] += 65536
            yield bytes(65536)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, content=endless(), headers={"content-type": "image/png"}
        )

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError):
            await client.fetch_image("https://x.nexon.com/icon")
    assert sent["bytes"] <= client_mod.IMAGE_MAX_BYTES + 65536


# ── 키별 스로틀 버킷 (스케일 튜닝 3-1, ADR-0004) ──────────────────────


def _bucket_probe_handler(times: dict[str, list[float]]):
    """요청 키별 도달 시각(monotonic) 기록. /id·/history 둘 다 응답 가능한 바디."""

    def handler(request: httpx.Request) -> httpx.Response:
        key = request.headers["x-nxopen-api-key"]
        times.setdefault(key, []).append(time.monotonic())
        return httpx.Response(
            200, json={"ocid": "x", "starforce_history": [], "next_cursor": None}
        )

    return handler


async def test_same_key_calls_keep_bucket_interval():
    times: dict[str, list[float]] = {}
    client = NexonClient(
        "app_key",
        throttle=0.05,
        personal_throttle=0.1,
        retry_wait=0.0,
        transport=httpx.MockTransport(_bucket_probe_handler(times)),
    )
    async with client:
        await asyncio.gather(
            *(client.starforce_history("pk", "2026-06-01") for _ in range(3))
        )
        await asyncio.gather(client.get_ocid("a"), client.get_ocid("b"))

    personal = sorted(times["pk"])
    assert len(personal) == 3
    assert all(b - a >= 0.1 - 0.02 for a, b in zip(personal, personal[1:]))
    app = sorted(times["app_key"])
    assert len(app) == 2
    assert all(b - a >= 0.05 - 0.02 for a, b in zip(app, app[1:]))


async def test_a_long_line_of_the_app_key_ends_like_a_slow_nexon(monkeypatch):
    """줄 끝에서 오래 기다려야 하면 부르지 않는다. 개인 키의 줄과 `/health` 의 상태는 그대로다."""
    monkeypatch.setattr(client_mod, "APP_KEY_WAIT_MAX", 0.1)
    times: dict[str, list[float]] = {}
    client = NexonClient(
        "app_key",
        throttle=0.05,
        personal_throttle=0.05,
        transport=httpx.MockTransport(_bucket_probe_handler(times)),
    )
    async with client:
        got = await asyncio.gather(
            *(client.get_ocid(str(i)) for i in range(6)), return_exceptions=True
        )
        late = [exc for exc in got if isinstance(exc, NexonAPIError)]
        assert {exc.error_class for exc in late} == {ErrorClass.TIMEOUT}
        assert len(times["app_key"]) == 4 and len(late) == 2
        assert client.app_key_result[0] == "ok"
        assert await client.get_ocid("다시") == "x"  # 줄이 빠지면 다시 부른다
        await asyncio.gather(*(client.character_list("pk") for _ in range(6)))
    assert len(times["pk"]) == 6


async def test_app_key_not_blocked_by_personal_key_burst():
    # 개인 키 연타(0.2s 간격 × 3)가 버킷을 점유하는 동안 앱 키 호출은 대기 없이 통과.
    # 구 전역 단일 버킷이면 앱 호출이 개인 키 대기열 뒤로 밀려 ≥0.2s 걸린다.
    times: dict[str, list[float]] = {}
    client = NexonClient(
        "app_key",
        throttle=0.05,
        retry_wait=0.0,
        transport=httpx.MockTransport(_bucket_probe_handler(times)),
    )
    async with client:
        burst = asyncio.gather(
            *(client.starforce_history("pk", "2026-06-01") for _ in range(3))
        )
        await asyncio.sleep(0.05)  # 버스트가 개인 키 버킷을 점유한 시점
        t0 = time.monotonic()
        await client.get_ocid("아무개")
        app_latency = time.monotonic() - t0
        await burst
    assert app_latency < 0.15


async def test_personal_keys_have_independent_buckets():
    # 서로 다른 개인 키는 서로 비차단 — 같은 시각에 나란히 시작 가능.
    times: dict[str, list[float]] = {}
    client = NexonClient(
        "app_key",
        throttle=0.0,
        retry_wait=0.0,
        transport=httpx.MockTransport(_bucket_probe_handler(times)),
    )
    async with client:
        t0 = time.monotonic()
        await asyncio.gather(
            *(client.starforce_history(f"pk{i}", "2026-06-01") for i in range(3))
        )
        elapsed = time.monotonic() - t0
    assert elapsed < 0.15  # 같은 버킷에 직렬화됐다면 ≥0.4s(0.2×2)


async def test_keys_that_are_not_used_anymore_are_forgotten(monkeypatch):
    """입력창에 넣은 키마다 하나씩 생긴다. 틀린 키도 마찬가지다(#141)."""
    now = 1_000.0
    monkeypatch.setattr(client_mod, "time", SimpleNamespace(monotonic=lambda: now))
    async with _client(_bucket_probe_handler({}), personal_throttle=0.001) as client:
        for i in range(50):
            await client.verify_personal_key(f"typed{i}")
        assert len(client._buckets) == 50  # 방금 쓴 키의 간격은 지킨다
        now += client_mod.BUCKET_IDLE + 1
        await client.verify_personal_key("typed0")
        await client.verify_personal_key("new")
        assert client._buckets.keys() == {"typed0", "new"}


async def test_a_waiting_key_is_not_forgotten(monkeypatch):
    """오래 줄을 선 키를 버리면 같은 키가 두 줄로 나간다."""
    now = 1_000.0
    monkeypatch.setattr(client_mod, "time", SimpleNamespace(monotonic=lambda: now))
    async with _client(_bucket_probe_handler({})) as client:
        await client.verify_personal_key("busy")
        bucket = client._buckets["busy"]
        async with bucket.lock:
            now += client_mod.BUCKET_IDLE + 1
            await client.verify_personal_key("new")
        assert client._buckets["busy"] is bucket


# ── 최신 스펙 30분 캐시 (스케일 튜닝 3-2, D5) ─────────────────────────


def _spec_handler(calls: dict[str, int]):
    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] = calls.get("n", 0) + 1
        return httpx.Response(200, json={"date": None, "character_level": 280})

    return handler


async def test_spec_without_date_is_cached_within_ttl():
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        first = await client.character_basic("oc1")
        second = await client.character_basic("oc1")
    assert first == second
    assert calls["n"] == 1  # 30분 내 동일 (path, ocid) 재호출 → HTTP 0회


async def test_spec_cache_keyed_by_path_and_ocid():
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        await client.character_basic("oc1")
        await client.character_basic("oc2")  # 다른 ocid → 비적중
        await client.character_stat("oc1")  # 다른 path → 비적중
    assert calls["n"] == 3


async def test_guild_resolves_id_then_basic_and_caches():
    seen: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.path, dict(request.url.params)))
        if request.url.path.endswith("/guild/id"):
            return httpx.Response(200, json={"oguild_id": "g1"})
        return httpx.Response(200, json={"guild_skill": []})

    async with _client(handler) as client:
        assert await client.guild("길드", "루나") == {"guild_skill": []}
        await client.guild("길드", "루나")  # 같은 길드원 재조회 → HTTP 0회
    assert seen == [
        ("/maplestory/v1/guild/id", {"guild_name": "길드", "world_name": "루나"}),
        ("/maplestory/v1/guild/basic", {"oguild_id": "g1"}),
    ]


async def test_beginner_skill_requests_grade_zero():
    seen: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.url.params))
        return httpx.Response(200, json={})

    async with _client(handler) as client:
        await client.character_beginner_skill("oc1")
    assert seen == [{"ocid": "oc1", "character_skill_grade": "0"}]


async def test_spec_cache_expires_after_ttl(monkeypatch):
    from maple_mate.nexon import client as client_mod

    clock = {"t": 1000.0}

    class _FakeTime:
        @staticmethod
        def monotonic() -> float:
            return clock["t"]

    monkeypatch.setattr(client_mod, "time", _FakeTime)
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        await client.character_basic("oc1")
        clock["t"] += client_mod.SPEC_CACHE_TTL - 1
        await client.character_basic("oc1")  # TTL 직전 → 캐시
        assert calls["n"] == 1
        clock["t"] += 2
        await client.character_basic("oc1")  # TTL 경과 → 재조회
    assert calls["n"] == 2


class _Clock:
    now = 1000.0

    @classmethod
    def monotonic(cls) -> float:
        return cls.now


async def test_spec_cache_never_mixes_snapshots_of_one_character(monkeypatch):
    from maple_mate.nexon import client as client_mod

    monkeypatch.setattr(client_mod, "time", _Clock)
    monkeypatch.setattr(_Clock, "now", 1000.0)
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        await client.character_item_equipment("oc1")
        _Clock.now += 20 * 60
        await client.character_stat("oc1")  # 새 시점 → 옛 장비 응답을 버린다
        await client.character_item_equipment("oc1")
        assert calls["n"] == 3
        await client.character_stat("oc1")
        await client.character_item_equipment("oc1")
        assert calls["n"] == 3
        client.forget("oc1")
        await client.character_stat("oc1")
        assert calls["n"] == 4


async def test_fresh_basic_bypasses_cache():
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        await client.character_basic("oc1")
        await client.character_basic("oc1", fresh=True)  # 서버 소식: 항상 새로 조회
        assert calls["n"] == 2
        await client.character_basic("oc1")
    assert calls["n"] == 2


async def test_spec_cache_keeps_concurrent_responses():
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        for _ in range(2):
            await asyncio.gather(
                client.character_stat("oc1"), client.character_ability("oc1")
            )
    assert calls["n"] == 2


async def test_spec_cache_drops_expired_and_excess_characters(monkeypatch):
    from maple_mate.nexon import client as client_mod

    monkeypatch.setattr(client_mod, "time", _Clock)
    monkeypatch.setattr(_Clock, "now", 1000.0)
    monkeypatch.setattr(client_mod, "SPEC_CACHE_MAX", 2)
    async with _client(_spec_handler({})) as client:
        for ocid in ("oc1", "oc2", "oc3"):
            await client.character_stat(ocid)
        assert list(client._spec_cache) == ["oc2", "oc3"]
        _Clock.now += client_mod.SPEC_CACHE_TTL
        await client.character_stat("oc4")
        assert list(client._spec_cache) == ["oc4"]


async def test_spec_with_date_is_not_cached():
    calls: dict[str, int] = {}
    async with _client(_spec_handler(calls)) as client:
        await client.character_basic("oc1", date="2026-06-01")
        await client.character_basic("oc1", date="2026-06-01")
    assert calls["n"] == 2  # date 지정 호출은 비캐시


async def test_fetch_image_rejects_non_image_body_and_does_not_cache():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(
            200, text="<html>점검중</html>", headers={"content-type": "text/html"}
        )

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError):
            await client.fetch_image("https://x.nexon.com/icon")  # 비이미지 → 실패
        with pytest.raises(NexonAPIError):
            await client.fetch_image(
                "https://x.nexon.com/icon"
            )  # 캐시 오염 없음 → 다시 네트워크
    assert calls["n"] == 2


# ── scheduler_character_state: 개인 키 + ocid, 오늘=date 무지정 ──────────────


async def test_scheduler_character_state_sends_personal_key_and_ocid_no_date():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/maplestory/v1/scheduler/character-state"
        assert request.url.params["ocid"] == "oc1"
        # 오늘 데이터는 date 무지정으로만(명시 시 OPENAPI00004) → 쿼리에 date 없음.
        assert "date" not in request.url.params
        assert request.headers["x-nxopen-api-key"] == "personal_key"
        return httpx.Response(
            200, json={"character_name": "내캐릭", "boss_contents": []}
        )

    async with _client(handler) as client:
        data = await client.scheduler_character_state("personal_key", "oc1")
    assert data["character_name"] == "내캐릭"


async def test_scheduler_character_state_past_date_is_sent_explicitly():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["date"] == "2026-06-20"
        return httpx.Response(200, json={"character_name": "내캐릭"})

    async with _client(handler) as client:
        await client.scheduler_character_state("k", "oc1", date_iso="2026-06-20")


async def test_scheduler_character_state_4xx_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        # 비대상/저활동 캐릭터 → 빈 응답 아닌 4xx(실측 OPENAPI00003).
        return _error_response(400, "OPENAPI00003", "Please input valid id.")

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.scheduler_character_state("k", "oc1")
    assert exc.value.error_class is ErrorClass.INVALID_ID


# ── 읽을 수 없는 응답 ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "body",
    [b"<html>", b"", b"[1]", b'"x"', b"null", b"\xff", b"[" * 100_000],
    ids=["HTML", "빈 글", "목록", "글자", "null", "깨진 글자", "깊은 겹침"],
)
async def test_an_answer_that_is_not_an_object_is_a_nexon_error(body):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, content=body)

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.character_basic("oc1")
        assert client.app_key_result[0] == "unavailable"
    assert exc.value.error_class is ErrorClass.NEXON_API and len(calls) == 1


@pytest.mark.parametrize("wrong", ["글자", 3, {"a": 1}, ["글자"], [None]])
async def test_a_list_of_the_wrong_kind_is_a_nexon_error(wrong):
    names = ("event_notice", "notice", "update_notice", "account_list", "cube_history")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=dict.fromkeys(names, wrong) | {"ocid": wrong})

    async with _client(handler, personal_throttle=0) as client:
        for ask in (
            client.notice_event,
            client.notice,
            client.notice_update,
            lambda: client.character_list("key"),
            lambda: client.cube_history("key", "2026-12-01"),
            *([] if wrong == "글자" else [lambda: client.get_ocid("닉")]),
        ):
            with pytest.raises(NexonAPIError):
                await ask()


async def test_a_missing_list_is_empty():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"notice": None})

    async with _client(handler) as client:
        assert await client.notice() == [] == await client.notice_update()


@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("packed", [False, True], ids=["그대로", "압축"])
async def test_a_huge_answer_is_not_read_to_the_end(monkeypatch, status, packed):
    monkeypatch.setattr(client_mod, "RESPONSE_MAX_BYTES", 200_000)
    body = b'{"a": "' + b"0" * 3_000_000 + b'"}'
    if packed:
        body = gzip.compress(body)
    read = {"bytes": 0}

    async def stream():
        for start in range(0, len(body), 1000):
            read["bytes"] += len(body[start : start + 1000])
            yield body[start : start + 1000]

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-encoding": "gzip"} if packed else {}
        return httpx.Response(status, content=stream(), headers=headers)

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.character_basic("oc1")
    assert read["bytes"] < len(body) and len(str(exc.value)) < 200


async def test_a_long_error_is_cut():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="가" * 5000)

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError) as exc:
            await client.get_ocid("닉")
    assert len(exc.value.message) == client_mod.ERROR_MESSAGE_MAX


async def test_a_broken_compression_is_a_nexon_error():
    async def stream():
        yield b"not gzip"

    def handler(request: httpx.Request) -> httpx.Response:
        headers = {"content-encoding": "gzip"}
        return httpx.Response(200, content=stream(), headers=headers)

    async with _client(handler) as client:
        with pytest.raises(NexonAPIError):
            await client.get_ocid("닉")


async def test_a_history_that_never_ends_is_an_error(monkeypatch):
    """덜 받은 하루를 다 받은 것으로 저장하지 않는다. 한도까지는 모두 받는다."""
    monkeypatch.setattr(client_mod, "HISTORY_PAGES_MAX", 3)
    state = {"pages": 0, "last": 3}

    def handler(request: httpx.Request) -> httpx.Response:
        state["pages"] += 1
        cursor = "next" if state["pages"] < state["last"] else None
        body = {"starforce_history": [{"n": state["pages"]}], "next_cursor": cursor}
        return httpx.Response(200, json=body)

    async with _client(handler, personal_throttle=0) as client:
        assert len(await client.starforce_history("key", "2026-12-01")) == 3
        state |= {"pages": 0, "last": 99}
        with pytest.raises(NexonAPIError):
            await client.starforce_history("key", "2026-12-01")
    assert state["pages"] == 3
