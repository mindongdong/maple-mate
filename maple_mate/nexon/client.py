"""넥슨 Open API httpx 클라이언트 (빌드 단위 #4).

- 기본 헤더에 봇 앱 키. 이력류는 호출 시 `api_key` 인자로 개인 키를 오버라이드(ocid 파라미터 없음).
- Spike 0 제약 반영: 스로틀(호출 시작 간격) + 429(rate_limit) 백오프 재시도 + 네트워크/타임아웃 재시도.
  test_ 키 한도가 ~5/sec 였고 live 한도는 미확인 → 보수적 기본값을 생성자 인자로 노출.
- 비정상 응답은 NexonAPIError 로 변환(error_class 로 호출자가 분기).
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
from PIL import Image

from .errors import ErrorClass, NexonAPIError, classify

log = logging.getLogger(__name__)

BASE_URL = "https://open.api.nexon.com"
KST = timezone(timedelta(hours=9))

# 개인 키 호출 간격(초). 넥슨 개발단계 한도 5/s 는 유저가 바꿀 수 없는 정책값이라
# 환경변수로 노출하지 않는다(ADR-0004). 앱 키 간격은 생성자 `throttle`(NEXON_THROTTLE).
PERSONAL_KEY_THROTTLE = 0.2
# 개인 키로 하루에 부를 수 있는 수. 넥슨 개발단계 한도다(openapi.nexon.com/guide/prepare-in-advance).
PERSONAL_KEY_PER_DAY = 1000

# 앱 키의 줄에서 이만큼(초) 넘게 기다려야 하면 부르지 않는다. 화면은 20초까지만 기다리므로 더 늦은 답은 쓸 곳이 없다.
APP_KEY_WAIT_MAX = 30.0

# 이만큼(초) 쓰지 않은 키의 간격은 잊는다.
BUCKET_IDLE = 60.0

# 최신(date 무지정) 스펙 응답 캐시 TTL(초). 스펙류는 일 단위(D-1) 스냅샷이라
# 30분 stale 무해(작업지시서 D5). date 지정 호출은 비캐시(CombatPowerCache 담당).
SPEC_CACHE_TTL = 30 * 60
# 같은 캐릭터의 응답은 이 시간(초) 안에 받은 것끼리만 함께 쓴다 — 시점이 다른 장비·스탯이 섞이면
# 전투력 계산이 틀어진다(ADR-0032).
SPEC_SNAPSHOT_WINDOW = 60
# 캐시에 두는 캐릭터·길드 수 상한. 캐릭터 1명이 약 0.7MB(대부분 장비).
SPEC_CACHE_MAX = 100

# 여는 이미지의 상한. 캐릭터 그림이 300×300, 약 15KB 다(ADR-0030).
IMAGE_MAX_BYTES = 1_000_000
IMAGE_MAX_SIDE = 1000  # 한 변(px)
# 봇이 여는 캐릭터 그림과 장비 아이콘의 형식. 캐릭터 그림은 PNG 고 아이콘도 배경이 투명하다.
IMAGE_FORMATS = ("PNG", "GIF", "WEBP")
IMAGE_CACHE_MAX = 500  # 기억하는 아이콘 수. 넘으면 먼저 받은 것부터 버린다

# API 응답(압축을 푼 뒤)의 상한. 가장 큰 장비 응답이 약 0.5MB 다.
RESPONSE_MAX_BYTES = 10_000_000
ERROR_MESSAGE_MAX = 500  # 오류에 남기는 글자 수
HISTORY_PAGE = 1000  # 이력 한 쪽의 기록 수
HISTORY_PAGES_MAX = 50  # 하루 이력의 쪽 수

# 넥슨 오류의 이름
_CODE = re.compile(r"OPENAPI[0-9]{5}")

# 봇 앱 키로 한 호출이 실패했을 때 `/health`에 보일 상태(#154). 없는 닉네임처럼 넥슨이 제대로
# 답한 오류는 ok, 그 밖은 unavailable.
_MAINTENANCE_CODES = {"OPENAPI00010", "OPENAPI00011"}
_APP_KEY_STATES = {
    ErrorClass.AUTH_INVALID: "rejected",
    ErrorClass.RATE_LIMIT: "limited",
    ErrorClass.DATA_NOT_READY: "ok",
    ErrorClass.INVALID_PARAM: "ok",
    ErrorClass.INVALID_ID: "ok",
}


def _app_key_state(exc: Exception) -> str:
    if not isinstance(exc, NexonAPIError):
        return "unavailable"
    if exc.code in _MAINTENANCE_CODES:
        return "maintenance"
    return _APP_KEY_STATES.get(exc.error_class, "unavailable")


class _LineTooLong(NexonAPIError):
    """우리 줄이 길어 부르지 않았다. 부른 쪽에는 넥슨이 늦을 때와 같다."""

    def __init__(self) -> None:
        super().__init__("BUSY", "호출이 밀림", error_class=ErrorClass.TIMEOUT)


class _ThrottleBucket:
    """키 1개의 스로틀 상태. lock 으로 같은 키 호출만 직렬화한다(타 키 비차단)."""

    __slots__ = ("lock", "next_allowed", "waiting")

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.waiting = 0
        self.next_allowed = 0.0  # time.monotonic() 기준 다음 호출 허용 시각


def _bad_response(reason: str, status: int = 200) -> NexonAPIError:
    """받았지만 읽을 수 없는 응답. 다시 불러도 같아 재시도하지 않는다."""
    return NexonAPIError(
        "BAD_RESPONSE", reason, http_status=status, error_class=ErrorClass.NEXON_API
    )


def _parse(body: bytes) -> dict:
    """성공 응답의 본문. JSON 객체가 아니면(점검 HTML 등) NexonAPIError."""
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        raise _bad_response("JSON 이 아닌 응답") from None
    if not isinstance(data, dict):
        raise _bad_response("객체가 아닌 응답")
    return data


def _rows(data: dict, name: str) -> list[dict]:
    """응답의 목록. null 이거나 없으면 빈 목록이고, 다른 형이면 NexonAPIError."""
    rows = data.get(name)
    if rows is None:
        return []
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise _bad_response(f"목록이 아닌 {name}")
    return rows


def _name_of(data: dict, name: str) -> str:
    """응답의 식별자."""
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise _bad_response(f"글자가 아닌 {name}")
    return value


def _extract_error(status: int, raw: bytes) -> tuple[str | None, str | None]:
    """넥슨 표준 에러 바디 { "error": { name, message } } 에서 (code, message) 추출.

    code 는 로그와 error_log 에 그대로 남으므로 `OPENAPI00005` 꼴이 아니면 None 으로 버린다.
    """
    try:
        body = json.loads(raw)
    except (ValueError, RecursionError):  # JSON 아님(점검 HTML 등) → 원문으로 폴백
        text = raw.decode("utf-8", "replace")
        log.debug("non-JSON error body (%s): %s", status, text[:200])
        return None, text
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            code = str(err.get("name")).strip().upper()
            return code if _CODE.fullmatch(code) else None, err.get("message")
    return None, str(body)


def _bad_image(reason: str) -> NexonAPIError:
    """받았지만 쓸 수 없는 이미지. 다시 받아도 같아 재시도하지 않는다."""
    return NexonAPIError(
        "IMAGE_FETCH", reason, http_status=200, error_class=ErrorClass.TIMEOUT
    )


def _check_image_url(url: str) -> None:
    """넥슨의 주소인지. 그림 주소는 넥슨의 응답에서 오지만, 다른 곳을 가리키면 열지 않는다."""
    try:
        parsed = httpx.URL(url)
        host = parsed.host
    except (httpx.InvalidURL, TypeError, ValueError) as exc:
        raise _bad_image("읽을 수 없는 주소") from exc
    if parsed.scheme != "https" or not host.endswith(".nexon.com"):
        raise _bad_image("넥슨 밖의 주소")


def _check_image(data: bytes) -> None:
    """형식과 크기 확인. 헤더만 읽고 픽셀은 풀지 않는다."""
    try:
        width, height = Image.open(io.BytesIO(data), formats=IMAGE_FORMATS).size
    except Exception as exc:  # Pillow 는 깨진 파일에 SyntaxError·EOFError 도 던진다
        raise _bad_image("열 수 없는 이미지") from exc
    if max(width, height) > IMAGE_MAX_SIDE:
        raise _bad_image(f"크기 초과({width}×{height})")


class NexonClient:
    def __init__(
        self,
        app_key: str,
        *,
        throttle: float = 0.25,
        personal_throttle: float = PERSONAL_KEY_THROTTLE,
        max_retry: int = 3,
        retry_wait: float = 2.0,
        timeout: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._app_key = app_key
        self._throttle = throttle
        self._personal_throttle = personal_throttle
        self._max_retry = max_retry
        self._retry_wait = retry_wait
        self._client = httpx.AsyncClient(
            base_url=BASE_URL,
            headers={"x-nxopen-api-key": app_key},
            timeout=timeout,
            transport=transport,
        )
        # 이미지는 별도 연결로 받는다. 압축해 보내면 푼 크기를 미리 알 수 없어 원본 그대로 받는다.
        self._image_client = httpx.AsyncClient(
            headers={"accept-encoding": "identity"},
            timeout=timeout,
            transport=transport,
        )
        # 키별 스로틀 버킷(ADR-0004): None=앱 키, 그 외=해당 개인 키. in-memory 라
        # 단일 프로세스 전제(단계 3 분산 시 Redis 리미터로 대체). 입력창에 넣어 본 키마다
        # 생기므로 새 키가 올 때 쓰지 않는 것을 지운다.
        self._buckets: dict[str | None, _ThrottleBucket] = {}
        # 오늘(KST) 개인 키마다 부른 수. 다시 시도한 것도 센다
        self._called_on, self._called = datetime.now(KST).date(), Counter[str]()
        self._image_cache: dict[
            str, bytes
        ] = {}  # 정적 아이콘 URL → bytes (불변 자산이라 기한 없음)
        # 앱 키로 한 마지막 호출의 (상태, 시각). 아직 부른 적이 없으면 None.
        self.app_key_result: tuple[str, datetime] | None = None
        # 최신 스펙 단기 캐시(D5): ocid 또는 길드 키 → (첫 조회 시각 monotonic, path → 응답).
        self._spec_cache: dict[str, tuple[float, dict[str, dict]]] = {}

    async def aclose(self) -> None:
        await self._client.aclose()
        await self._image_client.aclose()

    async def __aenter__(self) -> "NexonClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _await_throttle(self, api_key: str | None) -> None:
        """키별 버킷 스로틀: 같은 키 호출 간격만 보장, 다른 키는 서로 비차단."""
        interval = self._throttle if api_key is None else self._personal_throttle
        if interval <= 0:
            return
        bucket = self._buckets.get(api_key)
        if bucket is None:
            self._forget_idle_buckets()
            bucket = self._buckets[api_key] = _ThrottleBucket()
        if api_key is None and bucket.waiting * interval > APP_KEY_WAIT_MAX:
            raise _LineTooLong
        bucket.waiting += 1
        try:
            async with bucket.lock:
                now = time.monotonic()
                wait = bucket.next_allowed - now
                if wait > 0:
                    await asyncio.sleep(wait)
                bucket.next_allowed = time.monotonic() + interval
        finally:
            bucket.waiting -= 1

    def _forget_idle_buckets(self) -> None:
        old = time.monotonic() - BUCKET_IDLE
        for key, bucket in list(self._buckets.items()):
            if bucket.next_allowed < old and not bucket.lock.locked():
                del self._buckets[key]

    def _count_call(self, api_key: str) -> None:
        if self._called_on != (today := datetime.now(KST).date()):
            self._called_on = today
            self._called.clear()
        self._called[api_key] += 1

    def calls_today(self, api_key: str) -> int:
        """오늘(KST) 이 개인 키로 부른 수. 봇이 뜬 뒤의 것만 안다."""
        today = self._called_on == datetime.now(KST).date()
        return self._called[api_key] if today else 0

    async def _request(
        self, path: str, *, api_key: str | None = None, **params: object
    ) -> dict:
        """GET 호출. 스로틀 + 재시도. 비정상 응답은 NexonAPIError 로 raise."""
        try:
            data = await self._send(path, api_key, params)
        except _LineTooLong:  # 넥슨의 상태가 아니다
            raise
        except Exception as exc:
            if api_key is None:
                self.app_key_result = (_app_key_state(exc), datetime.now(KST))
            raise
        if api_key is None:
            self.app_key_result = ("ok", datetime.now(KST))
        return data

    async def _send(
        self, path: str, api_key: str | None, params: dict[str, object]
    ) -> dict:
        query = {k: v for k, v in params.items() if v is not None}
        headers = {"x-nxopen-api-key": api_key} if api_key else None
        attempt = 0
        while True:
            await self._await_throttle(api_key)
            if api_key is not None:
                self._count_call(api_key)
            try:
                status, body = await self._read(path, query, headers)
            except httpx.DecodingError:
                raise _bad_response("압축을 풀 수 없는 응답") from None
            except (httpx.TimeoutException, httpx.TransportError) as exc:
                if attempt < self._max_retry:
                    attempt += 1
                    await asyncio.sleep(self._retry_wait * attempt)
                    continue
                # 원문에는 보낸 요청의 값이 섞일 수 있어 종류만 남긴다.
                raise NexonAPIError(
                    "TIMEOUT",
                    type(exc).__name__,
                    http_status=None,
                    error_class=ErrorClass.TIMEOUT,
                ) from None

            if status == 200:
                return _parse(body)

            code, message = _extract_error(status, body)
            error_class = classify(code)
            # rate_limit(429) 는 백오프 후 재시도
            if error_class is ErrorClass.RATE_LIMIT and attempt < self._max_retry:
                attempt += 1
                log.warning(
                    "rate_limit(%s) — %.1fs 후 재시도 %d/%d",
                    code,
                    self._retry_wait * attempt,
                    attempt,
                    self._max_retry,
                )
                await asyncio.sleep(self._retry_wait * attempt)
                continue
            # 응답이 키를 되돌려 줘도 로그와 error_log 에 남지 않게 지운다.
            message = str(message or "").replace(api_key or self._app_key, "***")
            raise NexonAPIError(
                code,
                message[:ERROR_MESSAGE_MAX],
                http_status=status,
                error_class=error_class,
            )

    async def _read(
        self, path: str, query: dict[str, object], headers: dict[str, str] | None
    ) -> tuple[int, bytes]:
        """(상태, 본문). 본문은 상한까지만 받는다."""
        async with self._client.stream(
            "GET", path, params=query, headers=headers
        ) as response:
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > RESPONSE_MAX_BYTES:
                    raise _bad_response("너무 큰 응답", response.status_code)
            return response.status_code, bytes(body)

    async def fetch_image(
        self, url: str, *, cache: bool = True, max_retry: int | None = None
    ) -> bytes:
        """장비 아이콘 등 정적 이미지 다운로드 (메모리 캐시).

        API 데이터 호출과 달리 스로틀/에러분류 미적용 — 정적 자산이라 단순 GET + 네트워크 재시도.
        실패는 NexonAPIError(TIMEOUT)로 raise (호출자가 잡아 아이콘 없이 렌더).
        봇이 여는 외부 이미지는 모두 여기를 지난다 — 넥슨 밖의 주소, 상한(IMAGE_*)을 넘거나 깨진 것도 실패다.

        cache=False: 캐시에 넣지 않는다 — 캐릭터 외형 이미지는 주소가 외형마다 달라 끝없이 늘어난다.
        max_retry: 재시도 횟수(미지정 = 클라이언트 기본). 꾸밈용은 0 으로 빨리 포기한다.
        """
        _check_image_url(url)
        retries = self._max_retry if max_retry is None else max_retry
        cached = self._image_cache.get(url) if cache else None
        if cached is not None:
            return cached
        attempt = 0
        while True:
            try:
                data = await self._download_image(url)
            except (
                httpx.HTTPError
            ) as exc:  # Timeout/Transport/HTTPStatus/InvalidURL 등 전부
                if attempt < retries:
                    attempt += 1
                    await asyncio.sleep(self._retry_wait * attempt)
                    continue
                raise NexonAPIError(
                    "IMAGE_FETCH",
                    str(exc),
                    http_status=None,
                    error_class=ErrorClass.TIMEOUT,
                ) from exc
            _check_image(data)
            if cache:
                self._image_cache[url] = data
                if len(self._image_cache) > IMAGE_CACHE_MAX:
                    del self._image_cache[next(iter(self._image_cache))]
            return data

    async def _download_image(self, url: str) -> bytes:
        """이미지 본문을 상한까지만 받는다."""
        async with self._image_client.stream("GET", url) as response:
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if not content_type.startswith("image/"):  # 점검 HTML 등
                raise _bad_image(f"비이미지 응답({content_type or '미상'})")
            if response.headers.get("content-encoding", "identity") != "identity":
                raise _bad_image("압축된 응답")
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data += chunk
                if len(data) > IMAGE_MAX_BYTES:
                    raise _bad_image("용량 초과")
            return bytes(data)

    # ── Phase 1 에서 쓰는 엔드포인트 ──────────────────────────────────

    async def get_ocid(self, character_name: str) -> str:
        """닉네임 → ocid (스펙류 공통, 앱 키). 없는 닉이면 NexonAPIError(INVALID_PARAM)."""
        data = await self._request("maplestory/v1/id", character_name=character_name)
        return _name_of(data, "ocid")

    async def character_list(self, api_key: str) -> list[dict]:
        """개인 키 계정의 전체 캐릭터(`account_list[].character_list[]` 평탄화, 1콜).

        G0 스파이크(2026-10-16) 실측: 필드 = ocid·character_name·world_name·character_class·
        character_level, ocid 는 공개 `/id` 와 동일, 레벨은 실시간, 96개 0.15s. 키 무효면 AUTH_INVALID.
        목록이 깨진 계정이 하나라도 있으면 오류다 — 나머지만 주면 그 계정의 캐릭터가 사라진 것으로 보인다.
        """
        data = await self._request("maplestory/v1/character/list", api_key=api_key)
        chars: list[dict] = []
        for account in _rows(data, "account_list"):
            listed = account.get("character_list")
            if not isinstance(listed, list):
                raise NexonAPIError(
                    "CHARACTER_LIST", "캐릭터 목록이 없는 계정", http_status=200
                )
            chars.extend(listed)
        return chars

    async def verify_personal_key(self, api_key: str) -> bool:
        """개인 키 유효성 검증 (handoff §5): history/starforce count=10 + date=오늘(KST).

        - 200 → True (빈 배열이어도 유효).
        - OPENAPI00005(auth_invalid) → False.
        - OPENAPI00009(data_not_ready) → True (키 인증은 성공, 데이터만 미준비 → 유효로 간주).
        - 그 외 에러(장애/429 등)는 그대로 raise (호출자가 "잠시 후 재시도" 안내).

        ⚠️ date 를 빼면 실 API 가 OPENAPI00004 를 반환(문서의 "당일 기본값"과 불일치, 실호출로 확인)
        → 반드시 date(오늘 KST) 를 전달한다.
        """
        today = datetime.now(KST).date().isoformat()
        try:
            await self._request(
                "maplestory/v1/history/starforce", api_key=api_key, count=10, date=today
            )
            return True
        except NexonAPIError as exc:
            if exc.error_class is ErrorClass.AUTH_INVALID:
                return False
            if exc.error_class is ErrorClass.DATA_NOT_READY:
                return True
            raise

    # ── Phase 3 이력류 (개인 키 오버라이드, date 별 1일치) ───────────────────
    #
    # 개인 키 = 그 계정 이력(ocid 파라미터 없음). date 는 정확히 그 하루치만 반환(실측).
    # count=1000(max) 으로 하루치 한 번에. next_cursor 비-null 이면 cursor 누적(date 빼고)
    # — 친구 그룹 일일 <1000 이라 보통 1콜이나 고볼륨 일자 대비.

    async def starforce_history(
        self, api_key: str, date_iso: str, count: int = HISTORY_PAGE
    ) -> list[dict]:
        """개인 키로 그 계정 starforce 이력(해당 KST 1일). next_cursor 누적, null→[]."""
        return await self._history(
            "maplestory/v1/history/starforce",
            "starforce_history",
            api_key,
            date_iso,
            count,
        )

    async def _history(
        self, path: str, wrapper: str, api_key: str, date_iso: str, count: int
    ) -> list[dict]:
        """이력류 공통 페치. next_cursor 누적, null→[]. 쪽이 끝나지 않으면 덜 받은 것을 주지 않고 오류다."""
        records: list[dict] = []
        cursor: str | None = None
        for _ in range(HISTORY_PAGES_MAX):
            if cursor is None:
                data = await self._request(
                    path, api_key=api_key, count=count, date=date_iso
                )
            else:  # cursor 전달 시 date 제외(실측: date 우선·cursor 무시)
                data = await self._request(
                    path, api_key=api_key, count=count, cursor=cursor
                )
            records.extend(_rows(data, wrapper))
            cursor = data.get("next_cursor")
            if not cursor:
                return records
        raise _bad_response("끝나지 않는 이력")

    async def cube_history(
        self, api_key: str, date_iso: str, count: int = HISTORY_PAGE
    ) -> list[dict]:
        """개인 키로 그 계정 cube 이력(해당 KST 1일). next_cursor 누적, null→[]."""
        return await self._history(
            "maplestory/v1/history/cube", "cube_history", api_key, date_iso, count
        )

    async def potential_history(
        self, api_key: str, date_iso: str, count: int = HISTORY_PAGE
    ) -> list[dict]:
        """개인 키로 그 계정 potential(메소 재설정) 이력(해당 KST 1일). null→[]."""
        return await self._history(
            "maplestory/v1/history/potential",
            "potential_history",
            api_key,
            date_iso,
            count,
        )

    async def user_achievement(self, api_key: str) -> dict:
        """개인 키로 그 계정이 지금까지 이룬 메이플 업적 전부(1콜, docs/api/character.md)."""
        return await self._request("maplestory/v1/user/achievement", api_key=api_key)

    # ── Phase 2 스펙류 (앱 키 + ocid, date 무지정=최신 ready) ──────────────
    #
    # Spike 0(handoff §3.1): "1AM 이후 D-1" 경계는 soft. 봇은 D-1 을 직접 계산해
    # date 로 넘기지 않고 무지정(최신) 호출한다. `_request` 가 None 파라미터를 제거하므로
    # date=None 이면 쿼리에서 빠진다 → 200 + 응답 date:null(최신 스냅샷).
    # OPENAPI00009("data not ready") 는 호출자가 "전일 미생성"으로 안내(에러 아님).

    async def _spec(
        self, path: str, ocid: str, date: str | None = None, *, fresh: bool = False
    ) -> dict:
        if date is not None:  # 과거 스냅샷 조회는 비캐시(기존 CombatPowerCache 담당)
            return await self._request(path, ocid=ocid, date=date)
        if fresh:  # 전투력 재료와 시점이 섞이지 않게 캐시에 넣지도 않는다
            return await self._request(path, ocid=ocid)
        return await self._cached(path, ocid, ocid=ocid)

    async def _cached(self, path: str, key: str, **params: object) -> dict:
        now = time.monotonic()
        started, responses = self._spec_cache.get(key, (now, {}))
        if path in responses and now - started < SPEC_CACHE_TTL:
            return responses[path]
        if key not in self._spec_cache or now - started >= SPEC_SNAPSHOT_WINDOW:
            self._new_snapshot(key, now)
        responses = self._spec_cache[key][1]
        responses[path] = data = await self._request(path, **params)
        return data

    def _new_snapshot(self, key: str, now: float) -> None:
        """key 의 옛 응답을 통째로 버리고 새로 시작. 만료·초과분도 오래된 순으로 정리한다."""
        self._spec_cache.pop(key, None)
        self._spec_cache[key] = (now, {})
        while (
            len(self._spec_cache) > SPEC_CACHE_MAX
            or now - next(iter(self._spec_cache.values()))[0] >= SPEC_CACHE_TTL
        ):
            del self._spec_cache[next(iter(self._spec_cache))]

    def forget(self, ocid: str) -> None:
        """이 캐릭터의 캐시를 버린다 — 일부만 받은 응답이 다음 조회와 섞이지 않게."""
        self._spec_cache.pop(ocid, None)

    async def character_basic(
        self, ocid: str, date: str | None = None, *, fresh: bool = False
    ) -> dict:
        """fresh=True 면 캐시를 쓰지 않는다 — 15분마다 비교하는 서버 소식용(ADR-0031)."""
        return await self._spec(
            "maplestory/v1/character/basic", ocid, date, fresh=fresh
        )

    async def character_stat(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/character/stat", ocid, date)

    async def character_ability(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/character/ability", ocid, date)

    async def character_symbol_equipment(
        self, ocid: str, date: str | None = None
    ) -> dict:
        return await self._spec("maplestory/v1/character/symbol-equipment", ocid, date)

    async def character_hexamatrix(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/character/hexamatrix", ocid, date)

    async def character_hexamatrix_stat(
        self, ocid: str, date: str | None = None
    ) -> dict:
        return await self._spec("maplestory/v1/character/hexamatrix-stat", ocid, date)

    async def character_item_equipment(
        self, ocid: str, date: str | None = None
    ) -> dict:
        return await self._spec("maplestory/v1/character/item-equipment", ocid, date)

    async def union(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/user/union", ocid, date)

    async def union_artifact(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/user/union-artifact", ocid, date)

    async def union_champion(self, ocid: str, date: str | None = None) -> dict:
        return await self._spec("maplestory/v1/user/union-champion", ocid, date)

    # ── 최고 프리셋 전투력 재료 (ADR-0032) — 최신 스냅샷만 쓴다 ─────────────

    async def character_hyper_stat(self, ocid: str) -> dict:
        return await self._spec("maplestory/v1/character/hyper-stat", ocid)

    async def character_set_effect(self, ocid: str) -> dict:
        return await self._spec("maplestory/v1/character/set-effect", ocid)

    async def character_pet_equipment(self, ocid: str) -> dict:
        return await self._spec("maplestory/v1/character/pet-equipment", ocid)

    async def character_beginner_skill(self, ocid: str) -> dict:
        """0차 스킬(정령의 축복·연합의 의지 등)."""
        return await self._cached(
            "maplestory/v1/character/skill", ocid, ocid=ocid, character_skill_grade="0"
        )

    async def union_raider(self, ocid: str) -> dict:
        return await self._spec("maplestory/v1/user/union-raider", ocid)

    async def guild(self, name: str, world: str) -> dict:
        """길드명+월드 → 길드 기본 정보(길드 스킬 포함)."""
        found = await self._cached(
            "maplestory/v1/guild/id",
            f"{world}/{name}",
            guild_name=name,
            world_name=world,
        )
        oguild_id = _name_of(found, "oguild_id")
        return await self._cached(
            "maplestory/v1/guild/basic", oguild_id, oguild_id=oguild_id
        )

    # ── 스케줄러 알리미 (개인 키 + ocid, 오늘=date 무지정) ───────────────────
    #
    # 이력류 친척(개인 키 스코프)이나 history/* 와 달리 ocid 로 계정 내 캐릭터를 지정한다
    # (docs/api/scheduler.md). ⚠️ 오늘 데이터는 date_iso=None(무지정)으로만 — 오늘을 명시하면
    # OPENAPI00004. 과거(−14일)는 date_iso 명시. 비대상/저활동 ocid 는 빈 응답이 아니라
    # 4xx(실측 OPENAPI00003/00004) → _request 가 NexonAPIError 로 raise(호출자가 흡수).

    async def scheduler_character_state(
        self, api_key: str, ocid: str, date_iso: str | None = None
    ) -> dict:
        """개인 키 + ocid 로 그 캐릭터의 인게임 스케줄러 숙제 현황(일일/주간/보스)."""
        return await self._request(
            "maplestory/v1/scheduler/character-state",
            api_key=api_key,
            ocid=ocid,
            date=date_iso,
        )

    # ── Phase 4 알림 (앱 키, 진행 중 이벤트 목록) ──────────────────────────
    #
    # notice-event 는 파라미터 없이 "현재 진행 중" 항목만 반환(docs/api/notice.md). 따라서
    # 봇은 기간 필터를 따로 두지 않고 제목 매칭만 한다(작업지시서 Q2). 래퍼 키 `event_notice`.

    async def notice_event(self) -> list[dict]:
        """진행 중 이벤트 공지 목록(`event_notice` 리스트). 없으면 빈 리스트."""
        data = await self._request("maplestory/v1/notice-event")
        return _rows(data, "event_notice")

    async def notice_event_detail(self, notice_id: int) -> dict:
        """이벤트 상세(`contents` HTML 포함). 본문 배너 이미지 URL 추출에 사용."""
        return await self._request(
            "maplestory/v1/notice-event/detail", notice_id=notice_id
        )

    # `/공지알림` 폴링 대상(이벤트 제외). 둘 다 파라미터 없이 최신순(date 내림차순) 목록 반환
    # (docs/api/notice.md, Spike 0 실호출 확정). 래퍼 키: notice=`notice`, 업데이트=`update_notice`.

    async def notice(self) -> list[dict]:
        """공지사항 목록(`notice` 리스트, 최신순). 없으면 빈 리스트."""
        data = await self._request("maplestory/v1/notice")
        return _rows(data, "notice")

    async def notice_update(self) -> list[dict]:
        """업데이트 공지 목록(`update_notice` 리스트, 최신순). 없으면 빈 리스트."""
        data = await self._request("maplestory/v1/notice-update")
        return _rows(data, "update_notice")
